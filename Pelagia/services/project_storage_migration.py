"""Offline, resumable transfer from shared SkerryKV into project-owned stores."""

from __future__ import annotations

import hashlib
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from ..storage.blob_store import create_skerrykv_store
from ..storage.skerrykv import SkerryKVHTTPError, SkerryKVStore


_ROI_COLUMNS = ("roi_payload_ref", "mask_payload_ref")
_FRAME_COLUMNS = (
    "payload_ref", "kvstore_hash", "preprocessed_payload_ref", "preprocessed_kvstore_hash",
    "background_payload_ref", "background_kvstore_hash",
)


def _reference_queries(schema: str):
    """Yield owning-project projections for stored bytes and historical descriptors."""
    by_asset = f"JOIN {schema}.raw_assets owner ON owner.id = item.asset_id"
    by_frame = (f"JOIN {schema}.frames frame ON frame.id = item.frame_id "
                f"JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id")
    by_workspace = f"JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id"
    tables = [
        ("frames", by_asset, _FRAME_COLUMNS),
        ("detection_candidate", by_frame, _ROI_COLUMNS),
        ("detections_refined", by_frame, _ROI_COLUMNS),
        ("registry_assets", by_workspace, ("payload_ref",)),
        ("refinement_generation_inputs", "", _ROI_COLUMNS),
        ("versioned_refined_rois", "", _ROI_COLUMNS),
        ("classification_evidence", "", ("embedding_payload_ref",)),
        ("clustering_evidence", "", ("embedding_payload_ref",)),
        ("embedding_evidence", "", ("embedding_payload_ref",)),
        ("telemetry_sources", "", ("source_payload_key",)),
        ("project_analysis_artifact_batches", "", ("payload_ref",)),
        ("roi_interchange_payloads", "", ("payload_ref",)),
    ]
    for table, join, columns in tables:
        project = "owner.project_id" if join else "item.project_id"
        values = ", ".join(f"(item.{column})" for column in columns)
        yield (
            f"SELECT {project}, ref.key FROM {schema}.{table} item {join} "
            f"CROSS JOIN LATERAL (VALUES {values}) ref(key)"
        )
    # These exact fields are written by scientific product publishers. Never
    # infer ownership from arbitrary user metadata containing hash strings.
    for table, expression in (
        ("processing_recipe_logical_products", "descriptor->>'payload_ref'"),
        ("project_finalization_observations", "scientific_snapshot->>'roi_payload_ref'"),
        ("project_finalization_observations", "scientific_snapshot->>'mask_payload_ref'"),
        ("project_finalization_evidence", "evidence_snapshot->>'embedding_payload_ref'"),
        ("project_analysis_products", "manifest->'transform'->>'payload_ref'"),
    ):
        yield f"SELECT project_id, {expression} FROM {schema}.{table}"


def _inventory_queries(schema: str):
    for query in _reference_queries(schema):
        yield f"SELECT project_id, object_key FROM ({query}) refs(project_id, object_key) WHERE nullif(object_key, '') IS NOT NULL"


def _build_inventory(cursor, schema: str) -> None:
    for query in _inventory_queries(schema):
        cursor.execute(f"""
            INSERT INTO {schema}.project_payload_migration_refs (project_id, object_key)
            {query}
            ON CONFLICT (object_key, project_id) DO NOTHING
        """)
    cursor.execute(f"""
        INSERT INTO {schema}.project_payload_migration_objects (object_key)
        SELECT DISTINCT object_key FROM {schema}.project_payload_migration_refs
    """)


def _sealed_segment_keys(path: Path):
    """Read only record headers as scheduling hints, never as object authority."""
    with path.open("rb") as segment:
        header = segment.read(64)
        if len(header) != 64 or header[:8] != b"SKRYSEG1":
            raise ValueError(f"Unrecognized SkerryKV segment header: {path}")
        file_size = segment.seek(0, 2)
        if file_size < 160:
            return
        end = segment.seek(-96, 2)
        footer = segment.read(96)
        if footer[:8] != b"SKRYEND1" or zlib.crc32(footer[:92]) != struct.unpack_from("<I", footer, 92)[0]:
            return
        if footer[12:28] != header[12:28] or struct.unpack_from("<Q", footer, 28)[0] != end:
            raise ValueError(f"Inconsistent SkerryKV segment footer: {path}")
        segment.seek(64)
        while segment.tell() < end:
            record = segment.read(64)
            if len(record) != 64 or record[:8] != b"SKRYREC1" or zlib.crc32(record[:60]) != struct.unpack_from("<I", record, 60)[0]:
                raise ValueError(f"Invalid SkerryKV record header: {path}")
            size = struct.unpack_from("<Q", record, 12)[0]
            if segment.tell() + size > end:
                raise ValueError(f"SkerryKV record extends beyond its sealed segment: {path}")
            yield record[20:52].hex()
            segment.seek(size, 1)


