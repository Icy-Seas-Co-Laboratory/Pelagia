"""Transactional removal of an inactive project's PostgreSQL records."""

from __future__ import annotations

import hashlib
from graphlib import CycleError, TopologicalSorter
from collections.abc import Iterable
from typing import Any
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from ..services.project_storage_migration import _inventory_queries
from .project_archive_inventory import TableRule, _EXCLUDED_TABLES, _TABLE_RULES, _schema_columns


_OPERATIONAL_TABLES = (
    "frame_processing_status", "job_claim_project_turns", "job_claim_user_turns",
    "job_claim_ml_project_turns", "job_claim_ml_user_turns", "logs", "project_memberships",
    "project_payload_stores", "project_processing_status_snapshots", "user_sessions",
)
_REVISION_POINTERS = {
    "processing_presets": "processing_presets_current_revision_fkey",
    "explorer_experiments": "explorer_experiments_current_revision_fkey",
}

_DETACH_KEEP = {"projects", "project_asset_lifecycle", "project_memberships"}


def _project_rules(cursor: Any, schema: str) -> tuple[dict[str, set[str]], dict[str, TableRule]]:
    columns = _schema_columns(cursor, schema)
    rules = {rule.table: rule for rule in _TABLE_RULES if rule.table in columns}
    rules.update({
        table: TableRule(table) for table in _OPERATIONAL_TABLES
        if table in columns and "project_id" in columns[table]
    })
    unknown = set(columns) - rules.keys() - _EXCLUDED_TABLES.keys()
    if unknown:
        raise ValueError(f"Project ownership is undefined for tables: {', '.join(sorted(unknown))}.")
    return columns, rules


def purge_project(
    repository: Any, project_id: UUID, *, expected_key: str, online: bool = False,
) -> dict[str, Any]:
    """Remove scoped database rows, rolling back on unplanned FK or trigger effects."""
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        if not online:
            cursor.execute("LOCK TABLE {}.projects IN SHARE ROW EXCLUSIVE MODE".format(schema))
        cursor.execute(
            f"SELECT project_key, is_active FROM {schema}.projects WHERE id=%s FOR UPDATE",
            (project_id,),
        )
        project = cursor.fetchone()
        if project is None or project["project_key"] != expected_key:
            raise ValueError("Project UUID and confirmation key must identify the same project.")
        if project["is_active"]:
            raise ValueError("Deactivate the project before permanently deleting its records.")

        columns, rules = _project_rules(cursor, schema)

        if online:
            # Project row locks exclude activation and new scoped claims.
            cursor.execute(
                f"""SELECT 1 FROM {schema}.processing_jobs
                    WHERE project_id=%s AND status IN ('leased','working') LIMIT 1""",
                (project_id,),
            )
        else:
            cursor.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
                sql.SQL(", ").join(sql.Identifier(schema, table) for table in sorted(columns) if table != "projects"),
            ))
            cursor.execute(f"SELECT 1 FROM {schema}.processing_jobs WHERE status IN ('leased','working') LIMIT 1")
        if cursor.fetchone() is not None:
            raise ValueError("Drain active worker leases before running a project purge.")
        cursor.execute(
            f"""SELECT 1 FROM {schema}.processing_submissions
                WHERE project_id=%s AND claim_token IS NOT NULL
                  AND claim_expires_at > statement_timestamp() LIMIT 1""",
            (project_id,),
        )
        if cursor.fetchone() is not None:
            raise ValueError("Wait for claimed project submissions to finish or expire before purging.")
        cursor.execute(f"SELECT 1 FROM {schema}.project_archives WHERE project_id=%s LIMIT 1", (project_id,))
        if cursor.fetchone() is not None:
            raise ValueError("The project has registered archives that still reference its identity.")
        cursor.execute(f"SELECT 1 FROM {schema}.project_payload_migration_refs WHERE project_id=%s LIMIT 1", (project_id,))
        if cursor.fetchone() is not None:
            raise ValueError("The project is bound to a payload migration.")
        cursor.execute(
            f"""SELECT state, active_finalization_id FROM {schema}.project_asset_lifecycle
                WHERE project_id=%s FOR UPDATE""",
            (project_id,),
        )
        lifecycle = cursor.fetchone()
        if lifecycle is None or lifecycle["state"] != "open" or lifecycle["active_finalization_id"] is not None:
            raise ValueError("The project's scientific data must be open before purging its records.")

        order = _deletion_order(cursor, schema, rules)
        before = _write_counts(cursor)
        candidates = _record_payload_candidates(cursor, schema, project_id)
        updated: dict[str, int] = {}
        for table in _REVISION_POINTERS.keys() & rules.keys():
            cursor.execute(f"""
                UPDATE {schema}.{table} SET current_revision_id=NULL
                WHERE project_id=%s AND current_revision_id IS NOT NULL
            """, (project_id,))
            updated[table] = cursor.rowcount

        deleted: dict[str, int] = {}
        for table in order:
            rule = rules[table]
            if rule.joins:
                cursor.execute(f"""
                    DELETE FROM {schema}.{table} target
                    USING (SELECT item.tableoid, item.ctid FROM {rule.from_sql(schema)}
                           WHERE {rule.predicate}) owned
                    WHERE target.tableoid=owned.tableoid AND target.ctid=owned.ctid
                """, (project_id,))
            else:
                cursor.execute(f"DELETE FROM {schema}.{table} item WHERE {rule.predicate}", (project_id,))
            deleted[table] = cursor.rowcount
        if deleted["projects"] != 1:
            raise RuntimeError("The selected project record was not removed.")
        _check_side_effects(cursor, schema, before, deleted, updated)
        connection.commit()
    return {
        "project_id": str(project_id), "project_key": expected_key,
        "deleted_rows": {table: count for table, count in deleted.items() if count},
        "new_payload_candidates": candidates,
        "payload_reclamation": "requires_reference_checked_cleanup",
    }


def get_project_removal(repository: Any, project_id: UUID) -> dict[str, Any] | None:
    with repository.connect() as connection:
        return connection.execute(
            f"SELECT * FROM {repository.schema}.project_removal_operations WHERE project_id=%s",
            (project_id,),
        ).fetchone()


def _lock_project_writes(cursor: Any, schema: str, relations: Iterable[str]) -> None:
    cursor.execute("SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,0)) AS acquired",
                   (f"{schema}:project-payload-migration",))
    if not cursor.fetchone()["acquired"]:
        raise ValueError("Finish the active project payload storage migration first.")
    # Wait for transactions that started before the durable row fence.
    cursor.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
        sql.SQL(", ").join(sql.Identifier(schema, name) for name in sorted(relations)),
    ))


def freeze_project_for_archive(
    repository: Any, project_id: UUID, *, expected_key: str,
) -> dict[str, Any]:
    """Fence scientific writes after the inactive project's work has drained."""
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        columns, _ = _project_rules(cursor, schema)
        _lock_project_writes(cursor, schema, columns)
        cursor.execute(f"""SELECT p.updated_at, l.revision
            FROM {schema}.projects p JOIN {schema}.project_asset_lifecycle l ON l.project_id=p.id
            WHERE p.id=%s AND p.project_key=%s AND NOT p.is_active AND l.state IN ('open','finalized')
              AND NOT EXISTS (SELECT 1 FROM {schema}.processing_jobs
                              WHERE project_id=p.id AND status IN ('leased','working'))
              AND NOT EXISTS (SELECT 1 FROM {schema}.processing_submissions
                              WHERE project_id=p.id AND claim_token IS NOT NULL
                                AND claim_expires_at > statement_timestamp())
              AND NOT EXISTS (SELECT 1 FROM {schema}.project_payload_migration_refs WHERE project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM {schema}.project_removal_operations WHERE project_id=p.id)
            FOR UPDATE OF p,l""", (project_id, expected_key))
        project = cursor.fetchone()
        if project is None:
            raise ValueError("Confirm the inactive project key and drain jobs and lifecycle transitions before freezing.")
        cursor.execute(f"""INSERT INTO {schema}.project_archive_fences
            (project_id,id,project_updated_at,lifecycle_revision) VALUES (%s,%s,%s,%s)
            ON CONFLICT (project_id) DO NOTHING""",
            (project_id, uuid4(), project["updated_at"], project["revision"]),
        )
        cursor.execute(f"SELECT * FROM {schema}.project_archive_fences WHERE project_id=%s", (project_id,))
        fence = cursor.fetchone()
        connection.commit()
        return fence