def _order_by_segments(cursor, schema: str, roots: list[Path]) -> None:
    from itertools import batched

    order = 0
    for root in roots:
        for path in sorted((root / "segments").glob("*/*.seg")):
            order += 1
            for keys in batched(_sealed_segment_keys(path), 4096):
                cursor.execute(f"""
                    UPDATE {schema}.project_payload_migration_objects
                    SET segment_order = %s WHERE segment_order IS NULL AND object_key = ANY(%s)
                """, (order, list(keys)))


def _write_marker(store, label: str) -> str:
    marker = b"Pelagia project storage " + label.encode() + b" " + uuid4().bytes
    key = store.put_store(marker)
    if store.get_store(key) != marker:
        raise RuntimeError(f"Could not verify the SkerryKV namespace for {label}.")
    return key


def _verify_independent_stores(sources, destinations, markers) -> None:
    # Distinct URL strings do not prove isolation behind a proxy. A unique
    # marker written to each store must be absent in every other namespace.
    for project, key in markers.items():
        peers = [*sources.values(), *(store for owner, store in destinations.items() if owner != project)]
        if not destinations[project].key_exists(key) or any(store.key_exists(key) for store in peers):
            raise RuntimeError(f"Project {project} does not have an independent SkerryKV namespace.")


def _digest(store: SkerryKVStore, key: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    with store.open_object(key) as payload:
        while block := payload.read(256 * 1024):
            digest.update(block)
            count += len(block)
    return count, digest.hexdigest()


def _find_source(sources, key):
    if len(key) == 64 and all(char in "0123456789abcdef" for char in key):
        for source in sources.values():
            try:
                size, digest = _digest(source, key)
                return source, size, digest
            except KeyError:
                continue
    return None, 0, None


def _copy_object(source, destinations, key: str, size: int, digest: str) -> None:
    for destination in destinations:
        if not destination.key_exists(key):
            with source.open_object(key) as payload:
                stored = destination.put_stream(payload, size)
            if stored != key:
                raise RuntimeError(f"Destination returned a different object identity for {key}.")
        if _digest(destination, key) != (size, digest):
            raise RuntimeError(f"Destination verification failed for {key}.")


def _collect(sources) -> int:
    return sum(int(store.collect_garbage(force=True).get("reclaimed_bytes", 0)) for store in sources.values())


def _release_verified(connection, schema: str, sources, destinations, limit: int) -> int:
    with connection.cursor() as cursor:
        cursor.execute(f"""
            WITH batch AS (
                SELECT object_key FROM {schema}.project_payload_migration_objects
                WHERE verified AND NOT released ORDER BY object_key LIMIT %s
            )
            SELECT batch.object_key, array_agg(refs.project_id) AS projects
            FROM batch JOIN {schema}.project_payload_migration_refs refs USING (object_key)
            GROUP BY batch.object_key
        """, (limit,))
        released = cursor.fetchall()
        for row in released:
            key = row["object_key"]
            if any(not destinations[str(project)].key_exists(key) for project in row["projects"]):
                raise RuntimeError(f"Verified object {key} is missing from a destination; source deletion stopped.")
            for source in sources.values():
                source.delete_object(key)
        cursor.execute(f"""
            UPDATE {schema}.project_payload_migration_objects SET released = true
            WHERE object_key = ANY(%s)
        """, ([row["object_key"] for row in released],))
    connection.commit()
    return len(released)


def _initialize(connection, schema: str, sources, destinations, *, cold: str, hot: str,
                release_source: bool, source_roots: list[Path]):
    from psycopg.types.json import Jsonb

    with connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {schema}.project_payload_migration")
        previous = cursor.fetchone()
        cursor.execute(f"SELECT id FROM {schema}.projects ORDER BY id")
        projects = {str(row["id"]) for row in cursor.fetchall()}
        if previous is not None and previous["completed_at"] is not None:
            return True
        if not projects or projects - destinations.keys():
            raise ValueError("Configure a dedicated SkerryKV endpoint for every project, including inactive projects.")
        configured = {project: destinations[project].endpoint for project in projects}
        targets = {project: destinations[project] for project in sorted(projects)}
        if previous is None:
            cursor.execute(f"""SELECT 1 FROM {schema}.processing_jobs
                WHERE status IN ('leased', 'working') AND lease_expires_at > now() LIMIT 1""")
            if cursor.fetchone() is not None:
                raise RuntimeError("Wait for active worker leases to drain before migrating.")
            source_markers = {endpoint: _write_marker(store, "shared source") for endpoint, store in sources.items()} if release_source else {}
            markers = {project: _write_marker(store, project) for project, store in targets.items()}
            _verify_independent_stores(sources, targets, markers)
            if release_source:
                # Preflight admin access and object-store format before any source deletion.
                _collect(sources)
            cursor.executemany(
                f"INSERT INTO {schema}.project_payload_stores(project_id, endpoint, marker_key) VALUES (%s, %s, %s)",
                [(project, configured[project], markers[project]) for project in targets],
            )
            cursor.execute(f"""
                INSERT INTO {schema}.project_payload_migration(cold_endpoint, hot_endpoint, release_source, source_markers)
                VALUES (%s, %s, %s, %s)
            """, (cold, hot, release_source, Jsonb(source_markers)))
        else:
            cursor.execute(f"SELECT project_id, endpoint, marker_key FROM {schema}.project_payload_stores")
            bindings = cursor.fetchall()
            persisted = {str(row["project_id"]): row["endpoint"] for row in bindings}
            if (cold, hot, release_source) != (previous["cold_endpoint"], previous["hot_endpoint"], previous["release_source"]) or configured != persisted:
                raise ValueError("Migration configuration differs from the recorded migration.")
            if any(not sources[url].key_exists(key) for url, key in previous["source_markers"].items()):
                raise RuntimeError("A shared source endpoint no longer serves its recorded namespace.")
            _verify_independent_stores(sources, targets, {str(row["project_id"]): row["marker_key"] for row in bindings})
    connection.commit()
    if previous is None or not previous["inventory_ready"]:
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = 0")
            _build_inventory(cursor, schema)
            _order_by_segments(cursor, schema, source_roots)
            cursor.execute(f"UPDATE {schema}.project_payload_migration SET inventory_ready = true")
        connection.commit()
    return False


def migrate_project_storage(repository, *, release_source: bool, batch_objects: int,
                            batch_bytes: int, report: Callable[[dict], None],
                            source_roots: list[Path] | None = None) -> None:
    """Transfer one object at a time, and reclaim source space after bounded batches."""
    config = repository.config
    schema = repository.schema
    cold, hot = config.cold_storage.endpoint, config.hot_storage.endpoint
    sources = {storage.endpoint: create_skerrykv_store(storage) for storage in (config.cold_storage, config.hot_storage)}
    destinations = {project: create_skerrykv_store(storage) for project, storage in config.project_storage.items()}
    if batch_bytes < 1 or batch_objects < 1:
        raise ValueError("Migration batch bounds must be positive.")
    # Use a dedicated database connection so the session advisory lock cannot
    # leak into the application pool if a network error interrupts cleanup.
    from psycopg import connect
    from psycopg.rows import dict_row

    with connect(config.database.dsn, row_factory=dict_row) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired", (f"{schema}:project-payload-migration",))
            if not cursor.fetchone()["acquired"]:
                raise RuntimeError("Project payload migration is already running.")
        if _initialize(connection, schema, sources, destinations, cold=cold, hot=hot,
                       release_source=release_source, source_roots=source_roots or []):
            report({"status": "already_complete"})
            return

        def reclaim() -> tuple[int, int]:
            if not release_source:
                return 0, 0
            count = 0
            while released := _release_verified(connection, schema, sources, destinations, batch_objects):
                count += released
            return count, _collect(sources)

        if release_source:
            reclaim()
        while True:
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    WITH batch AS (
                        SELECT object_key, segment_order FROM {schema}.project_payload_migration_objects
                        WHERE NOT verified ORDER BY segment_order NULLS LAST, object_key LIMIT %s
                    )
                    SELECT batch.object_key, array_agg(refs.project_id ORDER BY refs.project_id) AS projects
                    FROM batch JOIN {schema}.project_payload_migration_refs refs USING (object_key)
                    GROUP BY batch.object_key, batch.segment_order
                    ORDER BY batch.segment_order NULLS LAST, batch.object_key
                """, (batch_objects,))
                rows = cursor.fetchall()
            connection.commit()
            if not rows:
                break

            copied = 0
            verified = 0
            try:
                for row in rows:
                    key = row["object_key"]
                    source, size, digest = _find_source(sources, key)
                    if source is None:
                        raise RuntimeError(f"Required payload {key!r} is missing from both shared stores.")
                    owners = [destinations[str(project)] for project in row["projects"]]
                    transfer_bytes = size * len(owners)
                    if verified and copied + transfer_bytes > batch_bytes:
                        break
                    _copy_object(source, owners, key, size, digest)
                    with connection.cursor() as cursor:
                        cursor.execute(f"""
                            UPDATE {schema}.project_payload_migration_objects SET verified = true
                            WHERE object_key = %s
                        """, (key,))
                    connection.commit()
                    verified += 1
                    copied += transfer_bytes
            except SkerryKVHTTPError as exc:
                if exc.status_code != 507:
                    raise
                released, reclaimed = reclaim()
                if verified or reclaimed:
                    report({"status": "reclaimed", "verified_objects": verified, "released_objects": released, "reclaimed_bytes": reclaimed})
                    continue
                raise RuntimeError("SkerryKV reached its disk reserve. Free space or relocate a destination store while keeping its endpoint and namespace, then resume.") from exc
            released, reclaimed = reclaim()
            report({"status": "batch_complete", "verified_objects": verified, "logical_bytes": copied,
                    "released_objects": released, "reclaimed_bytes": reclaimed})

        with connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) AS total FROM {schema}.project_payload_migration_objects")
            verified_objects = cursor.fetchone()["total"]
            cursor.execute(f"SELECT count(*) AS total FROM {schema}.project_payload_stores")
            projects = cursor.fetchone()["total"]
            cursor.execute(f"UPDATE {schema}.project_payload_stores SET ready = true")
            cursor.execute(f"""
                UPDATE {schema}.project_payload_migration SET completed_at = now(), verified_objects = %s
            """, (verified_objects,))
            cursor.execute(f"""
                TRUNCATE {schema}.project_payload_migration_refs, {schema}.project_payload_migration_objects
            """)
        connection.commit()
        report({"status": "complete", "projects": projects, "verified_objects": verified_objects})


def bind_new_project_store(repository, project_id: str) -> None:
    """Provision a dedicated endpoint for a new, empty project after cutover."""
    schema = repository.schema
    config = repository.config
    if project_id not in config.project_storage:
        raise ValueError("Configure the project's dedicated SkerryKV endpoint first.")
    targets = {project: create_skerrykv_store(storage) for project, storage in config.project_storage.items()}
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS acquired", (f"{schema}:project-payload-migration",))
        if not cursor.fetchone()["acquired"]:
            raise RuntimeError("Project payload migration is already running.")
        cursor.execute(f"SELECT completed_at, source_markers FROM {schema}.project_payload_migration")
        migration = cursor.fetchone()
        if migration is None or migration["completed_at"] is None:
            raise RuntimeError("Complete the deployment-wide project storage migration first.")
        cursor.execute(f"SELECT id FROM {schema}.projects WHERE id = %s FOR UPDATE", (project_id,))
        if cursor.fetchone() is None:
            raise ValueError("Project does not exist.")
        cursor.execute(f"SELECT project_id, endpoint, marker_key FROM {schema}.project_payload_stores")
        for row in cursor.fetchall():
            owner = str(row["project_id"])
            store = targets.get(owner)
            if store is None or store.endpoint != row["endpoint"]:
                raise RuntimeError(f"Configured storage for existing project {owner} does not match its binding.")
            if owner == project_id:
                if not store.key_exists(row["marker_key"]):
                    raise RuntimeError("The project's endpoint does not serve its recorded namespace.")
                return
        cursor.execute("SET LOCAL statement_timeout = 0")
        for query in _inventory_queries(schema):
            cursor.execute(f"SELECT 1 FROM ({query}) refs WHERE project_id = %s LIMIT 1", (project_id,))
            if cursor.fetchone() is not None:
                raise RuntimeError("This project already has payload references and cannot be bound as an empty project.")
        target = targets[project_id]
        if any(target.key_exists(key) for key in migration["source_markers"].values()):
            raise RuntimeError("A new project endpoint points to a legacy shared namespace.")
        marker = _write_marker(target, project_id)
        _verify_independent_stores({}, targets, {project_id: marker})
        cursor.execute(
            f"""INSERT INTO {schema}.project_payload_stores(project_id, endpoint, marker_key, ready)
                VALUES (%s, %s, %s, true)""",
            (project_id, targets[project_id].endpoint, marker),
        )