def release_project_archive_fence(repository: Any, project_id: UUID, *, expected_key: str) -> None:
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute(
            f"SELECT id FROM {schema}.projects WHERE id=%s AND project_key=%s FOR UPDATE",
            (project_id, expected_key),
        )
        if cursor.fetchone() is None:
            raise ValueError("Project UUID and confirmation key must identify the same project.")
        cursor.execute(f"SELECT 1 FROM {schema}.project_removal_operations WHERE project_id=%s", (project_id,))
        if cursor.fetchone() is not None:
            raise ValueError("The archive fence cannot be released once project removal has started.")
        cursor.execute(f"DELETE FROM {schema}.project_archive_fences WHERE project_id=%s", (project_id,))
        connection.commit()


def start_project_removal(
    repository: Any,
    project_id: UUID,
    *,
    expected_key: str,
    actor_id: str,
    reason: str,
    archive_id: UUID | None = None,
    online: bool = True,
) -> dict[str, Any]:
    """Fence an inactive project and capture a resumable deletion plan."""
    if not reason.strip() or len(reason) > 1000 or not actor_id.strip():
        raise ValueError("Project removal requires an actor and a reason of 1 to 1000 characters.")
    schema = repository.schema
    mode = "detach" if archive_id is not None else "delete"
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"{schema}:remove:{project_id}",))
        cursor.execute(
            f"SELECT * FROM {schema}.project_removal_operations WHERE project_id=%s FOR UPDATE",
            (project_id,),
        )
        existing = cursor.fetchone()
        if existing is not None:
            if (existing["project_key"], existing["mode"], existing["archive_id"]) != (expected_key, mode, archive_id):
                raise ValueError("A different removal operation already exists for this project.")
            return existing

        store = _dedicated_store_binding(cursor, schema, project_id)
        if store is not None:
            if not store["ready"]:
                raise ValueError("The project's dedicated payload namespace is not ready.")
            _verify_dedicated_store(repository, project_id, store["endpoint"], store["marker_key"])

        columns, rules = _project_rules(cursor, schema)
        _lock_project_writes(cursor, schema, columns)
        cursor.execute(
            f"SELECT project_key,is_active,updated_at FROM {schema}.projects WHERE id=%s FOR UPDATE",
            (project_id,),
        )
        project = cursor.fetchone()
        if project is None or project["project_key"] != expected_key:
            raise ValueError("Project UUID and confirmation key must identify the same project.")
        if project["is_active"]:
            raise ValueError("Deactivate the project before removing its local data.")
        cursor.execute(f"""SELECT
            EXISTS(SELECT 1 FROM {schema}.processing_jobs
                   WHERE project_id=%s AND status IN ('leased','working')) AS jobs,
            EXISTS(SELECT 1 FROM {schema}.processing_submissions
                   WHERE project_id=%s AND claim_token IS NOT NULL
                     AND claim_expires_at > statement_timestamp()) AS submissions,
            EXISTS(SELECT 1 FROM {schema}.project_payload_migration_refs WHERE project_id=%s) AS migration,
            EXISTS(SELECT 1 FROM {schema}.project_archives WHERE project_id=%s) AS archives
            """, (project_id, project_id, project_id, project_id))
        gates = cursor.fetchone()
        if gates["jobs"] or gates["submissions"] or gates["migration"]:
            raise ValueError("Drain project leases and finish its payload migration before removal.")
        if not online:
            cursor.execute(f"SELECT 1 FROM {schema}.processing_jobs WHERE status IN ('leased','working') LIMIT 1")
            if cursor.fetchone() is not None:
                raise ValueError("Drain deployment worker leases or use online project removal.")
        cursor.execute(
            f"SELECT state,revision FROM {schema}.project_asset_lifecycle WHERE project_id=%s FOR UPDATE",
            (project_id,),
        )
        lifecycle = cursor.fetchone()
        if lifecycle is None or lifecycle["state"] not in {"open", "finalized"}:
            raise ValueError("Wait for the scientific lifecycle transition to finish before removal.")
        if archive_id is not None:
            _require_verified_archive(
                cursor, repository, project_id, archive_id, lifecycle["revision"], project["updated_at"],
            )
        elif gates["archives"]:
            raise ValueError("This project has registered archives. Detach local data to preserve its catalog.")

        else:
            cursor.execute(f"SELECT 1 FROM {schema}.project_archive_fences WHERE project_id=%s", (project_id,))
            if cursor.fetchone() is not None:
                raise ValueError("Release the archive fence before deleting this project without an archive.")

        order = _deletion_order(cursor, schema, rules)
        if archive_id is not None:
            order = tuple(name for name in order if name not in _DETACH_KEEP)
        if store != _dedicated_store_binding(cursor, schema, project_id):
            raise ValueError("The dedicated store binding changed during removal preflight. Retry the operation.")
        cursor.execute(
            f"""INSERT INTO {schema}.project_removal_operations (
                id,project_id,project_key,mode,archive_id,actor_id,reason,table_order,store_endpoint,store_marker)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (uuid4(), project_id, expected_key, mode, archive_id, actor_id, reason.strip(), Jsonb(order),
             None if store is None else store["endpoint"], None if store is None else store["marker_key"]),
        )
        operation = cursor.fetchone()
        cursor.execute("SELECT set_config('pelagia.remove_project',%s,true)", (str(project_id),))
        cursor.execute(f"""UPDATE {schema}.project_asset_lifecycle
            SET state='open',active_finalization_id=NULL,updated_at=NOW()
            WHERE project_id=%s AND (state<>'open' OR active_finalization_id IS NOT NULL)""", (project_id,))
        for table in _REVISION_POINTERS.keys() & rules.keys():
            cursor.execute(f"""UPDATE {schema}.{table} SET current_revision_id=NULL
                WHERE project_id=%s AND current_revision_id IS NOT NULL""", (project_id,))
        connection.commit()
        return operation


def _require_verified_archive(
    cursor: Any, repository: Any, project_id: UUID, archive_id: UUID,
    lifecycle_revision: int, project_updated_at: Any,
) -> None:
    schema = repository.schema
    cursor.execute(f"""SELECT l.locator, r.manifest_sha256 FROM {schema}.project_archive_restore_receipts r
        JOIN {schema}.project_archive_fences f ON f.project_id=r.project_id AND f.id=r.fence_id
        JOIN {schema}.project_archives a ON a.id=r.archive_id AND a.project_id=r.project_id
                                          AND a.catalog_sha256=r.catalog_sha256
        JOIN {schema}.project_archive_locations l ON l.archive_id=a.id AND l.artifact_kind='directory'
            AND l.availability='available' AND l.artifact_sha256=r.manifest_sha256
        WHERE r.project_id=%s AND r.archive_id=%s
          AND r.lifecycle_revision=f.lifecycle_revision AND f.lifecycle_revision=%s
          AND r.project_updated_at=f.project_updated_at AND f.project_updated_at=%s""",
        (project_id, archive_id, lifecycle_revision, project_updated_at),
    )
    locations = cursor.fetchall()
    if not locations:
        raise ValueError("Local detachment requires an independently restored archive at this frozen project revision.")
    root = repository.config.artifacts.project_archive_root
    if root is None:
        raise ValueError("Local detachment needs an explicitly configured external archive root.")
    root = root.resolve()
    for location in locations:
        try:
            manifest = (root / location["locator"]).resolve(strict=True)
            if manifest.is_relative_to(root) and manifest.is_file():
                with manifest.open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() == location["manifest_sha256"]:
                        return
        except OSError:
            continue
    raise ValueError("A verified archive manifest is no longer accessible at its registered location.")


def _dedicated_store_binding(cursor: Any, schema: str, project_id: UUID) -> dict[str, Any] | None:
    cursor.execute(
        f"SELECT endpoint,marker_key,ready FROM {schema}.project_payload_stores WHERE project_id=%s",
        (project_id,),
    )
    return cursor.fetchone()


def _verify_dedicated_store(repository: Any, project_id: UUID, endpoint: str, marker_key: str) -> Any:
    from .blob_store import create_skerrykv_store

    storage = repository.config.project_storage.get(str(project_id))
    if storage is None:
        raise ValueError("The recorded dedicated store must be configured before removing its project.")
    store = create_skerrykv_store(storage)
    if store.endpoint != endpoint:
        raise ValueError("The configured dedicated store endpoint does not match the recorded project endpoint.")
    try:
        marker = store.get_store(marker_key)
    except KeyError as exc:
        raise ValueError("The endpoint does not contain the recorded project namespace marker.") from exc
    prefix = f"Pelagia project storage {project_id} ".encode()
    if len(marker) != len(prefix) + 16 or not marker.startswith(prefix):
        raise ValueError("The namespace marker does not identify this dedicated project.")
    return store


def step_project_removal(repository: Any, project_id: UUID, *, batch_size: int = 50_000) -> dict[str, Any]:
    """Commit one indexed deletion batch or one payload inventory statement."""
    if not 1 <= batch_size <= 100_000:
        raise ValueError("Removal batch size must be between 1 and 100000.")
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute(
            f"SELECT * FROM {schema}.project_removal_operations WHERE project_id=%s FOR UPDATE",
            (project_id,),
        )
        operation = cursor.fetchone()
        if operation is None:
            raise KeyError("No removal operation exists for this project.")
        if operation["status"] == "complete":
            return operation
        cursor.execute(f"SELECT is_active FROM {schema}.projects WHERE id=%s FOR UPDATE", (project_id,))
        project = cursor.fetchone()
        if project is None or project["is_active"]:
            raise ValueError("The removal project is unavailable or active.")
        cursor.execute("SELECT set_config('pelagia.remove_project',%s,true)", (str(project_id),))

        inventory = list(_inventory_queries(schema)) if operation["store_marker"] is None else []
        payload_step = operation["payload_phase"]
        if payload_step < len(inventory):
            count = _record_payload_query(cursor, schema, project_id, inventory[payload_step])
            cursor.execute(f"""UPDATE {schema}.project_removal_operations
                SET payload_phase=payload_phase+1,
                    new_payload_candidates=new_payload_candidates+%s,updated_at=NOW()
                WHERE project_id=%s RETURNING *""", (count, project_id))
        else:
            order = operation["table_order"]
            phase = operation["phase"]
            _, rules = _project_rules(cursor, schema)
            current_order = _deletion_order(cursor, schema, rules)
            if operation["mode"] == "detach":
                current_order = tuple(name for name in current_order if name not in _DETACH_KEEP)
            if list(current_order) != order:
                raise ValueError("The project ownership or deletion order changed since removal was started.")

            deleted = dict(operation["deleted_rows"])
            after = operation["batch_after"]
            if phase < len(order):
                table = order[phase]
                before = _write_counts(cursor)
                count, after = _delete_project_batch(cursor, schema, rules[table], project_id, batch_size, after)
                _check_side_effects(cursor, schema, before, {table: count}, {})
                if count:
                    deleted[table] = deleted.get(table, 0) + count
                if count < batch_size or table == "projects":
                    # A final scan with no key bound catches an older row that
                    # moved into scope after its key has already been visited.
                    cursor.execute(f"SELECT 1 FROM {rules[table].from_sql(schema)} WHERE {rules[table].predicate} LIMIT 1",
                                   (project_id,))
                    if cursor.fetchone() is None:
                        phase += 1
                    after = None
            status = "complete" if phase == len(order) else "deleting"
            cursor.execute(f"""UPDATE {schema}.project_removal_operations
                SET phase=%s,status=%s,deleted_rows=%s,batch_after=%s,updated_at=NOW()
                WHERE project_id=%s RETURNING *""",
                (phase, status, Jsonb(deleted), None if after is None else Jsonb(after), project_id),
            )
        result = cursor.fetchone()
        connection.commit()
        return result


def _delete_project_batch(
    cursor: Any, schema: str, rule: TableRule, project_id: UUID, batch_size: int, after: list | None,
) -> tuple[int, list | None]:
    cursor.execute("""
        SELECT c.relkind, a.attname, a.atttypid::regtype::text AS key_type
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_constraint p ON p.conrelid=c.oid AND p.contype='p' AND cardinality(p.conkey)=1
        LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=p.conkey[1]
        WHERE n.nspname=%s AND c.relname=%s
    """, (schema, rule.table))
    relation = cursor.fetchone()
    regular = relation["relkind"] == "r"
    keys: list[tuple[str, str]] = []
    if rule.table == "processing_recipe_products":
        keys = [("checkpoint_id", "uuid"), ("product_key", "text")]
    elif regular and relation["key_type"] in {"uuid", "bigint", "integer"}:
        keys = [(relation["attname"], relation["key_type"])]

    scope = sql.SQL(rule.predicate)
    params: list[Any] = [project_id]
    key_names = sql.SQL(",").join(sql.Identifier(name) for name, _ in keys)
    sort_keys = sql.SQL(",").join(sql.Identifier("item", name) for name, _ in keys)
    fields = sql.SQL(", ") + sort_keys if keys else sql.SQL("")
    sort = sql.SQL("ORDER BY ") + sort_keys if keys else sql.SQL("")
    if after is not None:
        casts = sql.SQL(",").join(sql.SQL("%s::") + sql.SQL(kind) for _, kind in keys)
        scope += sql.SQL(" AND ({}) > ({})").format(sort_keys, casts)
        params.extend(after)
    params.append(batch_size)
    if regular:
        match = sql.SQL("target.ctid=ANY(ARRAY(SELECT ctid FROM owned))")
    else:
        match = sql.SQL("(target.tableoid,target.ctid) IN (SELECT tableoid,ctid FROM owned)")
    descending = sql.SQL(",").join(sql.Identifier(name) + sql.SQL(" DESC") for name, _ in keys)
    key_result = (sql.SQL("(SELECT jsonb_build_array({}) FROM owned ORDER BY {} LIMIT 1)").format(
        key_names, descending,
    ) if keys else sql.SQL("NULL"))
    cursor.execute(sql.SQL("""
        WITH owned AS MATERIALIZED (
            SELECT item.tableoid,item.ctid{fields}
            FROM {source} WHERE {scope} {sort} LIMIT %s
        ), removed AS (
            DELETE FROM {table} target WHERE {match} RETURNING 1
        )
        SELECT count(*) AS removed,{key_result} AS last_key FROM removed
    """).format(
        fields=fields, source=sql.SQL(rule.from_sql(schema)), scope=scope, sort=sort,
        table=sql.Identifier(schema, rule.table), match=match, key_result=key_result,
    ), params)
    result = cursor.fetchone()
    return result["removed"], result["last_key"]


def _record_payload_query(cursor: Any, schema: str, project_id: UUID, query: str) -> int:
    cursor.execute(f"""
        INSERT INTO {schema}.object_gc_candidates (hash)
        SELECT object_key FROM ({query}) candidates
        WHERE project_id=%s AND object_key ~ '^[a-f0-9]{{64}}$'
        ON CONFLICT (hash) DO NOTHING
    """, (project_id,))
    return cursor.rowcount


def _record_payload_candidates(cursor: Any, schema: str, project_id: UUID) -> int:
    """Remember detached content addresses, with ownership checked again before removal."""
    return sum(_record_payload_query(cursor, schema, project_id, query) for query in _inventory_queries(schema))


def _deletion_order(cursor: Any, schema: str, rules: dict[str, TableRule]) -> tuple[str, ...]:
    cursor.execute("""
        SELECT child.relname AS child, parent.relname AS parent, constraint_row.conname AS name
        FROM pg_constraint constraint_row
        JOIN pg_class child ON child.oid=constraint_row.conrelid
        JOIN pg_class parent ON parent.oid=constraint_row.confrelid
        JOIN pg_namespace namespace ON namespace.oid=child.relnamespace
        WHERE namespace.nspname=%s AND parent.relnamespace=child.relnamespace
          AND constraint_row.contype='f'
    """, (schema,))
    dependencies: dict[str, set[str]] = {table: set() for table in rules}
    for row in cursor.fetchall():
        child, parent = row["child"], row["parent"]
        if child == "project_asset_lifecycle" and row["name"] == "project_asset_lifecycle_active_finalization_fkey":
            continue  # Purge admission requires a null active-finalization pointer.
        if child != parent and child in rules and parent in rules and row["name"] != _REVISION_POINTERS.get(child):
            dependencies[parent].add(child)
    for table, rule in rules.items():
        for owner in rules:
            if f"JOIN {{schema}}.{owner} " in rule.joins:
                dependencies[owner].add(table)
        if table != "projects":
            dependencies["projects"].add(table)
    if "project_asset_lifecycle" in dependencies:
        dependencies["project_asset_lifecycle"].update(rules.keys() - {"projects", "project_asset_lifecycle"})
    try:
        return tuple(TopologicalSorter({
            table: sorted(dependencies[table]) for table in sorted(dependencies)
        }).static_order())
    except CycleError as exc:
        raise ValueError(f"Project dependencies have an unsupported deletion cycle: {exc.args[1]}.") from exc


def _write_counts(cursor: Any) -> dict[tuple[str, str], tuple[int, int, int]]:
    cursor.execute("""
        SELECT namespace.nspname AS schema_name, root.relname AS table_name,
               sum(stats.n_tup_del) AS deleted, sum(stats.n_tup_upd) AS updated,
               sum(stats.n_tup_ins) AS inserted
        FROM pg_stat_xact_user_tables stats
        JOIN pg_class root ON root.oid=coalesce(pg_partition_root(stats.relid),stats.relid)
        JOIN pg_namespace namespace ON namespace.oid=root.relnamespace
        GROUP BY namespace.nspname, root.relname
    """)
    return {
        (row["schema_name"], row["table_name"]): (int(row["inserted"]), int(row["updated"]), int(row["deleted"]))
        for row in cursor.fetchall()
    }


def _check_side_effects(
    cursor: Any, schema: str, before: dict[tuple[str, str], tuple[int, int, int]],
    deleted: dict[str, int], updated: dict[str, int],
) -> None:
    # Child-first deletion leaves FK cascades with no work to do.
    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    after = _write_counts(cursor)
    for relation in before.keys() | after.keys() | {(schema, name) for name in deleted}:
        namespace, name = relation
        prior = before.get(relation, (0, 0, 0))
        current = after.get(relation, (0, 0, 0))
        changes = tuple(end - start for start, end in zip(prior, current, strict=True))
        if relation == (schema, "object_gc_candidates") and changes[2] == 0:
            continue
        expected = (0, updated.get(name, 0), deleted.get(name, 0)) if namespace == schema else (0, 0, 0)
        if changes != expected:
            raise RuntimeError(f"Project purge caused an unplanned write on {namespace}.{name}.")
