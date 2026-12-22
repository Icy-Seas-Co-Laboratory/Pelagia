from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from time import monotonic, sleep
from urllib.parse import urlparse
from typing import Any, Iterable, Literal, Mapping, Sequence

from ..config import CoreConfig
from ..domain import AssetKind, ClassificationResultRecord, DetectionRecord, FrameRecord, JobStatus, ModelRecord, PipelineStage, PlannedRun, normalize_collections
from ..processing.roi_codec import roi_plane_index
from ..utils.serialization import json_ready
from ..utils.validation import validate_schema_name
from .blob_store import ProjectPayloadStoreUnavailable, create_skerrykv_store
from .skerrykv import SkerryKVError
from .count_sampling import count_sample
from .output import OutputStore


def _has_packed_roi_pair(detection: DetectionRecord) -> bool:
    """Whether two logical ROI planes share one packed payload object."""
    return bool(
        detection.roi_payload is not None
        and detection.mask_payload is not None
        and bytes(detection.roi_payload) == bytes(detection.mask_payload)
        and roi_plane_index(detection.roi_format) == 0
        and roi_plane_index(detection.mask_format) == 1
    )


try:
    import psycopg
    from psycopg import conninfo, sql
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover - exercised only when postgres extras are absent
    psycopg = None
    conninfo = None
    sql = None
    dict_row = None
    ConnectionPool = None


REQUIRED_SCHEMA_TABLES = (
    "schema_migrations",
    "users",
    "projects",
    "project_memberships",
    "project_removal_operations",
    "project_archive_fences",
    "project_archive_restore_receipts",
    "user_sessions",
    "runs",
    "raw_assets",
    "frames",
    "telemetry_sources",
    "telemetry_sensors",
    "telemetry_parameters",
    "telemetry_streams",
    "telemetry_observations",
    "timeline_event_types",
    "timeline_events",
    "detection_candidate",
    "detections_refined",
    "models",
    "classification_results",
    "classification_labels",
    "classification_inference_runs",
    "classification_inference_batches",
    "classification_inference_batch_items",
    "preset_ml_handoffs",
    "preset_ml_handoff_requests",
    "preset_ml_handoff_units",
    "preset_ml_result_chunks",
    "preset_ml_historical_result_archives",
    "preset_ml_historical_result_archive_members",
    "classification_evidence",
    "clustering_evidence",
    "embedding_evidence",
    "roi_label_annotations",
    "roi_annotation_reviews",
    "registry_workspaces",
    "registry_items",
    "processing_jobs",
    "job_claim_project_turns",
    "job_claim_user_turns",
    "job_claim_ml_project_turns",
    "job_claim_ml_user_turns",
    "export_artifacts",
    "processing_job_dependencies",
    "processing_job_dispatches",
    "processing_series",
    "processing_series_steps",
    "processing_work_units",
    "processing_submissions",
    "processing_submission_units",
    "processing_submission_jobs",
    "processing_runs",
    "processing_run_targets",
    "processing_presets",
    "processing_preset_revisions",
    "explorer_experiments",
    "explorer_experiment_revisions",
    "refinement_generations",
    "refinement_run_results",
    "refinement_generation_inputs",
    "versioned_refined_rois",
    "processing_recipe_checkpoints",
    "processing_recipe_products",
    "processing_recipe_product_pairs",
    "processing_recipe_roi_products",
    "scientific_selections",
    "scientific_selection_observations",
    "preferred_refinement_revisions",
    "project_processing_status_snapshots",
    "frame_processing_status",
    "worker_sessions",
    "job_events",
    "logs",
)

DEFAULT_PROJECT_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_PROJECT_KEY = "default"
PROJECT_ROLES = {"viewer", "editor", "manager", "admin"}
FRAME_PROCESSING_STATUS_VALUES = (
    "unknown",
    "queued",
    "leased",
    "working",
    "succeeded",
    "failed",
    "cancelled",
    "dead_lettered",
)
FRAME_PROCESSING_STATUSES = set(FRAME_PROCESSING_STATUS_VALUES)
PASSWORD_HASH_ITERATIONS = 260_000
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
DETECTION_INSERT_BATCH_ROWS = 250
DETECTION_INSERT_BATCH_BYTES = 8 * 1024 * 1024
# SkerryKV accepts at most 250 objects in a request and we intentionally keep
# the request body below its 64 MiB aggregation limit.  Refinement writes use
# the same limits even though their SQL rows are inserted one at a time: the
# blob round trips, rather than the inserts, are the expensive part.
HOT_STORAGE_BATCH_ITEMS = 250
HOT_STORAGE_BATCH_BYTES = 64 * 1024 * 1024


class RefinementPublicationLeaseLost(RuntimeError):
    """A refinement worker lost authority before its outputs could commit."""


_SUBMISSION_SET_KEYS = frozenset({
    "asset_ids", "frame_ids", "collection", "collections", "preprocessing_status",
    "candidate_detection_status", "roi_refinement_status", "refinement_state",
})


def _canonical_submission_request(value: Any, *, key: str | None = None) -> Any:
    """Canonicalize persisted selectors, including rows created before 0032."""
    if isinstance(value, Mapping):
        return {
            str(item_key): _canonical_submission_request(item_value, key=str(item_key))
            for item_key, item_value in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        normalized = [_canonical_submission_request(item) for item in value]
        if key in _SUBMISSION_SET_KEYS:
            return sorted({str(item) for item in normalized if item not in (None, "")})
        return normalized
    return value

_DETECTION_INSERT_VALUE_SQL = """
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    %s, %s, %s::jsonb, %s, %s, %s, %s::jsonb, %s::jsonb
"""


class ProjectAssetsFinalized(RuntimeError):
    """A scientific mutation crossed a sealed project lifecycle boundary."""


def _raise_project_lifecycle_error(exc: Exception) -> None:
    if getattr(exc, "sqlstate", None) == "55000" and "Project assets are" in str(exc):
        raise ProjectAssetsFinalized(str(exc).splitlines()[0]) from exc
    raise exc


@dataclass(frozen=True, slots=True)
class ClassificationEvidenceContext:
    """Run-scoped database identifiers required to persist classification evidence.

    A model's artifact and class mapping are invariant for a classification run.
    Resolving them once avoids repeating catalog writes for every ROI.
    """

    project_id: str
    inference_run_id: str
    model_artifact_id: str
    class_label_ids: Mapping[int, str]


@dataclass(frozen=True, slots=True)
class ClusteringEvidenceContext:
    """Run-scoped identifiers required to persist cluster evidence."""

    project_id: str
    inference_run_id: str
    model_artifact_id: str


@dataclass(frozen=True, slots=True)
class EmbeddingEvidenceContext:
    """Run-scoped identifiers required to persist embedding evidence."""

    project_id: str
    inference_run_id: str
    model_artifact_id: str


class _OutputCursor:
    """Delegate a psycopg cursor while retaining its output transaction."""

    def __init__(self, cursor: Any, connection: "_OutputConnection") -> None:
        self._cursor = cursor
        self._output_connection = connection

    def __enter__(self) -> "_OutputCursor":
        self._cursor.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool | None:
        return self._cursor.__exit__(exc_type, exc_value, traceback)

    @property
    def connection(self) -> "_OutputConnection":
        return self._output_connection

    def __iter__(self) -> "_OutputCursor":
        return self

    def __next__(self) -> Any:
        return next(self._cursor)

    def execute(self, query, params=None, *, prepare=None, binary=None):
        kwargs = {}
        if prepare is not None:
            kwargs["prepare"] = prepare
        if binary is not None:
            kwargs["binary"] = binary
        try:
            self._cursor.execute(query, params, **kwargs)
        except Exception as exc:
            _raise_project_lifecycle_error(exc)
        return self

    def executemany(self, query, params_seq, *, returning=False):
        try:
            if returning:
                self._cursor.executemany(query, params_seq, returning=True)
            else:
                self._cursor.executemany(query, params_seq)
        except Exception as exc:
            _raise_project_lifecycle_error(exc)
        return self

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)


class _OutputConnection:
    """Queue operational output until the associated SQL transaction commits."""

    def __init__(self, connection: Any, repository: "PostgresRepository") -> None:
        self._connection = connection
        self._repository = repository
        self._pending_output: list[tuple[str, dict[str, Any]]] = []

    def cursor(self, *args, **kwargs) -> _OutputCursor:
        return _OutputCursor(self._connection.cursor(*args, **kwargs), self)

    def execute(self, query, params=None, *, prepare=None, binary=None) -> _OutputCursor:
        cursor = self.cursor()
        return cursor.execute(query, params, prepare=prepare, binary=binary)

    def queue_output(self, record: dict[str, Any], *, stream: str) -> dict[str, Any]:
        self._pending_output.append((stream, record))
        return record

    def commit(self) -> None:
        self._connection.commit()
        self.flush_output()

    def rollback(self) -> None:
        try:
            self._connection.rollback()
        finally:
            self.discard_output()

    def flush_output(self) -> None:
        pending, self._pending_output = self._pending_output, []
        for stream, record in pending:
            self._repository._write_output(record, stream=stream)

    def discard_output(self) -> None:
        self._pending_output.clear()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


def _initial_job_progress(
    stage: str,
    status: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Seed queued jobs with known work-unit totals for aggregate progress."""
    total = 0
    unit = "units"
    if stage in {
        PipelineStage.PREPROCESS_FRAMES.value,
        PipelineStage.SEGMENT.value,
        PipelineStage.BACKGROUND_FRAMES.value,
    }:
        frame_ids = [value for value in payload.get("frame_ids") or [] if value]
        if payload.get("frame_id"):
            frame_ids.append(payload["frame_id"])
        total = len(dict.fromkeys(str(frame_id) for frame_id in frame_ids))
        unit = "frames"
    elif stage == PipelineStage.ROI_REFINEMENT.value:
        total = len(dict.fromkeys(str(value) for value in payload.get("detection_ids") or [] if value))
        unit = "rois"
    elif stage == PipelineStage.CLASSIFY.value:
        total = len(dict.fromkeys(str(value) for value in payload.get("roi_ids") or [] if value))
        unit = "rois"
    elif stage == PipelineStage.FEATURE_SPACE_ANALYSIS.value:
        total = 1
        unit = "analysis"

    if total <= 0:
        return {}
    return {
        "schema_version": 1,
        "stage": stage,
        "unit": unit,
        "total": total,
        "completed": 0,
        "failed": 0,
        "skipped": 0,
        "percent": 0.0,
        "current": {},
        "secondary": {},
        "rates": {"units_per_second": None},
        "message": f"{status} for {total} {unit}",
    }


def render_schema(schema: str = "seasight") -> str:
    schema = validate_schema_name(schema)
    template = files(__package__).joinpath("sql", "schema.sql").read_text(encoding="utf-8")
    return template.replace("{schema}", schema).strip()


def available_migrations() -> list[dict[str, str]]:
    migrations_dir = files(__package__).joinpath("sql", "migrations")
    if not migrations_dir.is_dir():
        return []
    migrations = []
    for item in sorted(migrations_dir.iterdir(), key=lambda path: path.name):
        if not item.name.endswith(".sql"):
            continue
        template = item.read_text(encoding="utf-8")
        migrations.append(
            {
                "migration_id": item.name.removesuffix(".sql"),
                "filename": item.name,
                "description": template.splitlines()[0].removeprefix("--").strip() if template.splitlines() else "",
                "checksum": hashlib.sha256(template.encode("utf-8")).hexdigest(),
                "template": template,
            }
        )
    return migrations


_COMPATIBLE_LEGACY_MIGRATION_CHECKSUMS = {
    # The known historical 0059 body produced the same live catalog as the
    # current body. Accept only this verified pair without rewriting its ledger
    # row; including the expected hash makes any future body change fail closed.
    (
        "0059_recipe_stage_reuse",
        "e7a7064427edddcbd0ee3f04ab78991210a9f22fb9f7689db13f8e028b802f53",
    ): frozenset({
        "e6f0030b6f26e295def85f0d587b4fd3dd6da421a446ad1d73d3f1fb78504cbe",
    }),
}


def _migration_checksum_is_compatible(
    migration_id: str, expected_checksum: str, applied_checksum: str,
) -> bool:
    if applied_checksum == expected_checksum:
        return True
    return applied_checksum in _COMPATIBLE_LEGACY_MIGRATION_CHECKSUMS.get(
        (migration_id, expected_checksum), frozenset(),
    )


def render_migration(migration: dict[str, str], schema: str) -> str:
    return migration["template"].replace("{schema}", validate_schema_name(schema)).strip()


def _require_psycopg() -> None:
    if psycopg is None or ConnectionPool is None:
        raise RuntimeError("psycopg and psycopg-pool are required for PostgreSQL operations. Install Pelagia[postgres].")


def _event_level(event_type: str) -> str:
    lowered = event_type.lower()
    if any(token in lowered for token in ("failed", "error", "dead_lettered")):
        return "error"
    if any(token in lowered for token in ("retry", "requeued", "paused", "shutdown")):
        return "warning"
    if any(token in lowered for token in ("heartbeat", "touched", "progress")):
        return "debug"
    return "info"


def _event_message(event_type: str, payload: dict[str, Any]) -> str:
    if event_type.startswith("job."):
        stage = payload.get("stage")
        suffix = f" for {stage}" if stage else ""
        return f"Job event {event_type}{suffix}"
    if event_type.startswith("worker."):
        worker_id = payload.get("worker_id")
        suffix = f" for {worker_id}" if worker_id else ""
        return f"Worker event {event_type}{suffix}"
    return event_type.replace(".", " ")


def _redact_output_secrets(value: Any) -> Any:
    """Remove worker claim credentials from diagnostic output recursively."""

    if isinstance(value, Mapping):
        return {
            str(key): _redact_output_secrets(item)
            for key, item in value.items()
            if str(key).lower() != "lease_token"
        }
    if isinstance(value, (list, tuple)):
        return [_redact_output_secrets(item) for item in value]
    return value


def hash_password(password: str, *, iterations: int = PASSWORD_HASH_ITERATIONS) -> str:
    """Hash a password using only stdlib primitives for the initial auth foundation."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        int(iterations),
    )
    return f"pbkdf2_sha256${int(iterations)}${salt}${digest.hex()}"


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        algorithm, iterations, salt, expected = password_hash.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    try:
        iteration_count = int(iterations)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        iteration_count,
    ).hex()
    return hmac.compare_digest(digest, expected)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class PostgresRepository:
    def __init__(self, config: CoreConfig):
        _require_psycopg()
        self.config = config
        self.schema = validate_schema_name(config.database.schema_name)
        if config.database.pool_min_size < 0:
            raise ValueError("database.pool_min_size must be non-negative.")
        if config.database.pool_max_size < 1:
            raise ValueError("database.pool_max_size must be at least 1.")
        if config.database.pool_min_size > config.database.pool_max_size:
            raise ValueError("database.pool_min_size cannot exceed database.pool_max_size.")
        self._pool = ConnectionPool(
            conninfo=config.database.dsn,
            min_size=config.database.pool_min_size,
            max_size=config.database.pool_max_size,
            timeout=config.database.pool_timeout_s,
            kwargs={
                "connect_timeout": config.database.connect_timeout_s,
                "row_factory": dict_row,
                "autocommit": False,
            },
            open=True,
        )
        # Scoped views are the preferred application-facing dependencies.  Keep
        # this facade intact while the underlying SQL moves out incrementally.
        from .scoped import CatalogRepository, FrameRepository, IdentityRepository, JobRepository, TelemetryRepository

        self.identity = IdentityRepository(self)
        self.catalog = CatalogRepository(self)
        self.frames = FrameRepository(self)
        self.jobs = JobRepository(self)
        self.telemetry = TelemetryRepository(self)
        self.output_store = OutputStore(config.logging)
        # Configured by AppContext.  Keeping this injectable lets repository
        # tests use a small in-memory object-store double.
        self.hot_store: Any | None = create_skerrykv_store(config.hot_storage)
        self._configured_project_stores = {
            project_id: create_skerrykv_store(storage)
            for project_id, storage in config.project_storage.items()
        }
        self._verified_project_store_markers: set[tuple[str, str]] = set()

    def dedicated_store_for_project(self, project_id: str, *, cursor=None):
        """Consult the committed routing record before using any dedicated endpoint."""
        if cursor is None:
            with self.connect() as connection, connection.cursor() as current:
                return self.dedicated_store_for_project(project_id, cursor=current)
        cursor.execute(
            f"""SELECT store.endpoint, store.ready, store.marker_key, migration.singleton AS partitioning
                FROM (VALUES (%s::uuid)) AS target(project_id)
                LEFT JOIN {self.schema}.project_payload_stores store USING (project_id)
                LEFT JOIN {self.schema}.project_payload_migration migration ON migration.singleton""",
            (project_id,),
        )
        binding = cursor.fetchone()
        return self._bound_project_store(project_id, binding)

    def _bound_project_store(self, project_id: str, binding: Mapping[str, Any]):
        if binding["endpoint"] is None:
            if binding["partitioning"]:
                raise ProjectPayloadStoreUnavailable("Provision a dedicated payload store for this project before using its payloads.")
            return None
        store = self._configured_project_stores.get(str(project_id))
        if not binding["ready"]:
            raise ProjectPayloadStoreUnavailable("Project payload migration is incomplete.")
        if store is None or store.endpoint != binding["endpoint"]:
            raise ProjectPayloadStoreUnavailable("Project payload store configuration does not match its committed endpoint.")
        marker = (str(project_id), binding["marker_key"])
        if marker not in self._verified_project_store_markers:
            try:
                present = store.key_exists(marker[1])
            except SkerryKVError as exc:
                raise ProjectPayloadStoreUnavailable("Project payload endpoint could not be reached.") from exc
            if not present:
                raise ProjectPayloadStoreUnavailable("Project payload endpoint does not serve its recorded namespace.")
            self._verified_project_store_markers.add(marker)
        return store

    def hot_store_for_project(self, project_id: str, *, cursor=None):
        return self.dedicated_store_for_project(project_id, cursor=cursor) or self.hot_store

    def _hot_stores_for_frames(self, frame_ids, *, cursor=None):
        if not frame_ids:
            return {}
        if cursor is None:
            with self.connect() as connection, connection.cursor() as current:
                return self._hot_stores_for_frames(frame_ids, cursor=current)
        cursor.execute(
            f"""SELECT frame.id, asset.project_id, store.endpoint, store.ready, store.marker_key,
                       migration.singleton AS partitioning
                FROM {self.schema}.frames frame
                JOIN {self.schema}.raw_assets asset ON asset.id = frame.asset_id
                LEFT JOIN {self.schema}.project_payload_stores store ON store.project_id = asset.project_id
                LEFT JOIN {self.schema}.project_payload_migration migration ON migration.singleton
                WHERE frame.id = ANY(%s::uuid[])""",
            (list(frame_ids),),
        )
        return {
            str(row["id"]): self._bound_project_store(row["project_id"], row) or self.hot_store
            for row in cursor.fetchall()
        }

    @staticmethod
    def _hydrate_detection_row(
        row: dict[str, Any], store, *, include_roi: bool = True,
        payload_cache: dict[str, bytes] | None = None,
    ) -> dict[str, Any]:
        if store is not None:
            for field in ("roi_payload", "mask_payload") if include_roi else ("mask_payload",):
                if row.get(field) is None and row.get(f"{field}_ref"):
                    reference = str(row[f"{field}_ref"])
                    if payload_cache is not None and reference in payload_cache:
                        row[field] = payload_cache[reference]
                    else:
                        payload = store.get_store(reference)
                        row[field] = payload
                        if payload_cache is not None:
                            payload_cache[reference] = payload
        return row

    def _hydrate_detection_rows(self, rows, *, cursor=None, include_roi: bool = True):
        frame_ids = {str(row["frame_id"]) for row in rows if row.get("roi_payload_ref") or row.get("mask_payload_ref")}
        stores = self._hot_stores_for_frames(frame_ids, cursor=cursor)
        payload_caches: dict[int, dict[str, bytes]] = {}
        hydrated = []
        for row in rows:
            store = stores.get(str(row.get("frame_id")))
            if store is None:
                hydrated.append(row)
                continue
            # Stores can share digest keys across project rows while resolving
            # through different endpoints. Scope the cache by store identity.
            scoped_cache = payload_caches.setdefault(id(store), {})
            hydrated.append(self._hydrate_detection_row(
                row, store, include_roi=include_roi, payload_cache=scoped_cache,
            ))
        return hydrated

    @contextmanager
    def connect(self):
        """Borrow a connection and publish queued output only after commit."""

        manager = self._pool.connection()
        raw_connection = manager.__enter__()
        connection = _OutputConnection(raw_connection, self)
        try:
            yield connection
        except BaseException as exc:
            connection.discard_output()
            manager.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            try:
                manager.__exit__(None, None, None)
            except BaseException:
                connection.discard_output()
                raise
            connection.flush_output()

    @contextmanager
    def _operation_connection(self, connection=None):
        """Use a caller transaction or own and commit one repository operation."""

        if connection is not None:
            yield connection
            return
        with self.connect() as managed_connection:
            yield managed_connection
            managed_connection.commit()

    def close(self) -> None:
        """Close this process's connection pool."""

        self._pool.close()

    def _write_output(self, record: dict[str, Any], *, stream: str) -> dict[str, Any]:
        """Best-effort output after a successful database commit."""

        safe_record = {"event_type": record.get("event_type"), "message": "Unable to serialize operational output"}
        try:
            safe_record = json_ready(_redact_output_secrets(record))
            persisted = self.output_store.append(safe_record, stream=stream)
        except Exception as exc:
            # Import lazily to keep the repository's storage dependencies free
            # of observability setup and to avoid recursive handler failures.
            from ..observability import write_output_fallback

            write_output_fallback(safe_record, exc)
            return record
        # Callers of the public append methods historically receive the stored
        # row. Mutating the queued placeholder preserves that contract once the
        # surrounding commit has assigned its file-backed identifier.
        record.clear()
        record.update(persisted)
        return record

    def ensure_database_exists(self) -> None:
        dsn_fields = self._dsn_fields()
        database_name = dsn_fields.get("dbname")
        if not database_name:
            raise RuntimeError("Database DSN must include a database name for initialization.")

        admin_dsn = self._admin_dsn(dsn_fields)
        with psycopg.connect(
            admin_dsn,
            connect_timeout=self.config.database.connect_timeout_s,
            row_factory=dict_row,
            autocommit=True,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database_name,))
                if cursor.fetchone():
                    return
                cursor.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
                )

    def initialize_schema(self, *, statement_timeout_ms: int | None = None) -> None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                timeout_ms = (
                    self.config.database.statement_timeout_ms
                    if statement_timeout_ms is None
                    else max(0, int(statement_timeout_ms))
                )
                cursor.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(timeout_ms),),
                )
                cursor.execute(render_schema(self.schema))
                self._apply_migrations(cursor)
            connection.commit()

    def _apply_migrations(self, cursor) -> list[dict[str, Any]]:
        applied_now = []
        for migration in available_migrations():
            cursor.execute(
                f"""
                SELECT migration_id, checksum
                FROM {self.schema}.schema_migrations
                WHERE migration_id = %s
                """,
                (migration["migration_id"],),
            )
            existing = cursor.fetchone()
            if existing is not None:
                if not _migration_checksum_is_compatible(
                    migration["migration_id"],
                    migration["checksum"],
                    existing["checksum"],
                ):
                    raise RuntimeError(
                        f"Migration {migration['migration_id']} checksum mismatch. "
                        "The database has a different migration body recorded."
                    )
                continue
            cursor.execute(render_migration(migration, self.schema))
            cursor.execute(
                f"""
                INSERT INTO {self.schema}.schema_migrations
                    (migration_id, checksum, description, metadata)
                VALUES (%s, %s, %s, %s::jsonb)
                RETURNING migration_id, checksum, description, applied_at
                """,
                (
                    migration["migration_id"],
                    migration["checksum"],
                    migration["description"],
                    json.dumps({"filename": migration["filename"]}),
                ),
            )
            applied_now.append(cursor.fetchone())
        return applied_now

    def list_schema_migrations(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT 1
                    FROM information_schema.tables
                    WHERE table_schema = %s
                      AND table_name = 'schema_migrations'
                    """,
                    (self.schema,),
                )
                if cursor.fetchone() is None:
                    return []
                cursor.execute(
                    f"""
                    SELECT migration_id, checksum, description, metadata, applied_at
                    FROM {self.schema}.schema_migrations
                    ORDER BY migration_id
                    """
                )
                return cursor.fetchall()

    def migration_status(self) -> dict[str, Any]:
        available = available_migrations()
        applied = self.list_schema_migrations()
        applied_by_id = {row["migration_id"]: row for row in applied}
        pending = [
            {
                "migration_id": migration["migration_id"],
                "checksum": migration["checksum"],
                "description": migration["description"],
            }
            for migration in available
            if migration["migration_id"] not in applied_by_id
        ]
        compatible_legacy_checksums = [
            {
                "migration_id": migration["migration_id"],
                "expected_checksum": migration["checksum"],
                "applied_checksum": applied_by_id[migration["migration_id"]]["checksum"],
            }
            for migration in available
            if migration["migration_id"] in applied_by_id
            and applied_by_id[migration["migration_id"]]["checksum"] != migration["checksum"]
            and _migration_checksum_is_compatible(
                migration["migration_id"],
                migration["checksum"],
                applied_by_id[migration["migration_id"]]["checksum"],
            )
        ]
        checksum_mismatches = [
            {
                "migration_id": migration["migration_id"],
                "expected_checksum": migration["checksum"],
                "applied_checksum": applied_by_id[migration["migration_id"]]["checksum"],
            }
            for migration in available
            if migration["migration_id"] in applied_by_id
            and not _migration_checksum_is_compatible(
                migration["migration_id"],
                migration["checksum"],
                applied_by_id[migration["migration_id"]]["checksum"],
            )
        ]
        return {
            "available_count": len(available),
            "applied_count": len(applied),
            "pending_count": len(pending),
            "applied": applied,
            "pending": pending,
            "compatible_legacy_checksums": compatible_legacy_checksums,
            "checksum_mismatches": checksum_mismatches,
            "ready": not pending and not checksum_mismatches,
        }

    def ensure_default_project(self) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                row = self._ensure_default_project(cursor)
            connection.commit()
        return row

    def _ensure_default_project(self, cursor) -> dict[str, Any]:
        cursor.execute(
            f"""
            INSERT INTO {self.schema}.projects (id, project_key, project_name, description, metadata)
            VALUES (
                %s,
                %s,
                'Default',
                'Default project for existing Pelagia data.',
                %s::jsonb
            )
            ON CONFLICT (project_key) DO UPDATE SET
                project_name = COALESCE({self.schema}.projects.project_name, EXCLUDED.project_name),
                description = COALESCE({self.schema}.projects.description, EXCLUDED.description),
                metadata = {self.schema}.projects.metadata || EXCLUDED.metadata
            RETURNING *;
            """,
            (
                DEFAULT_PROJECT_ID,
                DEFAULT_PROJECT_KEY,
                json.dumps({"system_default": True}),
            ),
        )
        return cursor.fetchone()

    def schema_status(self) -> dict[str, Any]:
        required = list(REQUIRED_SCHEMA_TABLES)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = %s AND table_name = ANY(%s)
                    """,
                    (self.schema, required),
                )
                existing = sorted(row["table_name"] for row in cursor.fetchall())
        missing = sorted(set(required) - set(existing))
        migrations = self.migration_status() if "schema_migrations" in existing else {
            "available_count": len(available_migrations()),
            "applied_count": 0,
            "pending_count": len(available_migrations()),
            "applied": [],
            "pending": [
                {
                    "migration_id": migration["migration_id"],
                    "checksum": migration["checksum"],
                    "description": migration["description"],
                }
                for migration in available_migrations()
            ],
            "compatible_legacy_checksums": [],
            "checksum_mismatches": [],
            "ready": False,
        }
        return {
            "schema": self.schema,
            "ready": not missing and bool(migrations.get("ready")),
            "required_tables": required,
            "existing_tables": existing,
            "missing_tables": missing,
            "migrations": migrations,
        }

    def purge_all(
        self,
        *,
        exact_counts: bool = True,
        preserve_migrations: bool = True,
    ) -> dict[str, Any]:
        """Delete all Pelagia rows while preserving the schema, indexes, and functions.

        Destructive maintenance must not inherit the statement timeout used to
        protect interactive queries. Callers resetting a large installation can
        also omit the pre-reset ``COUNT(*)`` scans, which are informational and
        can be substantially slower than the ``TRUNCATE`` itself.
        """
        requested_tables = [
            table
            for table in REQUIRED_SCHEMA_TABLES
            if not preserve_migrations or table != "schema_migrations"
        ]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = 0")
                cursor.execute(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = %s AND table_name = ANY(%s)
                    """,
                    (self.schema, requested_tables),
                )
                existing = {row["table_name"] for row in cursor.fetchall()}
                tables = [table for table in requested_tables if table in existing]
                before: dict[str, int] | None = None
                if exact_counts:
                    before = {}
                    for table in tables:
                        cursor.execute(f"SELECT COUNT(*) AS count FROM {self.schema}.{table}")
                        before[table] = cursor.fetchone()["count"]
                if tables:
                    table_list = ", ".join(f"{self.schema}.{table}" for table in tables)
                    cursor.execute(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE")
            connection.commit()
        return {
            "schema": self.schema,
            "tables": before,
            "total_rows_deleted": None if before is None else sum(before.values()),
            "exact_counts_collected": exact_counts,
            "purged_tables": tables,
            "missing_tables": [table for table in requested_tables if table not in existing],
            "preserved_tables": ["schema_migrations"] if preserve_migrations else [],
        }

    def create_user(
        self,
        username: str,
        *,
        password: str | None = None,
        display_name: str | None = None,
        is_admin: bool = False,
        is_active: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized_username = self._normalize_username(username)
        password_hash = hash_password(password) if password is not None else None
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.users
                    (username, display_name, password_hash, is_active, is_admin, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    RETURNING *;
                    """,
                    (
                        normalized_username,
                        display_name,
                        password_hash,
                        is_active,
                        is_admin,
                        json.dumps(json_ready(metadata or {})),
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT * FROM {self.schema}.users WHERE id = %s", (user_id,))
                return cursor.fetchone()

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.users WHERE username = %s",
                    (self._normalize_username(username),),
                )
                return cursor.fetchone()

    def list_users(
        self,
        *,
        project_id: str | None = None,
        active_only: bool = True,
        limit: int = 100,
        offset: int = 0,
        sort: str = "username",
        direction: str = "asc",
    ) -> list[dict[str, Any]]:
        if sort not in {"username", "display_name", "is_active", "is_admin", "role"} or direction not in {"asc", "desc"}:
            raise ValueError("Unsupported user sort or direction")
        clauses: list[str] = []
        params: list[Any] = []
        join = ""
        select_membership = ""
        if project_id:
            join = f"JOIN {self.schema}.project_memberships memberships ON memberships.user_id = users.id"
            clauses.append("memberships.project_id = %s")
            params.append(project_id)
            select_membership = ", memberships.project_id, memberships.role AS project_role"
        if active_only:
            clauses.append("users.is_active")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_columns = {"username": "users.username", "display_name": "lower(coalesce(nullif(users.display_name, ''), users.username))", "is_active": "users.is_active", "is_admin": "users.is_admin", "role": "memberships.role" if project_id else "users.is_admin"}
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        users.id,
                        users.username,
                        users.display_name,
                        users.is_active,
                        users.is_admin,
                        users.metadata,
                        users.created_at,
                        users.updated_at
                        {select_membership}
                    FROM {self.schema}.users users
                    {join}
                    {where}
                    ORDER BY {order_columns[sort]} {direction.upper()}, users.id {direction.upper()}
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def deactivate_user(
        self,
        user_id: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.users
                    SET
                        is_active = false,
                        metadata = metadata || %s::jsonb
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (json.dumps(json_ready(metadata or {})), user_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.user_sessions
                        SET revoked_at = COALESCE(revoked_at, NOW())
                        WHERE user_id = %s;
                        """,
                        (user_id,),
                    )
            connection.commit()
        return row

    def reset_user_password(
        self,
        user_id: str,
        password: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        password_hash = hash_password(password)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.users
                    SET
                        password_hash = %s,
                        metadata = metadata || %s::jsonb
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (password_hash, json.dumps(json_ready(metadata or {})), user_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.user_sessions
                        SET revoked_at = COALESCE(revoked_at, NOW())
                        WHERE user_id = %s;
                        """,
                        (user_id,),
                    )
            connection.commit()
        return row

    def delete_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DELETE FROM {self.schema}.users WHERE id = %s RETURNING *;",
                    (user_id,),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def verify_user_password(self, username: str, password: str) -> dict[str, Any] | None:
        user = self.get_user_by_username(username)
        if user is None or not user.get("is_active"):
            return None
        return user if verify_password(password, user.get("password_hash")) else None

    def create_project(
        self,
        project_key: str,
        *,
        project_name: str | None = None,
        description: str | None = None,
        kvstore_root_path: str | None = None,
        is_active: bool = True,
        settings: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized_key = self._normalize_project_key(project_key)
        resolved_name = project_name or normalized_key
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.projects
                    (project_key, project_name, description, kvstore_root_path, is_active, settings, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                    RETURNING *;
                    """,
                    (
                        normalized_key,
                        resolved_name,
                        description,
                        kvstore_root_path,
                        is_active,
                        json.dumps(json_ready(settings or {})),
                        json.dumps(json_ready(metadata or {})),
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def list_projects(
        self,
        *,
        user_id: str | None = None,
        active_only: bool = True,
        limit: int | None = 100,
        offset: int = 0,
        sort: str = "project_key",
        direction: str = "asc",
    ) -> list[dict[str, Any]]:
        sort_columns = {"project_key": "projects.project_key", "project_name": "projects.project_name", "is_active": "projects.is_active"}
        if sort not in sort_columns or direction not in {"asc", "desc"}:
            raise ValueError("Unsupported project sort or direction")
        order_column = sort_columns[sort]
        clauses: list[str] = []
        params: list[Any] = []
        join = ""
        if user_id:
            join = f"JOIN {self.schema}.project_memberships memberships ON memberships.project_id = projects.id"
            clauses.append("memberships.user_id = %s")
            params.append(user_id)
        if active_only:
            clauses.append("projects.is_active")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT projects.*
                           {', memberships.role AS membership_role' if user_id else ''}
                    FROM {self.schema}.projects projects
                    {join}
                    {where}
                    ORDER BY {order_column} {direction.upper()}, projects.id {direction.upper()}
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def list_user_projects(self, user_id: str, *, active_only: bool = True) -> list[dict[str, Any]]:
        return self.list_projects(user_id=user_id, active_only=active_only)

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT * FROM {self.schema}.projects WHERE id = %s", (project_id,))
                return cursor.fetchone()

    def get_project_by_key(self, project_key: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.projects WHERE project_key = %s",
                    (self._normalize_project_key(project_key),),
                )
                return cursor.fetchone()

    def estimate_project_storage(self, project_id: str) -> dict[str, Any]:
        """Report recorded logical bytes. Shared objects can appear in multiple rows."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute(
                    f"""
                    WITH project_assets AS (
                        SELECT id, size_bytes FROM {self.schema}.raw_assets WHERE project_id = %s
                    ), source AS (
                        SELECT count(*) AS source_count,
                               coalesce(sum(size_bytes), 0)::bigint AS source_bytes
                        FROM project_assets
                    ), roi AS (
                        SELECT coalesce(sum(roi_bytes), 0)::bigint AS roi_bytes,
                               coalesce(sum(mask_bytes), 0)::bigint AS mask_bytes
                        FROM (
                            SELECT roi_payload_bytes AS roi_bytes,
                                   CASE WHEN roi_payload_ref IS NOT NULL
                                          AND roi_payload_ref = mask_payload_ref
                                        THEN 0 ELSE mask_payload_bytes END AS mask_bytes
                            FROM {self.schema}.detection_candidate roi
                            JOIN {self.schema}.frames frame ON frame.id = roi.frame_id
                            JOIN project_assets asset ON asset.id = frame.asset_id
                            UNION ALL
                            SELECT roi_payload_bytes,
                                   CASE WHEN roi_payload_ref IS NOT NULL
                                          AND roi_payload_ref = mask_payload_ref
                                        THEN 0 ELSE mask_payload_bytes END
                            FROM {self.schema}.detections_refined roi
                            JOIN {self.schema}.frames frame ON frame.id = roi.frame_id
                            JOIN project_assets asset ON asset.id = frame.asset_id
                            UNION ALL
                            SELECT roi_payload_bytes,
                                   CASE WHEN roi_payload_ref IS NOT NULL
                                          AND roi_payload_ref = mask_payload_ref
                                        THEN 0 ELSE mask_payload_bytes END
                            FROM {self.schema}.versioned_refined_rois WHERE project_id = %s
                        ) payloads
                    ), queue AS (
                        SELECT count(*) FILTER (WHERE status = 'queued') AS queued_jobs,
                               count(*) FILTER (WHERE status IN ('leased', 'working')) AS in_flight_jobs
                        FROM {self.schema}.processing_jobs
                        WHERE project_id = %s AND status IN ('queued', 'leased', 'working')
                    )
                    SELECT * FROM source CROSS JOIN roi CROSS JOIN queue
                    """,
                    (project_id, project_id, project_id),
                )
                return cursor.fetchone()

    def update_project(
        self,
        project_id: str,
        *,
        project_name: str | None = None,
        description: str | None = None,
        kvstore_root_path: str | None = None,
        is_active: bool | None = None,
        settings: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        updates: list[str] = []
        params: list[Any] = []
        if project_name is not None:
            updates.append("project_name = %s")
            params.append(project_name)
        if description is not None:
            updates.append("description = %s")
            params.append(description)
        if kvstore_root_path is not None:
            updates.append("kvstore_root_path = %s")
            params.append(kvstore_root_path)
        if is_active is not None:
            updates.append("is_active = %s")
            params.append(is_active)
        if settings is not None:
            updates.append("settings = %s::jsonb")
            params.append(json.dumps(json_ready(settings)))
        if metadata is not None:
            updates.append("metadata = metadata || %s::jsonb")
            params.append(json.dumps(json_ready(metadata)))
        if not updates:
            return self.get_project(project_id)
        params.append(project_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.projects
                    SET {', '.join(updates)}
                    WHERE id = %s
                    RETURNING *;
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def deactivate_project(
        self,
        project_id: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.projects
                    SET
                        is_active = false,
                        metadata = metadata || %s::jsonb
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (json.dumps(json_ready(metadata or {})), project_id),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def add_project_member(
        self,
        user_id: str,
        project_id: str,
        *,
        role: str = "viewer",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_role = self._normalize_project_role(role)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.project_memberships
                    (user_id, project_id, role, metadata)
                    VALUES (%s, %s, %s, %s::jsonb)
                    ON CONFLICT (user_id, project_id) DO UPDATE SET
                        role = EXCLUDED.role,
                        metadata = EXCLUDED.metadata,
                        updated_at = NOW()
                    RETURNING *;
                    """,
                    (
                        user_id,
                        project_id,
                        resolved_role,
                        json.dumps(json_ready(metadata or {})),
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def get_project_membership(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT memberships.*, users.username, projects.project_key, projects.project_name
                    FROM {self.schema}.project_memberships memberships
                    JOIN {self.schema}.users users ON users.id = memberships.user_id
                    JOIN {self.schema}.projects projects ON projects.id = memberships.project_id
                    WHERE memberships.user_id = %s AND memberships.project_id = %s
                    """,
                    (user_id, project_id),
                )
                return cursor.fetchone()

    def list_user_project_memberships(self, user_id: str) -> list[dict[str, Any]]:
        """Return every project role held by a user, including inactive projects."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        memberships.*,
                        projects.project_key,
                        projects.project_name,
                        projects.is_active AS project_is_active
                    FROM {self.schema}.project_memberships memberships
                    JOIN {self.schema}.projects projects ON projects.id = memberships.project_id
                    WHERE memberships.user_id = %s
                    ORDER BY projects.project_key ASC
                    """,
                    (user_id,),
                )
                return cursor.fetchall()

    def remove_project_member(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        """Remove a project membership and invalidate sessions scoped to that project."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.project_memberships
                    WHERE user_id = %s AND project_id = %s
                    RETURNING *;
                    """,
                    (user_id, project_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.user_sessions
                        SET revoked_at = COALESCE(revoked_at, NOW())
                        WHERE user_id = %s AND project_id = %s;
                        """,
                        (user_id, project_id),
                    )
            connection.commit()
        return row

    def create_session(
        self,
        user_id: str,
        project_id: str | None,
        *,
        allow_projectless: bool = False,
        ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
        user_agent: str | None = None,
        remote_addr: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        user = self.get_user(user_id)
        if user is None or not user.get("is_active"):
            raise ValueError("Cannot create a session for an inactive or missing user.")
        if project_id is None:
            if not allow_projectless and not user.get("is_admin"):
                raise PermissionError("Only user admins may create a session without a project.")
        else:
            project = self.get_project(project_id)
            if project is None or not project.get("is_active"):
                raise ValueError("Cannot create a session for an inactive or missing project.")
            if not user.get("is_admin") and self.get_project_membership(user_id, project_id) is None:
                raise PermissionError("User is not a member of the requested project.")

        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(1, int(ttl_seconds)))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.user_sessions
                    (user_id, project_id, token_hash, user_agent, remote_addr, metadata, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
                    RETURNING *;
                    """,
                    (
                        user_id,
                        project_id,
                        hash_session_token(token),
                        user_agent,
                        remote_addr,
                        json.dumps(json_ready(metadata or {})),
                        expires_at,
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return {"token": token, "session": row}

    def get_session(self, session_token: str, *, touch: bool = True) -> dict[str, Any] | None:
        token_hash = hash_session_token(session_token)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if touch:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.user_sessions
                        SET last_seen_at = NOW()
                        WHERE token_hash = %s
                          AND revoked_at IS NULL
                          AND expires_at > NOW()
                        RETURNING *;
                        """,
                        (token_hash,),
                    )
                    session = cursor.fetchone()
                else:
                    cursor.execute(
                        f"""
                        SELECT *
                        FROM {self.schema}.user_sessions
                        WHERE token_hash = %s
                          AND revoked_at IS NULL
                          AND expires_at > NOW()
                        """,
                        (token_hash,),
                    )
                    session = cursor.fetchone()
                if session is None:
                    connection.commit()
                    return None
                cursor.execute(
                    f"""
                    SELECT
                        sessions.*,
                        users.username,
                        users.display_name,
                        users.is_admin,
                        projects.project_key,
                        projects.project_name,
                        COALESCE(
                            memberships.role,
                            CASE WHEN sessions.project_id IS NOT NULL AND users.is_admin THEN 'admin' END
                        ) AS project_role
                    FROM {self.schema}.user_sessions sessions
                    JOIN {self.schema}.users users ON users.id = sessions.user_id
                    LEFT JOIN {self.schema}.projects projects ON projects.id = sessions.project_id
                    LEFT JOIN {self.schema}.project_memberships memberships
                      ON memberships.user_id = sessions.user_id
                     AND memberships.project_id = sessions.project_id
                    WHERE sessions.id = %s
                      AND users.is_active
                      AND (sessions.project_id IS NULL OR projects.is_active)
                    """,
                    (session["id"],),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def revoke_session(self, session_token: str) -> dict[str, Any] | None:
        token_hash = hash_session_token(session_token)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.user_sessions
                    SET revoked_at = COALESCE(revoked_at, NOW())
                    WHERE token_hash = %s
                    RETURNING *;
                    """,
                    (token_hash,),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def revoke_user_sessions(self, user_id: str) -> int:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.user_sessions
                    SET revoked_at = COALESCE(revoked_at, NOW())
                    WHERE user_id = %s AND revoked_at IS NULL
                    """,
                    (user_id,),
                )
                count = cursor.rowcount
            connection.commit()
        return int(count)

    @staticmethod
    def _normalize_username(username: str) -> str:
        normalized = str(username).strip().lower()
        if not normalized:
            raise ValueError("username must be non-empty.")
        return normalized

    @staticmethod
    def _normalize_project_key(project_key: str) -> str:
        normalized = str(project_key).strip().lower()
        if not normalized:
            raise ValueError("project_key must be non-empty.")
        return normalized

    @staticmethod
    def _normalize_project_role(role: str) -> str:
        normalized = str(role).strip().lower()
        if normalized not in PROJECT_ROLES:
            raise ValueError(
                f"project role must be one of: {', '.join(sorted(PROJECT_ROLES))}."
            )
        return normalized

    @staticmethod
    def _required_project_id(project_id: str | None, context: str) -> str:
        if project_id:
            return str(project_id)
        raise ValueError(f"project_id is required for {context}.")

    def _resolve_project_id(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_id: str | None = None,
    ) -> str:
        if project_id:
            return str(project_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if run_id:
                    cursor.execute(
                        f"SELECT project_id FROM {self.schema}.runs WHERE id = %s",
                        (run_id,),
                    )
                    row = cursor.fetchone()
                    if row is not None and row.get("project_id"):
                        return str(row["project_id"])
                if asset_id:
                    cursor.execute(
                        f"SELECT project_id FROM {self.schema}.raw_assets WHERE id = %s",
                        (asset_id,),
                    )
                    row = cursor.fetchone()
                    if row is not None and row.get("project_id"):
                        return str(row["project_id"])
                if job_id:
                    cursor.execute(
                        f"SELECT project_id FROM {self.schema}.processing_jobs WHERE id = %s",
                        (job_id,),
                    )
                    row = cursor.fetchone()
                    if row is not None and row.get("project_id"):
                        return str(row["project_id"])
        raise ValueError("project_id is required when it cannot be derived from an existing resource.")

    def _ensure_project_scope(
        self,
        cursor,
        project_id: str | None,
        *,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_ids: Sequence[str] | None = None,
        frame_ids: Sequence[str] | None = None,
        detection_ids: Sequence[str] | None = None,
    ) -> None:
        if not project_id:
            return
        resolved_project_id = str(project_id)
        if run_id:
            cursor.execute(
                f"SELECT 1 FROM {self.schema}.runs WHERE id = %s AND project_id = %s",
                (run_id, resolved_project_id),
            )
            if cursor.fetchone() is None:
                raise KeyError(f"Run {run_id!r} was not found in project {resolved_project_id!r}.")
        if asset_id:
            cursor.execute(
                f"SELECT 1 FROM {self.schema}.raw_assets WHERE id = %s AND project_id = %s",
                (asset_id, resolved_project_id),
            )
            if cursor.fetchone() is None:
                raise KeyError(f"Asset {asset_id!r} was not found in project {resolved_project_id!r}.")

        def _missing_ids(values: Sequence[str] | None, query: str) -> list[str]:
            resolved = [str(value) for value in values or [] if value]
            if not resolved:
                return []
            cursor.execute(query, (resolved, resolved_project_id))
            found = {str(row["id"]) for row in cursor.fetchall()}
            return [value for value in resolved if value not in found]

        missing_jobs = _missing_ids(
            job_ids,
            f"""
            SELECT id
            FROM {self.schema}.processing_jobs
            WHERE id = ANY(%s::uuid[]) AND project_id = %s
            """,
        )
        if missing_jobs:
            raise KeyError(f"Job(s) not found in project {resolved_project_id!r}: {', '.join(missing_jobs)}")

        missing_frames = _missing_ids(
            frame_ids,
            f"""
            SELECT frames.id
            FROM {self.schema}.frames frames
            JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
            WHERE frames.id = ANY(%s::uuid[]) AND assets.project_id = %s
            """,
        )
        if missing_frames:
            raise KeyError(f"Frame(s) not found in project {resolved_project_id!r}: {', '.join(missing_frames)}")

        missing_detections = _missing_ids(
            detection_ids,
            f"""
            SELECT detections.id
            FROM {self.schema}.detection_candidate detections
            JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
            JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
            WHERE detections.id = ANY(%s::uuid[]) AND assets.project_id = %s
            """,
        )
        if missing_detections:
            raise KeyError(
                f"Detection(s) not found in project {resolved_project_id!r}: {', '.join(missing_detections)}"
            )

    def _dsn_fields(self) -> dict[str, Any]:
        fields = conninfo.conninfo_to_dict(self.config.database.dsn)
        dbname = fields.get("dbname")
        if not dbname:
            parsed = urlparse(self.config.database.dsn)
            if parsed.path and parsed.path != "/":
                fields["dbname"] = parsed.path.lstrip("/")
        return fields

    @staticmethod
    def _admin_dsn(fields: dict[str, Any]) -> str:
        admin_fields = dict(fields)
        admin_fields["dbname"] = admin_fields.get("maintenance_db") or "postgres"
        return conninfo.make_conninfo(**admin_fields)

    def list_runs(
        self,
        limit: int = 100,
        offset: int = 0,
        project_id: str | None = None,
        collection: str | None = None,
        run_key: str | None = None,
        instrument: str | None = None,
        source_type: str | None = None,
        status: str | None = None,
        source_path: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("runs.project_id = %s")
            params.append(project_id)
        if collection:
            clauses.append(
                f"""
                EXISTS (
                    SELECT 1
                    FROM {self.schema}.raw_assets assets
                    WHERE assets.run_id = runs.id AND %s = ANY(assets.collections)
                )
                """
            )
            params.append(collection)
        if run_key:
            clauses.append("run_key ILIKE %s")
            params.append(f"%{run_key}%")
        if instrument:
            clauses.append("instrument = %s")
            params.append(instrument)
        if source_type:
            clauses.append("source_type = %s")
            params.append(source_type)
        if status:
            clauses.append("status = %s")
            params.append(status)
        if source_path:
            clauses.append("source_path ILIKE %s")
            params.append(f"%{source_path}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.runs {where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    tuple(params),
                )
                return cursor.fetchall()

    def get_run(self, run_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["id = %s"]
                params: list[Any] = [run_id]
                if project_id:
                    clauses.append("project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.runs WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                run_row = cursor.fetchone()
                if run_row is None:
                    return None
                cursor.execute(
                    f"SELECT status, COUNT(*) AS count FROM {self.schema}.processing_jobs WHERE run_id = %s GROUP BY status ORDER BY status",
                    (run_id,),
                )
                run_row["job_summary"] = cursor.fetchall()
                return run_row

    def list_jobs(
        self,
        run_id: str | None = None,
        asset_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        stage: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        include_details: bool = True,
        include_progress: bool = True,
        include_payload: bool = False,
        include_result: bool = False,
        sort: str = "created_at",
        direction: str = "desc",
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        resolved_statuses = list(statuses or ([] if status is None else [status]))
        resolved_stages = list(stages or ([] if stage is None else [stage]))
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            statuses=resolved_statuses,
            stages=resolved_stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        if cursor:
            try:
                cursor_created_at, cursor_id = cursor.split("|", 1)
            except ValueError:
                cursor_created_at = ""
                cursor_id = ""
            if cursor_created_at and cursor_id:
                clauses.append("(created_at, id) < (%s::timestamptz, %s::uuid)")
                params.extend([cursor_created_at, cursor_id])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = "LIMIT %s" if limit else ""
        offset_sql = "OFFSET %s" if offset else ""
        if limit:
            params.append(limit)
        if offset:
            params.append(max(0, int(offset)))
        select_sql = "*"
        if not include_details:
            selected_columns = [
                "id",
                "run_id",
                "asset_id",
                "stage",
                "status",
                "priority",
                "attempt_count",
                "max_attempts",
                "available_at",
                "failure_category",
                "idempotency_key",
                "lease_expires_at",
                "worker_id",
                "summary",
                "control_reason",
                "error_message",
                "created_at",
                "updated_at",
                "started_at",
                "finished_at",
            ]
            if include_progress:
                selected_columns.append("progress")
            if include_payload:
                selected_columns.append("payload")
            if include_result:
                selected_columns.append("result")
            selected_columns.extend(
                [
                    "jsonb_typeof(payload) AS payload_type",
                    "pg_column_size(payload) AS payload_bytes",
                    "jsonb_typeof(result) AS result_type",
                    "pg_column_size(result) AS result_bytes",
                    "jsonb_typeof(progress) AS progress_type",
                    "pg_column_size(progress) AS progress_bytes",
                    "jsonb_array_length(logs_tail) AS logs_tail_count",
                ]
            )
            select_sql = ",\n                ".join(selected_columns)
        order_column = self._job_sort_column(sort)
        order_direction = "ASC" if str(direction).lower() == "asc" else "DESC"
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT {select_sql} FROM {self.schema}.processing_jobs {where} ORDER BY {order_column} {order_direction}, id {order_direction} {limit_sql} {offset_sql}",
                    tuple(params),
                )
                return cursor.fetchall()

    def _job_filter_clauses(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        def enum_in_clause(column: str, values: Sequence[str], enum_name: str) -> str:
            placeholders = ", ".join([f"%s::{self.schema}.{enum_name}" for _ in values])
            return f"{column} IN ({placeholders})"

        if project_id:
            clauses.append("project_id = %s")
            params.append(project_id)
        if run_id:
            clauses.append("run_id = %s")
            params.append(run_id)
        if asset_id:
            clauses.append("asset_id = %s")
            params.append(asset_id)
        resolved_statuses = [str(value) for value in statuses or [] if value]
        if resolved_statuses:
            clauses.append(enum_in_clause("status", resolved_statuses, "job_status"))
            params.extend(resolved_statuses)
        resolved_stages = [str(value) for value in stages or [] if value]
        if resolved_stages:
            clauses.append(enum_in_clause("stage", resolved_stages, "stage_name"))
            params.extend(resolved_stages)
        resolved_job_ids = [str(value) for value in job_ids or [] if value]
        if resolved_job_ids:
            placeholders = ", ".join(["%s::uuid" for _ in resolved_job_ids])
            clauses.append(f"id IN ({placeholders})")
            params.extend(resolved_job_ids)
        if worker_id:
            clauses.append("worker_id = %s")
            params.append(worker_id)
        return clauses, params

    def _job_sort_column(self, sort: str | None) -> str:
        allowed = {
            "created_at": "created_at",
            "updated_at": "updated_at",
            "priority": "priority",
            "stage": "stage",
            "status": "status",
        }
        return allowed.get(str(sort or "").lower(), "created_at")

    def summarize_jobs(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        include_recent: bool = False,
        recent_limit: int = 5,
    ) -> dict[str, Any]:
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            statuses=statuses,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        progress_select = self._progress_aggregate_sql()
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        COUNT(*)::bigint AS job_count,
                        COUNT(*) FILTER (WHERE status = 'queued')::bigint AS queued,
                        COUNT(*) FILTER (WHERE status = 'leased')::bigint AS leased,
                        COUNT(*) FILTER (WHERE status = 'working')::bigint AS working,
                        COUNT(*) FILTER (WHERE status = 'paused')::bigint AS paused,
                        COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS succeeded,
                        COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failed,
                        COUNT(*) FILTER (WHERE status = 'cancelled')::bigint AS cancelled,
                        COUNT(*) FILTER (WHERE status = 'dead_lettered')::bigint AS dead_lettered,
                        {progress_select}
                    FROM {self.schema}.processing_jobs
                    {where}
                    """,
                    tuple(params),
                )
                total = cursor.fetchone() or {}
                cursor.execute(
                    f"""
                    SELECT
                        stage,
                        COUNT(*)::bigint AS job_count,
                        COUNT(*) FILTER (WHERE status = 'queued')::bigint AS queued,
                        COUNT(*) FILTER (WHERE status = 'leased')::bigint AS leased,
                        COUNT(*) FILTER (WHERE status = 'working')::bigint AS working,
                        COUNT(*) FILTER (WHERE status = 'paused')::bigint AS paused,
                        COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS succeeded,
                        COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failed,
                        COUNT(*) FILTER (WHERE status = 'cancelled')::bigint AS cancelled,
                        COUNT(*) FILTER (WHERE status = 'dead_lettered')::bigint AS dead_lettered,
                        {progress_select}
                    FROM {self.schema}.processing_jobs
                    {where}
                    GROUP BY stage
                    ORDER BY stage
                    """,
                    tuple(params),
                )
                by_stage = cursor.fetchall()
                cursor.execute(
                    f"""
                    SELECT status, COUNT(*)::bigint AS job_count
                    FROM {self.schema}.processing_jobs
                    {where}
                    GROUP BY status
                    ORDER BY status
                    """,
                    tuple(params),
                )
                by_status = cursor.fetchall()
                recent_jobs: list[dict[str, Any]] = []
                if include_recent:
                    recent_jobs = self.list_jobs(
                        project_id=project_id,
                        run_id=run_id,
                        asset_id=asset_id,
                        statuses=statuses,
                        stages=stages,
                        job_ids=job_ids,
                        worker_id=worker_id,
                        limit=recent_limit,
                        include_details=False,
                        include_progress=True,
                        sort="updated_at",
                        direction="desc",
                    )
        return {
            "filters": {
                "run_id": run_id,
                "project_id": project_id,
                "asset_id": asset_id,
                "status": list(statuses or []),
                "stage": list(stages or []),
                "ids": list(job_ids or []),
                "worker_id": worker_id,
            },
            "total": self._job_summary_row(total),
            "by_stage": [self._job_summary_row(row) for row in by_stage],
            "by_status": by_status,
            "recent_jobs": recent_jobs,
        }

    def get_queue_status_snapshot(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_id: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        job_limit: int = 50,
        recent_failure_limit: int = 10,
    ) -> dict[str, Any]:
        """Read a complete queue status model from one repeatable-read snapshot."""
        if not project_id:
            raise ValueError("project_id is required for queue status snapshots.")
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            statuses=statuses,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        where = f"WHERE {' AND '.join(clauses)}"
        job_limit = min(max(1, int(job_limit)), 250)
        recent_failure_limit = min(max(0, int(recent_failure_limit)), 100)
        # Progress freshness measures observations, independently of the lease
        # heartbeat. A healthy long-running step can have an unavailable ETA.
        stale_seconds = 120

        def numeric_jsonb(key: str, *, fallback: str = "0") -> str:
            return f"""CASE WHEN progress ? '{key}' AND progress->>'{key}' ~ '^-?[0-9]+(\\.[0-9]+)?$'
                THEN (progress->>'{key}')::numeric ELSE {fallback} END"""

        current_attempt = """(
            NOT (progress ? 'attempt_count')
            OR (progress->>'attempt_count' ~ '^[0-9]+$' AND (progress->>'attempt_count')::integer = attempt_count)
        )"""
        known_total = f"""(
            {current_attempt}
            AND progress ? 'total'
            AND progress->>'total' ~ '^-?[0-9]+(\\.[0-9]+)?$'
            AND {numeric_jsonb('total')} >= 0
            AND COALESCE(progress->>'total_known', CASE WHEN {numeric_jsonb('total')} > 0 THEN 'true' ELSE 'false' END) = 'true'
        )"""
        active_status = "status IN ('queued', 'leased', 'working', 'paused')"
        terminal_status = "status IN ('succeeded', 'failed', 'cancelled', 'dead_lettered')"
        finalizing = f"""status IN ('leased', 'working') AND (
            progress->>'phase' = 'finalizing'
            OR ({known_total} AND {numeric_jsonb('completed')} >= {numeric_jsonb('total')})
        )"""
        progress_observed_at = """CASE
            WHEN progress->>'recorded_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]'
                THEN (progress->>'recorded_at')::timestamptz
            WHEN progress->>'observed_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]'
                THEN (progress->>'observed_at')::timestamptz
            ELSE updated_at
        END"""
        blocked = f"""status = 'queued' AND EXISTS (
            SELECT 1 FROM {self.schema}.processing_job_dependencies status_deps
            JOIN {self.schema}.processing_jobs status_upstream ON status_upstream.id = status_deps.depends_on_job_id
            WHERE status_deps.job_id = {self.schema}.processing_jobs.id
              AND status_upstream.status <> 'succeeded'
        )"""
        recent_rate = """CASE
            WHEN progress->'rate_sample'->>'completed_delta' ~ '^[0-9]+(\\.[0-9]+)?$'
              AND progress->'rate_sample'->>'elapsed_seconds' ~ '^[0-9]+(\\.[0-9]+)?$'
              AND (progress->'rate_sample'->>'elapsed_seconds')::numeric > 0
            THEN (progress->'rate_sample'->>'completed_delta')::numeric
                / (progress->'rate_sample'->>'elapsed_seconds')::numeric
            WHEN progress->'rates'->>'units_per_second' ~ '^[0-9]+(\\.[0-9]+)?$'
            THEN (progress->'rates'->>'units_per_second')::numeric
            ELSE 0
        END"""
        count_select = f"""
            COUNT(*)::bigint AS job_count,
            COUNT(*) FILTER (WHERE status IN ('queued', 'leased', 'working', 'paused'))::bigint AS active,
            COUNT(*) FILTER (WHERE status IN ('succeeded', 'failed', 'cancelled', 'dead_lettered'))::bigint AS historical,
            COUNT(*) FILTER (WHERE status = 'queued')::bigint AS queued,
            COUNT(*) FILTER (WHERE status = 'leased')::bigint AS leased,
            COUNT(*) FILTER (WHERE status = 'working')::bigint AS working,
            COUNT(*) FILTER (WHERE status = 'paused')::bigint AS paused,
            COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS succeeded,
            COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failed,
            COUNT(*) FILTER (WHERE status = 'cancelled')::bigint AS cancelled,
            COUNT(*) FILTER (WHERE status = 'dead_lettered')::bigint AS dead_lettered,
            COUNT(*) FILTER (WHERE status IN ('failed', 'dead_lettered'))::bigint AS recorded_failures,
            COUNT(*) FILTER (WHERE status = 'queued' AND attempt_count > 0
                AND (NULLIF(error_message, '') IS NOT NULL OR NULLIF(failure_category, '') IS NOT NULL)
                AND control_reason IS DISTINCT FROM 'dependency_wait:oracle_builder')::bigint AS retrying,
            COUNT(*) FILTER (WHERE status = 'queued' AND attempt_count > 0
                AND (NULLIF(error_message, '') IS NOT NULL OR NULLIF(failure_category, '') IS NOT NULL)
                AND control_reason IS DISTINCT FROM 'dependency_wait:oracle_builder'
                AND available_at > NOW())::bigint AS retry_backoff,
            COUNT(*) FILTER (WHERE status = 'queued' AND archived_at IS NULL
                AND control_reason = 'dependency_wait:oracle_builder')::bigint AS oracle_dependency_waiting,
            COUNT(*) FILTER (WHERE status IN ('failed', 'dead_lettered')
                AND archived_at IS NULL)::bigint AS unarchived_failures,
            COUNT(*) FILTER (WHERE {known_total})::bigint AS known_total_jobs,
            COUNT(*) FILTER (WHERE NOT ({known_total}))::bigint AS unknown_total_jobs,
            SUM(CASE WHEN {known_total} THEN {numeric_jsonb('total')} ELSE 0 END) AS known_total_units,
            SUM(CASE WHEN {current_attempt} THEN {numeric_jsonb('completed')} ELSE 0 END) AS completed_units,
            SUM(CASE WHEN {current_attempt} THEN {numeric_jsonb('failed')} ELSE 0 END) AS failed_units,
            SUM(CASE WHEN {current_attempt} THEN {numeric_jsonb('skipped')} ELSE 0 END) AS skipped_units
        """
        compact_columns = """
            id, run_id, asset_id, stage, status, priority, attempt_count, max_attempts,
            worker_id, submitted_by_user_id, submitted_by_username, summary, progress,
            control_reason, failure_category, error_message, available_at,
            created_at, updated_at, started_at, finished_at, lease_expires_at
        """

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SELECT NOW() AS as_of")
                as_of = (cursor.fetchone() or {}).get("as_of")
                cursor.execute(
                    f"""
                    SELECT {count_select},
                        COUNT(*) FILTER (WHERE {active_status} AND {known_total})::bigint AS active_known_total_jobs,
                        EXTRACT(EPOCH FROM (NOW() - MIN(created_at) FILTER (WHERE status = 'queued'))) AS oldest_queued_age_seconds,
                        COUNT(*) FILTER (WHERE status IN ('leased', 'working') AND lease_expires_at < NOW())::bigint AS expired_leases,
                        COUNT(*) FILTER (WHERE status IN ('leased', 'working')
                            AND {progress_observed_at} < NOW() - (%s * INTERVAL '1 second'))::bigint AS stale_active_jobs,
                        COUNT(*) FILTER (WHERE status IN ('queued', 'leased', 'working', 'paused')
                            AND (control_reason LIKE 'pause_requested:%%' OR control_reason LIKE 'cancel_requested:%%'))::bigint AS pending_controls
                    FROM {self.schema}.processing_jobs
                    {where}
                    """,
                    (stale_seconds, *params),
                )
                total = cursor.fetchone() or {}
                cursor.execute(
                    f"""
                    SELECT stage, {count_select}
                    FROM {self.schema}.processing_jobs
                    {where}
                    GROUP BY stage
                    ORDER BY stage
                    """,
                    tuple(params),
                )
                by_stage = cursor.fetchall()
                cursor.execute(
                    f"""
                    SELECT stage, COALESCE(NULLIF(progress->>'unit', ''), 'unknown') AS unit,
                        {count_select},
                        COUNT(*) FILTER (WHERE status IN ('queued', 'leased', 'working', 'paused')
                            AND NOT ({known_total}))::bigint AS unknown_active_jobs,
                        COUNT(*) FILTER (WHERE {blocked})::bigint AS blocked_jobs,
                        COUNT(*) FILTER (WHERE {finalizing})::bigint AS finalizing_jobs,
                        COUNT(*) FILTER (WHERE status IN ('leased', 'working') AND lease_expires_at < NOW())::bigint AS expired_lease_jobs,
                        COUNT(*) FILTER (WHERE status IN ('leased', 'working')
                            AND {progress_observed_at} < NOW() - (%s * INTERVAL '1 second'))::bigint AS stale_progress_jobs,
                        COUNT(*) FILTER (WHERE {active_status} AND {known_total})::bigint AS active_known_total_jobs,
                        SUM(CASE WHEN {active_status} AND {known_total} THEN {numeric_jsonb('total')} ELSE 0 END) AS active_known_total_units,
                        SUM(CASE WHEN {active_status} AND {current_attempt} THEN {numeric_jsonb('completed')} ELSE 0 END) AS active_completed_units,
                        SUM(CASE WHEN {active_status} AND {current_attempt} THEN {numeric_jsonb('failed')} ELSE 0 END) AS active_failed_units,
                        SUM(CASE WHEN {active_status} AND {current_attempt} THEN {numeric_jsonb('skipped')} ELSE 0 END) AS active_skipped_units,
                        COUNT(*) FILTER (WHERE {terminal_status} AND {known_total})::bigint AS historical_known_total_jobs,
                        COUNT(*) FILTER (WHERE {terminal_status} AND NOT ({known_total}))::bigint AS historical_unknown_total_jobs,
                        SUM(CASE WHEN {terminal_status} AND {known_total} THEN {numeric_jsonb('total')} ELSE 0 END) AS historical_known_total_units,
                        SUM(CASE WHEN {terminal_status} AND {current_attempt} THEN {numeric_jsonb('completed')} ELSE 0 END) AS historical_completed_units,
                        SUM(CASE WHEN {terminal_status} AND {current_attempt} THEN {numeric_jsonb('failed')} ELSE 0 END) AS historical_failed_units,
                        SUM(CASE WHEN {terminal_status} AND {current_attempt} THEN {numeric_jsonb('skipped')} ELSE 0 END) AS historical_skipped_units,
                        SUM(CASE WHEN status IN ('queued', 'leased', 'working', 'paused') AND {known_total}
                            THEN GREATEST(0, {numeric_jsonb('total')} - {numeric_jsonb('completed')}) ELSE 0 END) AS remaining_units,
                        SUM(CASE WHEN status IN ('leased', 'working') AND {current_attempt}
                            AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())
                            AND NOT COALESCE(({finalizing}), false)
                            AND {progress_observed_at} >= NOW() - (%s * INTERVAL '1 second')
                            THEN {recent_rate} ELSE 0 END) AS units_per_second,
                        MAX({progress_observed_at}) FILTER (WHERE status IN ('leased', 'working')) AS rate_observed_at
                    FROM {self.schema}.processing_jobs
                    {where}
                    GROUP BY stage, COALESCE(NULLIF(progress->>'unit', ''), 'unknown')
                    ORDER BY stage, unit
                    """,
                    (stale_seconds, stale_seconds, *params),
                )
                work_groups = cursor.fetchall()
                cursor.execute(
                    f"""
                    SELECT {compact_columns}
                    FROM {self.schema}.processing_jobs
                    {where}
                    ORDER BY CASE WHEN status IN ('queued', 'leased', 'working', 'paused') THEN 0 ELSE 1 END,
                        updated_at DESC, id DESC
                    LIMIT %s
                    """,
                    (*params, job_limit),
                )
                jobs = cursor.fetchall()
                recent_failures: list[dict[str, Any]] = []
                retrying_jobs: list[dict[str, Any]] = []
                dependency_waiting_jobs: list[dict[str, Any]] = []
                if recent_failure_limit:
                    # Retrying rows are operational failures even though their
                    # durable status has returned to queued. Keep this bounded
                    # projection separate from terminal history so an active
                    # retry cannot disappear behind a page of older failures.
                    cursor.execute(
                        f"""
                        SELECT {compact_columns}
                        FROM {self.schema}.processing_jobs
                        {where} AND status = 'queued' AND attempt_count > 0
                            AND (NULLIF(error_message, '') IS NOT NULL OR NULLIF(failure_category, '') IS NOT NULL)
                            AND control_reason IS DISTINCT FROM 'dependency_wait:oracle_builder'
                        ORDER BY updated_at DESC, id DESC
                        LIMIT %s
                        """,
                        (*params, recent_failure_limit),
                    )
                    retrying_jobs = cursor.fetchall()
                    cursor.execute(
                        f"""
                        SELECT {compact_columns}
                        FROM {self.schema}.processing_jobs
                        {where} AND status = 'queued'
                            AND archived_at IS NULL
                            AND control_reason = 'dependency_wait:oracle_builder'
                        ORDER BY updated_at DESC, id DESC
                        LIMIT %s
                        """,
                        (*params, recent_failure_limit),
                    )
                    dependency_waiting_jobs = cursor.fetchall()
                    cursor.execute(
                        f"""
                        SELECT {compact_columns}
                        FROM {self.schema}.processing_jobs
                        {where} AND status IN ('failed', 'dead_lettered')
                        ORDER BY COALESCE(finished_at, updated_at) DESC, id DESC
                        LIMIT %s
                        """,
                        (*params, recent_failure_limit),
                    )
                    recent_failures = cursor.fetchall()
        return {
            "as_of": as_of,
            "stale_after_seconds": stale_seconds,
            "total": total,
            "by_stage": by_stage,
            "work_groups": work_groups,
            "jobs": jobs,
            "retrying_jobs": retrying_jobs,
            "dependency_waiting_jobs": dependency_waiting_jobs,
            "recent_failures": recent_failures,
        }

    def _progress_aggregate_sql(self) -> str:
        def numeric_jsonb(key: str) -> str:
            return f"""
                CASE
                    WHEN progress ? '{key}' AND progress->>'{key}' ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN (progress->>'{key}')::numeric
                    ELSE 0
                END
            """

        return f"""
            SUM({numeric_jsonb("total")}) AS known_total_units,
            SUM({numeric_jsonb("completed")}) AS completed_units,
            SUM({numeric_jsonb("failed")}) AS failed_units,
            SUM({numeric_jsonb("skipped")}) AS skipped_units
        """

    def _job_summary_row(self, row: dict[str, Any]) -> dict[str, Any]:
        known_total = float(row.get("known_total_units") or 0)
        completed = float(row.get("completed_units") or 0)
        progress = {
            "known_total_units": known_total,
            "completed_units": completed,
            "failed_units": float(row.get("failed_units") or 0),
            "skipped_units": float(row.get("skipped_units") or 0),
            "percent": (completed / known_total * 100.0) if known_total > 0 else None,
        }
        return {
            **row,
            "progress": progress,
        }

    def _retry_delay_seconds(self, attempt_count: int) -> int:
        """Return a bounded exponential retry delay for a completed attempt."""
        queue = self.config.queue
        exponent = max(0, attempt_count - 1)
        delay = min(
            max(0, int(queue.retry_backoff_max_seconds)),
            max(0, int(queue.retry_backoff_base_seconds)) * (2 ** exponent),
        )
        # Deterministic jitter avoids a dependency on process-local randomness
        # while spreading retries with the same attempt count slightly.
        return delay + min(max(0, int(queue.retry_backoff_jitter_seconds)), max(0, delay // 4))

    def get_job(self, job_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["id = %s"]
                params: list[Any] = [job_id]
                if project_id:
                    clauses.append("project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.processing_jobs WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                return cursor.fetchone()

    def list_worker_sessions(
        self,
        status: str | None = None,
        capability: str | None = None,
        shutdown_requested: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status = %s")
            params.append(status)
        if capability:
            clauses.append("capabilities ? %s")
            params.append(capability)
        if shutdown_requested is not None:
            clauses.append("shutdown_requested = %s")
            params.append(shutdown_requested)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT *
                    FROM {self.schema}.worker_sessions
                    {where}
                    ORDER BY last_heartbeat DESC, updated_at DESC, worker_id ASC
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def register_planned_run(
        self,
        planned_run: PlannedRun,
        *,
        project_id: str | None = None,
        _connection=None,
    ) -> dict[str, Any]:
        manifest = planned_run.manifest
        schema = self.schema
        resolved_project_id = self._required_project_id(
            project_id or manifest.metadata.get("project_id"),
            "register_planned_run",
        )

        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {schema}.runs (id, project_id, run_key, instrument, source_path, source_type, metadata, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, 'registered')
                    RETURNING id, project_id, run_key, source_path, source_type, status, created_at
                    """,
                    (
                        manifest.run_id,
                        resolved_project_id,
                        manifest.run_key,
                        manifest.instrument,
                        manifest.source_path,
                        manifest.source_type,
                        json.dumps(json_ready(manifest.metadata)),
                    ),
                )
                run_row = cursor.fetchone()

                cursor.executemany(
                    f"""
                    INSERT INTO {schema}.raw_assets
                    (id, project_id, run_id, filename, path, kind, checksum, size_bytes, collections, media_count, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::{schema}.asset_kind, %s, %s, %s, %s, %s::jsonb)
                    """,
                    [
                        (
                            asset.asset_id,
                            resolved_project_id,
                            manifest.run_id,
                            asset.filename,
                            asset.path,
                            asset.kind.value,
                            asset.checksum,
                            asset.size_bytes,
                            normalize_collections(asset.collections),
                            asset.media_count,
                            json.dumps(json_ready(asset.metadata)),
                        )
                        for asset in manifest.assets
                    ],
                )

                cursor.executemany(
                    f"""
                    INSERT INTO {schema}.processing_jobs
                    (id, project_id, run_id, asset_id, stage, status, priority, attempt_count, max_attempts, payload)
                    VALUES (%s, %s, %s, %s, %s::{schema}.stage_name, %s::{schema}.job_status, %s, 0, %s, %s::jsonb)
                    """,
                    [
                        (
                            job.job_id,
                            resolved_project_id,
                            job.run_id,
                            job.asset_id,
                            job.stage.value,
                            job.status.value,
                            job.priority,
                            job.max_attempts,
                            json.dumps(json_ready(job.payload)),
                        )
                        for job in planned_run.jobs
                    ],
                )

                dependency_rows = [
                    (job.job_id, dependency)
                    for job in planned_run.jobs
                    for dependency in job.depends_on
                ]
                if dependency_rows:
                    cursor.executemany(
                        f"""
                        INSERT INTO {schema}.processing_job_dependencies (job_id, depends_on_job_id)
                        VALUES (%s, %s)
                        """,
                        dependency_rows,
                    )

                for job in planned_run.jobs:
                    self._append_job_event(
                        cursor,
                        job.job_id,
                        "job.created",
                        {
                            "stage": job.stage.value,
                            "status": job.status.value,
                            "run_id": job.run_id,
                            "asset_id": job.asset_id,
                            "priority": job.priority,
                            "depends_on": list(job.depends_on),
                        },
                    )

        return {"run": run_row, "asset_count": len(manifest.assets), "job_count": len(planned_run.jobs)}

    def list_assets(
        self,
        run_id: str | None = None,
        project_id: str | None = None,
        collection: str | None = None,
        kind: str | None = None,
        filename: str | None = None,
        path: str | None = None,
        checksum: str | None = None,
        min_size_bytes: int | None = None,
        max_size_bytes: int | None = None,
        media_count: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = %s")
            params.append(project_id)
        if run_id:
            clauses.append("run_id = %s")
            params.append(run_id)
        if collection:
            clauses.append("%s = ANY(collections)")
            params.append(collection)
        if kind:
            clauses.append("kind = %s")
            params.append(kind)
        if filename:
            clauses.append("filename ILIKE %s")
            params.append(f"%{filename}%")
        if path:
            clauses.append("path ILIKE %s")
            params.append(f"%{path}%")
        if checksum:
            clauses.append("checksum = %s")
            params.append(checksum)
        if min_size_bytes is not None:
            clauses.append("size_bytes >= %s")
            params.append(min_size_bytes)
        if max_size_bytes is not None:
            clauses.append("size_bytes <= %s")
            params.append(max_size_bytes)
        if media_count is not None:
            clauses.append("media_count = %s")
            params.append(media_count)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.raw_assets {where} ORDER BY created_at DESC, filename ASC LIMIT %s OFFSET %s",
                    tuple(params),
                )
                return cursor.fetchall()

    def list_collections(
        self,
        collection: str | None = None,
        project_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        inner_clauses = []
        outer_clauses = []
        params: list[Any] = []
        if project_id:
            inner_clauses.append("assets.project_id = %s")
            params.append(project_id)
        if collection:
            outer_clauses.append("collection ILIKE %s")
            params.append(f"%{collection}%")
        inner_where = f"WHERE {' AND '.join(inner_clauses)}" if inner_clauses else ""
        outer_where = f"WHERE {' AND '.join(outer_clauses)}" if outer_clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT *
                    FROM (
                        SELECT collection, COUNT(*) AS asset_count
                        FROM {self.schema}.raw_assets assets
                        CROSS JOIN LATERAL unnest(assets.collections) AS collection
                        {inner_where}
                        GROUP BY collection
                    ) collections
                    {outer_where}
                    ORDER BY collection ASC
                    LIMIT %s OFFSET %s
                    """
                    ,
                    tuple(params),
                )
                return cursor.fetchall()

    def get_asset(self, asset_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["id = %s"]
                params: list[Any] = [asset_id]
                if project_id:
                    clauses.append("project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.raw_assets WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                return cursor.fetchone()

    def update_asset_collections(
        self,
        asset_id: str,
        collections: Any,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        resolved_collections = normalize_collections(collections)
        clauses = ["id = %s"]
        params: list[Any] = [asset_id]
        if project_id:
            clauses.append("project_id = %s")
            params.append(project_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.raw_assets
                    SET
                        collections = %s,
                        metadata = jsonb_set(metadata, '{{collections}}', %s::jsonb, true)
                    WHERE {' AND '.join(clauses)}
                    RETURNING *;
                    """,
                    (resolved_collections, json.dumps(json_ready(resolved_collections)), *params),
                )
                asset = cursor.fetchone()
                if asset is None:
                    connection.rollback()
                    return None
                if str(asset.get("kind")) == AssetKind.TELEMETRY.value:
                    connection.rollback()
                    raise ValueError(
                        "Telemetry source assets are immutable; archive or remove the telemetry source explicitly."
                    )

                status_params: list[Any] = [resolved_collections, str(asset["id"])]
                status_clauses = ["asset_id = %s"]
                if project_id:
                    status_clauses.append("project_id = %s")
                    status_params.append(project_id)
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.frame_processing_status
                    SET collections = %s, updated_at = NOW()
                    WHERE {' AND '.join(status_clauses)};
                    """,
                    tuple(status_params),
                )
            connection.commit()
        return asset

    def delete_asset(self, asset_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        clauses = ["assets.id = %s"]
        params: list[Any] = [asset_id]
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        where = " AND ".join(clauses)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT assets.*,
                           COUNT(DISTINCT frames.id) AS frame_count
                    FROM {self.schema}.raw_assets assets
                    LEFT JOIN {self.schema}.frames frames ON frames.asset_id = assets.id
                    WHERE {where}
                    GROUP BY assets.id;
                    """,
                    tuple(params),
                )
                asset = cursor.fetchone()
                if asset is None:
                    connection.rollback()
                    return None

                cursor.execute(
                    f"""
                    SELECT
                        (
                            SELECT COUNT(*)
                            FROM {self.schema}.detection_candidate detections
                            JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                            WHERE frames.asset_id = %s
                        ) AS candidate_detection_count,
                        (
                            SELECT COUNT(*)
                            FROM {self.schema}.detections_refined refined
                            WHERE refined.frame_id IN (
                                SELECT id FROM {self.schema}.frames WHERE asset_id = %s
                            )
                            OR refined.candidate_detection_id IN (
                                SELECT detections.id
                                FROM {self.schema}.detection_candidate detections
                                JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                                WHERE frames.asset_id = %s
                            )
                        ) AS refined_detection_count;
                    """,
                    (asset_id, asset_id, asset_id),
                )
                detection_counts = cursor.fetchone() or {}

                cursor.execute(
                    f"""
                    SELECT DISTINCT payload_ref
                    FROM (
                        SELECT frames.kvstore_hash AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                        UNION ALL
                        SELECT frames.payload_ref AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                        UNION ALL
                        SELECT frames.preprocessed_kvstore_hash AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                        UNION ALL
                        SELECT frames.preprocessed_payload_ref AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                        UNION ALL
                        SELECT frames.background_kvstore_hash AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                        UNION ALL
                        SELECT frames.background_payload_ref AS payload_ref
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id = %s
                    ) refs
                    WHERE payload_ref IS NOT NULL AND payload_ref <> '';
                    """,
                    (asset_id, asset_id, asset_id, asset_id, asset_id, asset_id),
                )
                payload_refs = sorted({str(row["payload_ref"]) for row in cursor.fetchall() if row.get("payload_ref")})

                unreferenced_refs: list[str] = []
                for payload_ref in payload_refs:
                    cursor.execute(
                        f"""
                        SELECT COUNT(*) AS count
                        FROM {self.schema}.frames frames
                        WHERE frames.asset_id <> %s
                          AND (
                            frames.kvstore_hash = %s
                            OR frames.payload_ref = %s
                            OR frames.preprocessed_kvstore_hash = %s
                            OR frames.preprocessed_payload_ref = %s
                            OR frames.background_kvstore_hash = %s
                            OR frames.background_payload_ref = %s
                          );
                        """,
                        (asset_id, payload_ref, payload_ref, payload_ref, payload_ref, payload_ref, payload_ref),
                    )
                    ref_row = cursor.fetchone()
                    if int(ref_row["count"] if ref_row is not None else 0) == 0:
                        unreferenced_refs.append(payload_ref)

                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.detections_refined refined
                    WHERE refined.frame_id IN (
                        SELECT id FROM {self.schema}.frames WHERE asset_id = %s
                    )
                    OR refined.candidate_detection_id IN (
                        SELECT detections.id
                        FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        WHERE frames.asset_id = %s
                    );
                    """,
                    (asset_id, asset_id),
                )
                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.detection_candidate detections
                    USING {self.schema}.frames frames
                    WHERE detections.frame_id = frames.id
                      AND frames.asset_id = %s;
                    """,
                    (asset_id,),
                )

                try:
                    cursor.execute(
                        f"DELETE FROM {self.schema}.raw_assets WHERE id = %s RETURNING *",
                        (asset_id,),
                    )
                except psycopg.IntegrityError as exc:
                    if exc.diag.constraint_name != "processing_run_targets_asset_fkey":
                        raise
                    raise ValueError("The asset is referenced by a frozen processing run.") from exc
                deleted = cursor.fetchone()
            connection.commit()
        if deleted is None:
            return None
        return {
            "asset": deleted,
            "frame_count": int(asset.get("frame_count") or 0),
            "candidate_detection_count": int(detection_counts.get("candidate_detection_count") or 0),
            "refined_detection_count": int(detection_counts.get("refined_detection_count") or 0),
            "generated_kvstore_keys": payload_refs,
            "unreferenced_kvstore_keys": unreferenced_refs,
        }

    def count_frames(self, asset_id: str, *, project_id: str | None = None) -> int:
        clauses = ["frames.asset_id = %s"]
        params: list[Any] = [asset_id]
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS frame_count
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
        return int(row["frame_count"] if row is not None else 0)

    def replace_frames(self, run_id: str, frames: Sequence[FrameRecord]) -> list[dict[str, Any]]:
        if not frames:
            return []
        asset_id = frames[0].asset_id
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM {self.schema}.frames WHERE asset_id = %s", (asset_id,))
                inserted: list[dict[str, Any]] = []
                for frame in frames:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.frames
                        (run_id, asset_id, frame_index, captured_at, width, height,
                         bbox_x, bbox_y, parent_frame_id, source_ref, kvstore_hash, preview_thumbhash,
                         payload_ref, payload_encoding, payload_format, payload_dtype, payload_shape, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                        RETURNING *;
                        """,
                        (
                            frame.run_id or run_id,
                            frame.asset_id,
                            frame.frame_index,
                            frame.captured_at,
                            frame.width,
                            frame.height,
                            frame.bbox_x,
                            frame.bbox_y,
                            frame.parent_frame_id,
                            frame.source_ref,
                            frame.kvstore_hash,
                            frame.preview_thumbhash,
                            frame.payload_ref or frame.metadata.get("kvstore_key") or frame.kvstore_hash,
                            frame.payload_encoding or frame.metadata.get("kvstore_encoding"),
                            frame.payload_format or frame.metadata.get("kvstore_format"),
                            frame.payload_dtype or frame.metadata.get("dtype"),
                            json.dumps(json_ready(frame.payload_shape or frame.metadata.get("shape") or [])),
                            json.dumps(json_ready(frame.metadata)),
                        ),
                    )
                    inserted.append(cursor.fetchone())
            connection.commit()
        return inserted

    def list_frames(
        self,
        asset_id: str,
        project_id: str | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["frames.asset_id = %s"]
        params: list[Any] = [asset_id]
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        if start_frame is not None:
            clauses.append("frame_index >= %s")
            params.append(start_frame)
        if end_frame is not None:
            clauses.append("frame_index <= %s")
            params.append(end_frame)
        limit_sql = "LIMIT %s" if limit is not None else ""
        offset_sql = "OFFSET %s" if offset else ""
        if limit is not None:
            params.append(limit)
        if offset:
            params.append(max(0, int(offset)))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY frames.frame_index DESC
                    {limit_sql}
                    {offset_sql}
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def get_frame(self, frame_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["frames.id = %s"]
                params: list[Any] = [frame_id]
                if project_id:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                return cursor.fetchone()

    def get_frame_by_asset_index(
        self,
        asset_id: str,
        frame_index: int,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["frames.asset_id = %s", "frames.frame_index = %s"]
                params: list[Any] = [asset_id, frame_index]
                if project_id:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                return cursor.fetchone()

    def list_frame_records(
        self,
        asset_id: str,
        project_id: str | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[FrameRecord]:
        return [
            FrameRecord.from_row(row)
            for row in self.list_frames(
                asset_id,
                project_id=project_id,
                start_frame=start_frame,
                end_frame=end_frame,
                limit=limit,
                offset=offset,
            )
        ]

    def get_frame_record(self, frame_id: str, *, project_id: str | None = None) -> FrameRecord | None:
        row = self.get_frame(frame_id, project_id=project_id)
        if row is None:
            return None
        return FrameRecord.from_row(row)

    def get_frame_records(
        self,
        frame_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[FrameRecord]:
        """Load selected frame records in caller-provided order."""
        resolved_frame_ids = [str(frame_id) for frame_id in frame_ids]
        if not resolved_frame_ids:
            return []
        clauses = ["frames.id = ANY(%s)"]
        params: list[Any] = [resolved_frame_ids]
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                rows = cursor.fetchall()
        records_by_id = {
            str(row["id"]): FrameRecord.from_row(row)
            for row in rows
        }
        return [records_by_id[frame_id] for frame_id in resolved_frame_ids if frame_id in records_by_id]

    def create_live_frame_copy(
        self,
        frame_id: str,
        *,
        operation: str,
        project_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a sandbox frame row that shares the source payload but owns live outputs."""
        live_metadata = {
            "live_preview": {
                "is_sandbox": True,
                "source_frame_id": str(frame_id),
                "operation": str(operation),
                **dict(metadata or {}),
            }
        }
        with self.connect() as connection:
            with connection.cursor() as cursor:
                project_clause = ""
                project_params: list[Any] = []
                if project_id is not None:
                    project_clause = "AND assets.project_id = %s"
                    project_params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT assets.id
                    FROM {self.schema}.raw_assets assets
                    JOIN {self.schema}.frames source ON source.asset_id = assets.id
                    WHERE source.id = %s
                      {project_clause}
                    FOR UPDATE
                    """,
                    (frame_id, *project_params),
                )
                if cursor.fetchone() is None:
                    raise KeyError(frame_id)
                cursor.execute(
                    f"""
                    WITH source AS (
                        SELECT *
                        FROM {self.schema}.frames
                        WHERE id = %s
                    ),
                    next_index AS (
                        SELECT
                            CASE
                                WHEN MIN(frame_index) FILTER (WHERE frame_index < 0) IS NULL THEN -1
                                ELSE MIN(frame_index) FILTER (WHERE frame_index < 0) - 1
                            END AS frame_index
                        FROM {self.schema}.frames
                        WHERE asset_id = (SELECT asset_id FROM source)
                    )
                    INSERT INTO {self.schema}.frames
                    (run_id, asset_id, frame_index, captured_at, width, height,
                     bbox_x, bbox_y, parent_frame_id, source_ref, kvstore_hash, preview_thumbhash,
                     payload_ref, payload_encoding, payload_format, payload_dtype, payload_shape,
                     background_kvstore_hash, background_payload_ref, background_payload_encoding,
                     background_payload_format, background_payload_dtype, background_payload_shape,
                     background_metadata, flatfield_profile, flatfield_metadata, metadata)
                    SELECT
                        source.run_id,
                        source.asset_id,
                        next_index.frame_index,
                        source.captured_at,
                        source.width,
                        source.height,
                        source.bbox_x,
                        source.bbox_y,
                        source.id,
                        source.source_ref,
                        source.kvstore_hash,
                        source.preview_thumbhash,
                        source.payload_ref,
                        source.payload_encoding,
                        source.payload_format,
                        source.payload_dtype,
                        source.payload_shape,
                        source.background_kvstore_hash,
                        source.background_payload_ref,
                        source.background_payload_encoding,
                        source.background_payload_format,
                        source.background_payload_dtype,
                        source.background_payload_shape,
                        source.background_metadata,
                        source.flatfield_profile,
                        source.flatfield_metadata,
                        COALESCE(source.metadata, '{{}}'::jsonb) || %s::jsonb
                    FROM source, next_index
                    RETURNING *;
                    """,
                    (frame_id, json.dumps(json_ready(live_metadata))),
                )
                row = cursor.fetchone()
            connection.commit()
        if row is None:
            raise KeyError(frame_id)
        return row

    def list_live_frame_copies(
        self,
        *,
        source_frame_id: str | None = None,
        operation: str | None = None,
        project_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["frames.metadata->'live_preview'->>'is_sandbox' = 'true'"]
        params: list[Any] = []
        if source_frame_id:
            clauses.append("frames.metadata->'live_preview'->>'source_frame_id' = %s")
            params.append(str(source_frame_id))
        if operation:
            clauses.append("frames.metadata->'live_preview'->>'operation' = %s")
            params.append(str(operation))
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY frames.created_at DESC, frames.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def count_frame_payload_references(
        self,
        payload_ref: str,
        *,
        exclude_frame_id: str | None = None,
    ) -> int:
        frame_clauses = [
            """
            (
                kvstore_hash = %s
                OR payload_ref = %s
                OR preprocessed_kvstore_hash = %s
                OR preprocessed_payload_ref = %s
                OR background_kvstore_hash = %s
                OR background_payload_ref = %s
            )
            """
        ]
        params: list[Any] = [payload_ref] * 6
        if exclude_frame_id is not None:
            frame_clauses.append("id <> %s")
            params.append(exclude_frame_id)
        params.extend([payload_ref] * 6)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        (
                            SELECT COUNT(*)
                            FROM {self.schema}.frames
                            WHERE {' AND '.join(frame_clauses)}
                        )
                        + (
                            SELECT COUNT(*)
                            FROM {self.schema}.processing_recipe_checkpoints checkpoints
                            WHERE checkpoints.input_binding->>'payload_ref' = %s
                               OR checkpoints.input_binding#>>'{{source,payload_ref}}' = %s
                               OR checkpoints.result_metadata#>>'{{recipe_manifest,corrections,background,payload_ref}}' = %s
                               OR checkpoints.result_metadata#>>'{{recipe_manifest,corrections,mask,payload_ref}}' = %s
                               OR checkpoints.result_metadata#>>'{{recipe_manifest,mask,payload_ref}}' = %s
                        )
                        + (
                            SELECT COUNT(*)
                            FROM {self.schema}.processing_recipe_logical_products products
                            WHERE products.descriptor->>'payload_ref' = %s
                        ) AS count
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
        return int(row["count"] if row is not None else 0)

    def delete_live_frame_copy(self, frame_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        """Delete one live-preview sandbox frame and return generated payload refs."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                project_clause = ""
                project_params: list[Any] = []
                if project_id is not None:
                    project_clause = "AND assets.project_id = %s"
                    project_params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT frames.*
                    FROM {self.schema}.frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE frames.id = %s
                      AND frames.metadata->'live_preview'->>'is_sandbox' = 'true'
                      {project_clause}
                    """,
                    (frame_id, *project_params),
                )
                row = cursor.fetchone()
                if row is None:
                    connection.rollback()
                    return None
                generated_keys = sorted(
                    {
                        str(key)
                        for key in (
                            row.get("preprocessed_payload_ref"),
                            row.get("preprocessed_kvstore_hash"),
                            row.get("background_payload_ref"),
                            row.get("background_kvstore_hash"),
                        )
                        if key
                    }
                )
                unreferenced_keys = []
                for key in generated_keys:
                    cursor.execute(
                        f"""
                        SELECT COUNT(*) AS count
                        FROM {self.schema}.frames
                        WHERE id <> %s
                          AND (
                            kvstore_hash = %s
                            OR payload_ref = %s
                            OR preprocessed_kvstore_hash = %s
                            OR preprocessed_payload_ref = %s
                            OR background_kvstore_hash = %s
                            OR background_payload_ref = %s
                          )
                        """,
                        (frame_id, key, key, key, key, key, key),
                    )
                    ref_row = cursor.fetchone()
                    if int(ref_row["count"] if ref_row is not None else 0) == 0:
                        unreferenced_keys.append(key)
                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.frames
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (frame_id,),
                )
                deleted = cursor.fetchone()
            connection.commit()
        if deleted is None:
            return None
        return {
            "frame": deleted,
            "generated_kvstore_keys": generated_keys,
            "unreferenced_kvstore_keys": unreferenced_keys,
        }

    def update_frame_preprocessed_payload(
        self,
        frame_id: str,
        *,
        project_id: str | None = None,
        kvstore_hash: str,
        preview_thumbhash: bytes,
        payload_ref: str,
        payload_encoding: str,
        payload_format: str,
        payload_dtype: str,
        payload_shape: Sequence[int],
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(cursor, project_id, frame_ids=[frame_id])
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.frames
                    SET
                        preprocessed_kvstore_hash = %s,
                        preprocessed_preview_thumbhash = %s,
                        preprocessed_payload_ref = %s,
                        preprocessed_payload_encoding = %s,
                        preprocessed_payload_format = %s,
                        preprocessed_payload_dtype = %s,
                        preprocessed_payload_shape = %s::jsonb,
                        preprocessed_metadata = %s::jsonb
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (
                        kvstore_hash,
                        preview_thumbhash,
                        payload_ref,
                        payload_encoding,
                        payload_format,
                        payload_dtype,
                        json.dumps(json_ready(list(payload_shape))),
                        json.dumps(json_ready(metadata or {})),
                        frame_id,
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        if row is None:
            raise KeyError(frame_id)
        return row

    def update_frame_preprocessed_payloads(
        self,
        payloads: Sequence[dict[str, Any]],
        *,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Persist preprocessed payload metadata in one database transaction."""
        if not payloads:
            return []
        frame_ids = [str(payload["frame_id"]) for payload in payloads]
        statement = f"""
            UPDATE {self.schema}.frames
            SET
                preprocessed_kvstore_hash = %s,
                preprocessed_preview_thumbhash = %s,
                preprocessed_payload_ref = %s,
                preprocessed_payload_encoding = %s,
                preprocessed_payload_format = %s,
                preprocessed_payload_dtype = %s,
                preprocessed_payload_shape = %s::jsonb,
                preprocessed_metadata = %s::jsonb
            WHERE id = %s
        """
        parameters = [
            (
                payload["kvstore_hash"],
                payload["preview_thumbhash"],
                payload["payload_ref"],
                payload["payload_encoding"],
                payload["payload_format"],
                payload["payload_dtype"],
                json.dumps(json_ready(list(payload["payload_shape"]))),
                json.dumps(json_ready(payload.get("metadata") or {})),
                payload["frame_id"],
            )
            for payload in payloads
        ]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(cursor, project_id, frame_ids=frame_ids)
                cursor.executemany(statement, parameters)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.frames WHERE id = ANY(%s)",
                    (frame_ids,),
                )
                rows = cursor.fetchall()
            connection.commit()
        rows_by_id = {str(row["id"]): row for row in rows}
        missing = [frame_id for frame_id in frame_ids if frame_id not in rows_by_id]
        if missing:
            raise KeyError(missing[0])
        return [rows_by_id[frame_id] for frame_id in frame_ids]

    def update_frame_background_payloads(
        self,
        frame_ids: Sequence[str],
        *,
        project_id: str | None = None,
        kvstore_hash: str,
        payload_ref: str,
        payload_encoding: str,
        payload_format: str,
        payload_dtype: str,
        payload_shape: Sequence[int],
        metadata: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        resolved_frame_ids = [str(frame_id) for frame_id in frame_ids]
        if not resolved_frame_ids:
            return []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(cursor, project_id, frame_ids=resolved_frame_ids)
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.frames
                    SET
                        background_kvstore_hash = %s,
                        background_payload_ref = %s,
                        background_payload_encoding = %s,
                        background_payload_format = %s,
                        background_payload_dtype = %s,
                        background_payload_shape = %s::jsonb,
                        background_metadata = %s::jsonb
                    WHERE id = ANY(%s::uuid[])
                    RETURNING *;
                    """,
                    (
                        kvstore_hash,
                        payload_ref,
                        payload_encoding,
                        payload_format,
                        payload_dtype,
                        json.dumps(json_ready(list(payload_shape))),
                        json.dumps(json_ready(metadata or {})),
                        resolved_frame_ids,
                    ),
                )
                rows = cursor.fetchall()
            connection.commit()
        if len(rows) != len(resolved_frame_ids):
            found_ids = {str(row["id"]) for row in rows}
            missing = [frame_id for frame_id in resolved_frame_ids if frame_id not in found_ids]
            raise KeyError(f"Frame(s) not found: {', '.join(missing)}")
        return rows

    def update_frame_background_payload_assignments(
        self,
        assignments: Sequence[dict[str, Any]],
        *,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Assign independently generated background payloads in one transaction."""
        if not assignments:
            return []
        frame_ids = [str(assignment["frame_id"]) for assignment in assignments]
        payload = [
            {
                **assignment,
                "frame_id": str(assignment["frame_id"]),
                "payload_shape": (
                    json_ready(list(assignment.get("payload_shape") or []))
                    if "payload_shape" in assignment
                    else None
                ),
                "metadata": (
                    json_ready(dict(assignment.get("metadata") or {}))
                    if "metadata" in assignment
                    else None
                ),
                "flatfield_profile": json_ready(assignment.get("flatfield_profile")),
                "flatfield_metadata": (
                    json_ready(dict(assignment.get("flatfield_metadata") or {}))
                    if "flatfield_metadata" in assignment
                    else None
                ),
            }
            for assignment in assignments
        ]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(cursor, project_id, frame_ids=frame_ids)
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.frames AS frames
                    SET
                        background_kvstore_hash = COALESCE(assignment.kvstore_hash, frames.background_kvstore_hash),
                        background_payload_ref = COALESCE(assignment.payload_ref, frames.background_payload_ref),
                        background_payload_encoding = COALESCE(assignment.payload_encoding, frames.background_payload_encoding),
                        background_payload_format = COALESCE(assignment.payload_format, frames.background_payload_format),
                        background_payload_dtype = COALESCE(assignment.payload_dtype, frames.background_payload_dtype),
                        background_payload_shape = COALESCE(assignment.payload_shape, frames.background_payload_shape),
                        background_metadata = COALESCE(assignment.metadata, frames.background_metadata),
                        flatfield_profile = COALESCE(assignment.flatfield_profile, frames.flatfield_profile),
                        flatfield_metadata = COALESCE(assignment.flatfield_metadata, frames.flatfield_metadata)
                    FROM jsonb_to_recordset(%s::jsonb) AS assignment(
                        frame_id uuid,
                        kvstore_hash text,
                        payload_ref text,
                        payload_encoding text,
                        payload_format text,
                        payload_dtype text,
                        payload_shape jsonb,
                        metadata jsonb,
                        flatfield_profile real[],
                        flatfield_metadata jsonb
                    )
                    WHERE frames.id = assignment.frame_id
                    RETURNING frames.*;
                    """,
                    (json.dumps(payload),),
                )
                rows = cursor.fetchall()
            connection.commit()
        if len(rows) != len(frame_ids):
            found_ids = {str(row["id"]) for row in rows}
            missing = [frame_id for frame_id in frame_ids if frame_id not in found_ids]
            raise KeyError(f"Frame(s) not found: {', '.join(missing)}")
        return rows

    def _insert_detection_rows(
        self,
        cursor,
        run_id: str,
        detections: Sequence[DetectionRecord],
        *,
        returning: Literal["full", "ids", "none"] = "full",
        batch_rows: int = DETECTION_INSERT_BATCH_ROWS,
        batch_bytes: int = DETECTION_INSERT_BATCH_BYTES,
    ) -> list[dict[str, Any]]:
        """Insert candidates through bounded pipelined statement groups.

        The byte limit is based on the encoded parameter values. A single row
        larger than the limit is allowed as its own batch so that valid large
        ROI payloads remain publishable.
        """
        if returning not in {"full", "ids", "none"}:
            raise ValueError("returning must be one of: full, ids, none")
        if batch_rows < 1:
            raise ValueError("batch_rows must be at least 1")
        if batch_bytes < 1:
            raise ValueError("batch_bytes must be at least 1")

        frame_stores = self._hot_stores_for_frames({str(row.frame_id) for row in detections}, cursor=cursor)
        stores = {id(store): store for store in frame_stores.values()}
        if len(stores) > 1:
            raise ValueError("Candidate publication spans multiple project payload stores.")
        store = next(iter(stores.values()), None)

        def parameters(detection: DetectionRecord, stored: DetectionRecord) -> tuple[Any, ...]:
            roi_size = None if detection.roi_payload is None else len(detection.roi_payload)
            mask_size = None if detection.mask_payload is None else len(detection.mask_payload)
            return (
                run_id,
                detection.frame_id,
                detection.roi_index,
                detection.bbox_x,
                detection.bbox_y,
                detection.bbox_w,
                detection.bbox_h,
                detection.crop_bbox_x,
                detection.crop_bbox_y,
                detection.crop_bbox_w,
                detection.crop_bbox_h,
                detection.area,
                detection.perimeter,
                detection.major_axis_length,
                detection.minor_axis_length,
                detection.centroid_x,
                detection.centroid_y,
                detection.major_axis_center_x,
                detection.major_axis_center_y,
                detection.major_axis_orientation_degrees,
                detection.major_axis_direction_degrees,
                detection.min_gray_value,
                detection.mean_gray_value,
                stored.roi_payload_ref,
                stored.mask_payload_ref,
                roi_size,
                mask_size,
                stored.roi_encoding,
                stored.roi_format,
                stored.roi_dtype,
                json.dumps(json_ready(stored.roi_shape)),
                stored.mask_encoding,
                stored.mask_format,
                stored.mask_dtype,
                json.dumps(json_ready(stored.mask_shape)),
                json.dumps(json_ready(stored.metadata)),
            )

        def parameter_bytes(values: Sequence[Any]) -> int:
            total = 0
            for value in values:
                if isinstance(value, (bytes, bytearray, memoryview)):
                    total += len(value)
                elif isinstance(value, str):
                    total += len(value.encode("utf-8"))
                elif value is not None:
                    total += len(str(value))
            return total

        pending: list[DetectionRecord] = []
        pending_bytes = 0
        inserted: list[dict[str, Any]] = []

        def flush() -> None:
            nonlocal pending, pending_bytes
            if not pending:
                return
            payloads: list[bytes] = []
            paired_payloads: dict[int, bool] = {}
            for detection in pending:
                if detection.roi_payload is not None:
                    payloads.append(bytes(detection.roi_payload))
                paired_payloads[id(detection)] = _has_packed_roi_pair(detection)
                if detection.mask_payload is not None:
                    if not paired_payloads[id(detection)]:
                        payloads.append(bytes(detection.mask_payload))
            if payloads and store is None:
                raise RuntimeError("Hot object storage is not configured for ROI payloads.")
            put_many = getattr(store, "put_many", None)
            if payloads and callable(put_many):
                refs = list(put_many(payloads))
            else:
                refs = [store.put_store(payload) for payload in payloads]
            if len(refs) != len(payloads):
                raise RuntimeError("Hot object storage returned an incorrect number of references.")
            ref_iter = iter(refs)
            parameter_rows = []
            for detection in pending:
                roi_ref = (
                    next(ref_iter)
                    if detection.roi_payload is not None else detection.roi_payload_ref
                )
                mask_ref = (
                    roi_ref if paired_payloads[id(detection)] else next(ref_iter)
                    if detection.mask_payload is not None else detection.mask_payload_ref
                )
                stored = replace(detection, roi_payload=None, mask_payload=None,
                                 roi_payload_ref=roi_ref, mask_payload_ref=mask_ref)
                parameter_rows.append(parameters(detection, stored))
            returning_sql = {
                "full": "RETURNING *",
                "ids": "RETURNING id",
                "none": "",
            }[returning]
            statement = f"""
                INSERT INTO {self.schema}.detection_candidate
                (run_id, frame_id, roi_index, bbox_x, bbox_y, bbox_w, bbox_h,
                 crop_bbox_x, crop_bbox_y, crop_bbox_w, crop_bbox_h,
                 area, perimeter, major_axis_length, minor_axis_length,
                 centroid_x, centroid_y, major_axis_center_x, major_axis_center_y,
                 major_axis_orientation_degrees, major_axis_direction_degrees,
                 min_gray_value, mean_gray_value, roi_payload_ref, mask_payload_ref,
                 roi_payload_bytes, mask_payload_bytes,
                 roi_encoding, roi_format, roi_dtype, roi_shape,
                 mask_encoding, mask_format, mask_dtype, mask_shape, metadata)
                VALUES ({_DETECTION_INSERT_VALUE_SQL})
                {returning_sql};
                """
            cursor.executemany(
                statement,
                parameter_rows,
                returning=returning != "none",
            )
            if returning != "none":
                while True:
                    inserted.extend(cursor.fetchall())
                    if not cursor.nextset():
                        break
            pending = []
            pending_bytes = 0

        for detection in detections:
            # Estimate reference sizes before upload and include the source bytes.
            row = parameters(detection, detection)
            row_bytes = (parameter_bytes(row) + 128
                         + len(detection.roi_payload or b"") + len(detection.mask_payload or b""))
            if pending and (len(pending) >= batch_rows or pending_bytes + row_bytes > batch_bytes):
                flush()
            pending.append(detection)
            pending_bytes += row_bytes
        flush()
        return [self._hydrate_detection_row(row, store) for row in inserted]

    def upsert_refined_detections(
        self,
        refined_detections: Sequence[tuple[str, DetectionRecord]],
        *,
        job_id: str | None = None,
        project_id: str | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> list[dict[str, Any]]:
        if not refined_detections:
            return []
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        if worker_id is not None and (job_id is None or project_id is None):
            raise ValueError("Fenced refinement publication requires job_id and project_id.")
        # Keep input order when a retry lookup is found while earlier rows are
        # waiting for their SkerryKV batch to be published.
        inserted: list[dict[str, Any] | None] = [None] * len(refined_detections)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(
                    cursor,
                    project_id,
                    job_ids=[job_id] if job_id else None,
                    detection_ids=[candidate_id for candidate_id, _ in refined_detections],
                    frame_ids=[detection.frame_id for _, detection in refined_detections],
                )
                cursor.execute(
                    f"SELECT DISTINCT frame_id FROM {self.schema}.detection_candidate WHERE id = ANY(%s::uuid[])",
                    ([candidate_id for candidate_id, _ in refined_detections],),
                )
                queue_frame_ids = [str(row["frame_id"]) for row in cursor.fetchall()]
                frame_stores = self._hot_stores_for_frames({str(row.frame_id) for _, row in refined_detections}, cursor=cursor)
                self._lock_refinement_queue_frames(cursor, queue_frame_ids)
                pending: list[tuple[int, str, DetectionRecord, int | None, int | None]] = []
                pending_payloads = 0
                pending_bytes = 0

                def flush_pending() -> None:
                    nonlocal pending, pending_payloads, pending_bytes
                    if not pending:
                        return
                    store = frame_stores[str(pending[0][2].frame_id)]
                    payloads: list[bytes] = []
                    paired_payloads: dict[int, bool] = {}
                    for _, _, detection, _, _ in pending:
                        if detection.roi_payload is not None:
                            payloads.append(bytes(detection.roi_payload))
                        paired_payloads[id(detection)] = _has_packed_roi_pair(detection)
                        if detection.mask_payload is not None:
                            if not paired_payloads[id(detection)]:
                                payloads.append(bytes(detection.mask_payload))
                    if payloads and store is None:
                        raise RuntimeError("Hot object storage is not configured for ROI payloads.")
                    put_many = getattr(store, "put_many", None)
                    if payloads and callable(put_many):
                        refs = list(put_many(payloads))
                    else:
                        refs = [store.put_store(payload) for payload in payloads]
                    if len(refs) != len(payloads):
                        raise RuntimeError("Hot object storage returned an incorrect number of references.")
                    ref_iter = iter(refs)
                    for index, candidate_detection_id, detection, roi_size, mask_size in pending:
                        roi_ref = (
                            next(ref_iter)
                            if detection.roi_payload is not None
                            else detection.roi_payload_ref
                        )
                        mask_ref = (
                            roi_ref if paired_payloads[id(detection)] else next(ref_iter)
                            if detection.mask_payload is not None
                            else detection.mask_payload_ref
                        )
                        stored_detection = replace(
                            detection,
                            roi_payload=None,
                            mask_payload=None,
                            roi_payload_ref=roi_ref,
                            mask_payload_ref=mask_ref,
                        )
                        cursor.execute(
                            f"""
                            INSERT INTO {self.schema}.detections_refined
                            (candidate_detection_id, job_id, run_id, frame_id, roi_index, bbox_x, bbox_y, bbox_w, bbox_h,
                             crop_bbox_x, crop_bbox_y, crop_bbox_w, crop_bbox_h,
                             area, perimeter, major_axis_length, minor_axis_length,
                             centroid_x, centroid_y, major_axis_center_x, major_axis_center_y,
                             major_axis_orientation_degrees, major_axis_direction_degrees,
                             min_gray_value, mean_gray_value, roi_payload_ref, mask_payload_ref,
                             roi_payload_bytes, mask_payload_bytes,
                             roi_encoding, roi_format, roi_dtype, roi_shape,
                             mask_encoding, mask_format, mask_dtype, mask_shape, refinement_method, metadata)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s,
                                    %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s,
                                    %s, %s, %s, %s::jsonb,
                                    %s, %s, %s, %s::jsonb,
                                    %s, %s::jsonb)
                            RETURNING *;
                            """,
                            (
                                candidate_detection_id, job_id, detection.run_id, detection.frame_id,
                                detection.roi_index, detection.bbox_x, detection.bbox_y,
                                detection.bbox_w, detection.bbox_h, detection.crop_bbox_x,
                                detection.crop_bbox_y, detection.crop_bbox_w, detection.crop_bbox_h,
                                detection.area, detection.perimeter, detection.major_axis_length,
                                detection.minor_axis_length, detection.centroid_x, detection.centroid_y,
                                detection.major_axis_center_x, detection.major_axis_center_y,
                                detection.major_axis_orientation_degrees,
                                detection.major_axis_direction_degrees, detection.min_gray_value,
                                detection.mean_gray_value, stored_detection.roi_payload_ref,
                                stored_detection.mask_payload_ref, roi_size, mask_size,
                                stored_detection.roi_encoding, stored_detection.roi_format,
                                stored_detection.roi_dtype,
                                json.dumps(json_ready(stored_detection.roi_shape)),
                                stored_detection.mask_encoding, stored_detection.mask_format,
                                stored_detection.mask_dtype,
                                json.dumps(json_ready(stored_detection.mask_shape)),
                                stored_detection.metadata.get("refinement_method", "identity"),
                                json.dumps(json_ready(stored_detection.metadata)),
                            ),
                        )
                        inserted[index] = cursor.fetchone()
                    pending = []
                    pending_payloads = 0
                    pending_bytes = 0

                pending_identities: set[tuple[str, int]] = set()
                for index, (candidate_detection_id, detection) in enumerate(refined_detections):
                    identity = (candidate_detection_id, int(detection.roi_index))
                    # Preserve the old sequential semantics when an input happens
                    # to repeat an output identity: write the earlier one before
                    # its duplicate performs its retry lookup.
                    if job_id is not None and identity in pending_identities:
                        flush_pending()
                        pending_identities.clear()
                    if job_id is not None:
                        # Residual/split results retain a distinct ROI index but are
                        # stored against their real parent candidate.  The ROI index
                        # is therefore part of the output identity: locking or
                        # looking up only by candidate would collapse valid siblings.
                        cursor.execute(
                            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));",
                            (
                                f"roi-refinement:{job_id}:{candidate_detection_id}:"
                                f"{int(detection.roi_index)}",
                            ),
                        )
                        cursor.execute(
                            f"""
                            SELECT * FROM {self.schema}.detections_refined
                            WHERE job_id = %s AND candidate_detection_id = %s AND roi_index = %s
                            ORDER BY created_at DESC, id DESC
                            LIMIT 1
                            FOR UPDATE;
                            """,
                            (job_id, candidate_detection_id, int(detection.roi_index)),
                        )
                        existing = cursor.fetchone()
                        if existing is not None:
                            inserted[index] = existing
                            continue
                    roi_size = None if detection.roi_payload is None else len(detection.roi_payload)
                    mask_size = None if detection.mask_payload is None else len(detection.mask_payload)
                    payload_count = int(detection.roi_payload is not None) + int(detection.mask_payload is not None)
                    payload_bytes = (roi_size or 0) + (mask_size or 0)
                    if pending and (
                        len(pending) >= HOT_STORAGE_BATCH_ITEMS
                        or frame_stores[str(pending[0][2].frame_id)] is not frame_stores[str(detection.frame_id)]
                        or pending_payloads + payload_count > HOT_STORAGE_BATCH_ITEMS
                        or pending_bytes + payload_bytes > HOT_STORAGE_BATCH_BYTES
                    ):
                        flush_pending()
                        pending_identities.clear()
                    pending.append((index, candidate_detection_id, detection, roi_size, mask_size))
                    pending_identities.add(identity)
                    pending_payloads += payload_count
                    pending_bytes += payload_bytes
                flush_pending()
                self._refresh_refinement_queue_frames(cursor, queue_frame_ids)
                if worker_id is not None and lease_token is not None:
                    self._assert_refinement_publication_claim(
                        cursor,
                        job_id=str(job_id),
                        project_id=str(project_id),
                        worker_id=worker_id,
                        lease_token=lease_token,
                    )
            connection.commit()
        return [
            self._hydrate_detection_row(row, frame_stores[str(detection.frame_id)])
            for row, (_, detection) in zip(inserted, refined_detections, strict=True) if row is not None
        ]

    def _assert_refinement_publication_claim(
        self,
        cursor,
        *,
        job_id: str,
        project_id: str,
        worker_id: str,
        lease_token: str,
        stage: str = PipelineStage.ROI_REFINEMENT.value,
    ) -> None:
        """Fence refined metadata publication at the transaction boundary.

        Payload uploads intentionally happen before this check. They are
        content-addressed and may be reconciled if a lease is lost, while this
        check ensures a stale worker cannot commit scientific metadata or its
        queue projection. The row lock serializes a concurrent pause, cancel,
        or lease reclaim with the publication decision.
        """
        cursor.execute(
            f"""WITH claimed_job AS MATERIALIZED (
                    SELECT id, lease_expires_at, control_reason
                    FROM {self.schema}.processing_jobs
                    WHERE id = %s
                      AND project_id = %s
                      AND stage = %s::{self.schema}.stage_name
                      AND worker_id = %s
                      AND lease_token = %s::uuid
                      AND status IN ('leased', 'working')
                    FOR NO KEY UPDATE
                )
                SELECT id
                FROM claimed_job
                WHERE lease_expires_at > clock_timestamp()
                  AND NOT starts_with(COALESCE(control_reason, ''), 'pause_requested:')
                  AND NOT starts_with(COALESCE(control_reason, ''), 'cancel_requested:')""",
            (job_id, project_id, stage, worker_id, lease_token),
        )
        if cursor.fetchone() is None:
            raise RefinementPublicationLeaseLost(
                f"Refinement publication lease lost for job {job_id}"
            )

    def _lock_refinement_queue_frames(self, cursor, frame_ids: Sequence[str]) -> None:
        """Serialize changes to candidate coverage for each affected frame."""
        if frame_ids:
            cursor.execute(
                f"SELECT id FROM {self.schema}.frames WHERE id = ANY(%s::uuid[]) ORDER BY id FOR NO KEY UPDATE",
                (sorted(set(str(frame_id) for frame_id in frame_ids)),),
            )
            cursor.fetchall()

    def _refresh_refinement_queue_frames(self, cursor, frame_ids: Sequence[str]) -> None:
        """Recompute queue coverage under frame locks in the caller's transaction."""
        if not frame_ids:
            return
        ids = sorted(set(str(frame_id) for frame_id in frame_ids))
        cursor.execute(
            f"""INSERT INTO {self.schema}.frame_processing_status
                (project_id, frame_id, asset_id, run_id, frame_index, collections)
                SELECT assets.project_id, frames.id, frames.asset_id, frames.run_id,
                       frames.frame_index, assets.collections
                FROM {self.schema}.frames frames
                JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                WHERE frames.id = ANY(%s::uuid[])
                ON CONFLICT (project_id, frame_id) DO NOTHING""", (ids,),
        )
        cursor.execute(
            f"""UPDATE {self.schema}.frame_processing_status status
                SET refinement_queue_candidate_count = counts.candidates,
                    refinement_queue_refined_candidate_count = counts.refined,
                    updated_at = NOW()
                FROM (
                    SELECT frames.id,
                        COUNT(detections.id)::integer AS candidates,
                        COUNT(detections.id) FILTER (WHERE EXISTS (
                            SELECT 1 FROM {self.schema}.detections_refined refined
                            WHERE refined.candidate_detection_id = detections.id
                        ))::integer AS refined
                    FROM {self.schema}.frames frames
                    LEFT JOIN {self.schema}.detection_candidate detections
                        ON detections.frame_id = frames.id AND detections.roi_payload_ref IS NOT NULL
                    WHERE frames.id = ANY(%s::uuid[])
                    GROUP BY frames.id
                ) counts
                WHERE status.frame_id = counts.id""", (ids,),
        )

    def replace_detections(self, run_id: str, asset_id: str, detections: Sequence[DetectionRecord]) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT id FROM {self.schema}.frames WHERE asset_id = %s ORDER BY id", (asset_id,))
                frame_ids = [str(row["id"]) for row in cursor.fetchall()]
                selected_frame_ids = set(frame_ids)
                if any(str(detection.frame_id) not in selected_frame_ids for detection in detections):
                    raise ValueError("Detection frame does not belong to the selected asset.")
                self._lock_refinement_queue_frames(cursor, frame_ids)
                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.detection_candidate
                    WHERE frame_id IN (SELECT id FROM {self.schema}.frames WHERE asset_id = %s)
                    """,
                    (asset_id,),
                )
                inserted = self._insert_detection_rows(cursor, run_id, detections)
                self._refresh_refinement_queue_frames(cursor, frame_ids)
            connection.commit()
        return inserted

    def replace_frame_detections(
        self,
        run_id: str,
        frame_ids: Sequence[str],
        detections: Sequence[DetectionRecord],
        *,
        project_id: str | None = None,
        returning: Literal["full", "ids", "none"] = "full",
    ) -> list[dict[str, Any]]:
        resolved_frame_ids = [str(frame_id) for frame_id in frame_ids]
        if not resolved_frame_ids:
            return []
        selected_frame_ids = set(resolved_frame_ids)
        if any(str(detection.frame_id) not in selected_frame_ids for detection in detections):
            raise ValueError("Detection frame is not among the frames being replaced.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(
                    cursor,
                    project_id,
                    run_id=run_id,
                    frame_ids=resolved_frame_ids,
                )
                self._lock_refinement_queue_frames(cursor, resolved_frame_ids)
                cursor.execute(
                    f"""
                    DELETE FROM {self.schema}.detection_candidate
                    WHERE frame_id = ANY(%s)
                    """,
                    (resolved_frame_ids,),
                )
                inserted = self._insert_detection_rows(cursor, run_id, detections, returning=returning)
                self._refresh_refinement_queue_frames(cursor, resolved_frame_ids)
            connection.commit()
        return inserted

    def list_detections(
        self,
        asset_id: str | None = None,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        collection: str | None = None,
        frame_id: str | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        roi_index: int | None = None,
        min_bbox_x: int | None = None,
        max_bbox_x: int | None = None,
        min_bbox_y: int | None = None,
        max_bbox_y: int | None = None,
        min_bbox_w: int | None = None,
        max_bbox_w: int | None = None,
        min_bbox_h: int | None = None,
        max_bbox_h: int | None = None,
        min_area: float | None = None,
        max_area: float | None = None,
        min_perimeter: float | None = None,
        max_perimeter: float | None = None,
        roi_encoding: str | None = None,
        roi_format: str | None = None,
        mask_encoding: str | None = None,
        mask_format: str | None = None,
        has_roi_payload: bool | None = None,
        refinement_state: str | None = None,
        telemetry_filters: Sequence[Mapping[str, Any]] | None = None,
        sort_by: str = "asset_frame",
        sort_dir: str = "desc",
        limit: int | None = 100,
        offset: int = 0,
        include_payload: bool = True,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        if asset_id:
            clauses.append("frames.asset_id = %s")
            params.append(asset_id)
        if run_id:
            clauses.append("detections.run_id = %s")
            params.append(run_id)
        if collection:
            clauses.append("%s = ANY(assets.collections)")
            params.append(collection)
        if frame_id:
            clauses.append("detections.frame_id = %s")
            params.append(frame_id)
        if start_frame is not None:
            clauses.append("frames.frame_index >= %s")
            params.append(start_frame)
        if end_frame is not None:
            clauses.append("frames.frame_index <= %s")
            params.append(end_frame)
        if roi_index is not None:
            clauses.append("detections.roi_index = %s")
            params.append(roi_index)

        telemetry_clauses, telemetry_params = self._telemetry_filter_clauses(
            telemetry_filters,
            timestamp_sql="frames.captured_at",
            run_sql="detections.run_id",
            project_sql="assets.project_id",
        )
        clauses.extend(telemetry_clauses)
        params.extend(telemetry_params)

        range_filters = [
            ("detections.bbox_x", ">=", min_bbox_x),
            ("detections.bbox_x", "<=", max_bbox_x),
            ("detections.bbox_y", ">=", min_bbox_y),
            ("detections.bbox_y", "<=", max_bbox_y),
            ("detections.bbox_w", ">=", min_bbox_w),
            ("detections.bbox_w", "<=", max_bbox_w),
            ("detections.bbox_h", ">=", min_bbox_h),
            ("detections.bbox_h", "<=", max_bbox_h),
            ("(detections.bbox_w::double precision * detections.bbox_h)", ">=", min_area),
            ("(detections.bbox_w::double precision * detections.bbox_h)", "<=", max_area),
            ("detections.perimeter", ">=", min_perimeter),
            ("detections.perimeter", "<=", max_perimeter),
        ]
        for column, operator, value in range_filters:
            if value is not None:
                clauses.append(f"{column} {operator} %s")
                params.append(value)

        exact_filters = [
            ("detections.roi_encoding", roi_encoding),
            ("detections.roi_format", roi_format),
            ("detections.mask_encoding", mask_encoding),
            ("detections.mask_format", mask_format),
        ]
        for column, value in exact_filters:
            if value:
                clauses.append(f"{column} = %s")
                params.append(value)

        if has_roi_payload is True:
            clauses.append("detections.roi_payload_ref IS NOT NULL AND detections.roi_payload_bytes > 0")
        elif has_roi_payload is False:
            clauses.append("(detections.roi_payload_ref IS NULL OR detections.roi_payload_bytes = 0)")

        normalized_refinement_state = str(refinement_state or "").replace("_", "-").lower()
        if normalized_refinement_state in {"refined", "has-refinement", "has-refined"}:
            clauses.append(
                f"""
                EXISTS (
                    SELECT 1
                    FROM {self.schema}.detections_refined refined
                    WHERE refined.candidate_detection_id = detections.id
                )
                """
            )
        elif normalized_refinement_state in {"unrefined", "needs-refinement", "needs-refined", "none"}:
            clauses.append(
                f"""
                NOT EXISTS (
                    SELECT 1
                    FROM {self.schema}.detections_refined refined
                    WHERE refined.candidate_detection_id = detections.id
                )
                """
            )
        refinement_join = f"""
                    LEFT JOIN LATERAL (
                        SELECT refined.id, refined.refinement_method
                        FROM {self.schema}.detections_refined refined
                        WHERE refined.candidate_detection_id = detections.id
                        ORDER BY refined.created_at DESC, refined.id DESC
                        LIMIT 1
                    ) refined ON TRUE
        """

        direction = "ASC" if str(sort_dir).lower() == "asc" else "DESC"
        sort_key = str(sort_by or "asset_frame").lower()
        # Bbox dimensions are NOT NULL. Leave area null ordering implicit so
        # the same expression index supports forward and backward scans.
        order_by_options = {
            "area": f"(detections.bbox_w::double precision * detections.bbox_h) {direction}, frames.frame_index DESC, detections.roi_index ASC",
            "byte_size": f"detections.roi_payload_bytes {direction} NULLS LAST, frames.frame_index DESC, detections.roi_index ASC",
            "id": f"detections.id {direction}",
            "asset_frame": f"assets.filename {direction} NULLS LAST, frames.frame_index {direction}, detections.roi_index {direction}",
            "random": "random()",
        }
        order_by = order_by_options.get(sort_key, order_by_options["asset_frame"])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = "LIMIT %s" if limit is not None else ""
        offset_sql = "OFFSET %s" if offset else ""
        if limit is not None:
            params.append(limit)
        if offset:
            params.append(max(0, int(offset)))

        detection_columns = "detections.*" if include_payload else """
            detections.id, detections.run_id, detections.frame_id, detections.roi_index,
            detections.bbox_x, detections.bbox_y, detections.bbox_w, detections.bbox_h,
            detections.crop_bbox_x, detections.crop_bbox_y, detections.crop_bbox_w, detections.crop_bbox_h,
            detections.area, detections.perimeter, detections.major_axis_length, detections.minor_axis_length,
            detections.centroid_x, detections.centroid_y, detections.major_axis_center_x, detections.major_axis_center_y,
            detections.major_axis_orientation_degrees, detections.major_axis_direction_degrees,
            detections.min_gray_value, detections.mean_gray_value,
            detections.roi_payload_ref, detections.mask_payload_ref, detections.roi_payload_bytes, detections.mask_payload_bytes,
            detections.roi_encoding, detections.roi_format, detections.roi_dtype, detections.roi_shape,
            detections.mask_encoding, detections.mask_format, detections.mask_dtype, detections.mask_shape,
            detections.metadata, detections.created_at
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        {detection_columns},
                        frames.asset_id,
                        frames.frame_index,
                        frames.captured_at AS captured_at,
                        assets.filename AS asset_filename,
                        refined.id AS refined_detection_id,
                        refined.refinement_method AS refined_detection_method
                    FROM {self.schema}.detection_candidate detections
                    JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    {refinement_join}
                    {where}
                    ORDER BY {order_by}
                    {limit_sql}
                    {offset_sql}
                    """,
                    tuple(params),
                )
                rows = cursor.fetchall()
        return self._hydrate_detection_rows(rows) if include_payload else rows

    def _telemetry_filter_clauses(
        self,
        telemetry_filters: Sequence[Any] | None,
        *,
        timestamp_sql: str,
        run_sql: str,
        project_sql: str,
    ) -> tuple[list[str], list[Any]]:
        """Build correlated range predicates using configured telemetry lookup rules."""
        clauses: list[str] = []
        params: list[Any] = []
        for index, telemetry_filter in enumerate(telemetry_filters or ()):
            if isinstance(telemetry_filter, Mapping):
                parameter_key = str(
                    telemetry_filter.get("parameter_key")
                    or telemetry_filter.get("parameter")
                    or ""
                )
                min_value = telemetry_filter.get("min_value", telemetry_filter.get("min"))
                max_value = telemetry_filter.get("max_value", telemetry_filter.get("max"))
            else:
                parameter_key = str(getattr(telemetry_filter, "parameter_key", ""))
                min_value = getattr(telemetry_filter, "min_value", None)
                max_value = getattr(telemetry_filter, "max_value", None)
            stream_alias = f"telemetry_stream_{index}"
            previous_alias = f"telemetry_previous_{index}"
            next_alias = f"telemetry_next_{index}"
            value_alias = f"telemetry_value_{index}"
            resolved_value = f"{value_alias}.value"
            clauses.append(
                f"""
                EXISTS (
                    SELECT 1
                    FROM (
                        SELECT streams.id, streams.interpolation, streams.max_gap, streams.metadata
                        FROM {self.schema}.telemetry_streams streams
                        JOIN {self.schema}.telemetry_parameters parameters
                          ON parameters.id = streams.parameter_id
                        WHERE streams.project_id = {project_sql}
                          AND streams.run_id = {run_sql}
                          AND parameters.parameter_key = %s
                        ORDER BY streams.is_default DESC, streams.priority ASC, streams.id ASC
                        LIMIT 1
                    ) {stream_alias}
                    LEFT JOIN LATERAL (
                        SELECT observations.observed_at, observations.value
                        FROM {self.schema}.telemetry_observations observations
                        WHERE observations.stream_id = {stream_alias}.id
                          AND observations.observed_at <= {timestamp_sql}
                          AND NOT COALESCE(
                              {stream_alias}.metadata->'excluded_qc_flags'
                              @> to_jsonb(observations.qc_flag), false
                          )
                        ORDER BY observations.observed_at DESC
                        LIMIT 1
                    ) {previous_alias} ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT observations.observed_at, observations.value
                        FROM {self.schema}.telemetry_observations observations
                        WHERE observations.stream_id = {stream_alias}.id
                          AND observations.observed_at > {timestamp_sql}
                          AND NOT COALESCE(
                              {stream_alias}.metadata->'excluded_qc_flags'
                              @> to_jsonb(observations.qc_flag), false
                          )
                        ORDER BY observations.observed_at ASC
                        LIMIT 1
                    ) {next_alias} ON TRUE
                    CROSS JOIN LATERAL (
                        SELECT CASE
                            WHEN {timestamp_sql} IS NULL THEN NULL
                            WHEN {previous_alias}.observed_at = {timestamp_sql}
                                THEN {previous_alias}.value
                            WHEN {stream_alias}.interpolation = 'none'
                                THEN NULL
                            WHEN {stream_alias}.interpolation = 'previous'
                                AND {previous_alias}.observed_at IS NOT NULL
                                AND ({stream_alias}.max_gap IS NULL OR {timestamp_sql} - {previous_alias}.observed_at <= {stream_alias}.max_gap)
                                THEN {previous_alias}.value
                            WHEN {stream_alias}.interpolation = 'nearest'
                                AND (
                                    {stream_alias}.max_gap IS NULL
                                    OR LEAST(
                                        COALESCE({timestamp_sql} - {previous_alias}.observed_at, interval '100000 years'),
                                        COALESCE({next_alias}.observed_at - {timestamp_sql}, interval '100000 years')
                                    ) <= {stream_alias}.max_gap
                                )
                                THEN CASE
                                    WHEN {previous_alias}.observed_at IS NULL THEN {next_alias}.value
                                    WHEN {next_alias}.observed_at IS NULL THEN {previous_alias}.value
                                    WHEN {timestamp_sql} - {previous_alias}.observed_at <= {next_alias}.observed_at - {timestamp_sql}
                                        THEN {previous_alias}.value
                                    ELSE {next_alias}.value
                                END
                            WHEN {stream_alias}.interpolation = 'linear'
                                AND {previous_alias}.observed_at IS NOT NULL
                                AND {next_alias}.observed_at IS NOT NULL
                                AND ({stream_alias}.max_gap IS NULL OR {next_alias}.observed_at - {previous_alias}.observed_at <= {stream_alias}.max_gap)
                                THEN {previous_alias}.value
                                    + EXTRACT(EPOCH FROM ({timestamp_sql} - {previous_alias}.observed_at))
                                    / NULLIF(EXTRACT(EPOCH FROM ({next_alias}.observed_at - {previous_alias}.observed_at)), 0)
                                    * ({next_alias}.value - {previous_alias}.value)
                            ELSE NULL
                        END AS value
                    ) {value_alias}
                    WHERE {resolved_value} IS NOT NULL
                      {f"AND {resolved_value} >= %s" if min_value is not None else ""}
                      {f"AND {resolved_value} <= %s" if max_value is not None else ""}
                )
                """
            )
            params.append(parameter_key)
            if min_value is not None:
                params.append(min_value)
            if max_value is not None:
                params.append(max_value)
        return clauses, params

    def get_detections(
        self,
        detection_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Load candidate detections in request order using one query and connection."""

        resolved_ids = [str(detection_id) for detection_id in detection_ids if detection_id]
        if not resolved_ids:
            return []
        unique_ids = list(dict.fromkeys(resolved_ids))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["detections.id = ANY(%s)"]
                params: list[Any] = [unique_ids]
                if project_id:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT
                        detections.*,
                        frames.asset_id,
                        frames.frame_index,
                        frames.captured_at AS captured_at,
                        assets.filename AS asset_filename,
                        refined.id AS refined_detection_id,
                        refined.refinement_method AS refined_detection_method
                    FROM {self.schema}.detection_candidate detections
                    JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    LEFT JOIN LATERAL (
                        SELECT refined.id, refined.refinement_method
                        FROM {self.schema}.detections_refined refined
                        WHERE refined.candidate_detection_id = detections.id
                        ORDER BY refined.created_at DESC, refined.id DESC
                        LIMIT 1
                    ) refined ON TRUE
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                rows_by_id = {str(row["id"]): row for row in cursor.fetchall()}
        return self._hydrate_detection_rows([rows_by_id[detection_id] for detection_id in resolved_ids if detection_id in rows_by_id])

    def get_frame_candidate_seed_records(
        self,
        frame_ids: Sequence[str],
        *,
        project_id: str | None = None,
        run_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Load candidate seed masks for identity-aware refinement without ROI payloads."""
        resolved_ids = list(dict.fromkeys(str(frame_id) for frame_id in frame_ids))
        if not resolved_ids:
            return []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["detections.frame_id = ANY(%s)", "detections.roi_payload_ref IS NOT NULL"]
                params: list[Any] = [resolved_ids]
                if project_id is not None:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                if run_ids is not None:
                    clauses.append("detections.run_id = ANY(%s)")
                    params.append(list(dict.fromkeys(str(run_id) for run_id in run_ids)))
                cursor.execute(
                    f"""
                    SELECT detections.id, detections.run_id, detections.frame_id,
                           detections.roi_index, detections.bbox_x, detections.bbox_y,
                           detections.bbox_w, detections.bbox_h,
                           detections.crop_bbox_x, detections.crop_bbox_y,
                           detections.crop_bbox_w, detections.crop_bbox_h,
                           detections.mask_payload_ref, detections.mask_encoding,
                           detections.mask_format, detections.mask_dtype,
                           detections.mask_shape,
                           detections.roi_payload_ref,
                           detections.roi_encoding, detections.roi_format,
                           detections.roi_dtype, detections.roi_shape
                    FROM {self.schema}.detection_candidate detections
                    JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY detections.frame_id, detections.roi_index, detections.id
                    """,
                    tuple(params),
                )
                rows = cursor.fetchall()
        for row in self._hydrate_detection_rows(rows):
            if row.get("mask_payload") is not None:
                row["roi_payload"] = None
        return rows

    def get_detection(self, detection_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        rows = self.get_detections([detection_id], project_id=project_id)
        return rows[0] if rows else None

    def get_refined_detection_for_candidate(
        self,
        detection_id: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["refined.candidate_detection_id = %s"]
                params: list[Any] = [detection_id]
                if project_id:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT
                        refined.*,
                        refined.candidate_detection_id,
                        frames.asset_id,
                        frames.frame_index,
                        frames.captured_at AS captured_at,
                        assets.filename AS asset_filename
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY refined.created_at DESC, refined.id DESC
                    LIMIT 1
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
                return self._hydrate_detection_rows([row], cursor=cursor)[0] if row else None

    def get_refined_detection(
        self,
        refined_detection_id: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["refined.id = %s"]
                params: list[Any] = [refined_detection_id]
                if project_id:
                    clauses.append("assets.project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"""
                    SELECT
                        refined.*,
                        refined.candidate_detection_id,
                        frames.asset_id,
                        frames.frame_index,
                        frames.captured_at AS captured_at,
                        assets.filename AS asset_filename
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
                return self._hydrate_detection_rows([row], cursor=cursor)[0] if row else None

    def list_refined_detections(
        self, frame_id: str, *, project_id: str | None = None,
        limit: int = 500, offset: int = 0, include_payload: bool = True,
    ) -> list[dict[str, Any]]:
        """List persisted refined identities, including every split child."""
        clauses = ["refined.frame_id = %s"]
        params: list[Any] = [frame_id]
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        params.extend([limit, offset])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    SELECT refined.id, refined.run_id, refined.frame_id, refined.roi_index,
                           refined.candidate_detection_id, refined.refinement_method,
                           refined.bbox_x, refined.bbox_y, refined.bbox_w, refined.bbox_h,
                           refined.crop_bbox_x, refined.crop_bbox_y, refined.crop_bbox_w, refined.crop_bbox_h,
                           refined.area, refined.perimeter, refined.metadata,
                           refined.roi_encoding, refined.roi_format, refined.roi_shape, refined.roi_dtype,
                           refined.mask_encoding, refined.mask_format, refined.mask_shape, refined.mask_dtype,
                           refined.roi_payload_ref, refined.mask_payload_ref,
                           refined.roi_payload_bytes, refined.mask_payload_bytes,
                           CASE WHEN refined.metadata->'roi_measurements'->>'version' = '1'
                                     AND refined.metadata->'roi_measurements'->>'area_method' = 'opencv_external_contours'
                                THEN NULL ELSE refined.mask_payload_ref END AS mask_payload_ref,
                           frames.asset_id, frames.frame_index,
                           frames.captured_at, assets.filename AS asset_filename
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY refined.roi_index ASC, refined.id ASC
                    LIMIT %s OFFSET %s
                """, tuple(params))
                rows = cursor.fetchall()
        if include_payload:
            for row in self._hydrate_detection_rows(rows, include_roi=False):
                row.setdefault("mask_payload", None)
        return rows

    def list_detection_records(self, asset_id: str) -> list[DetectionRecord]:
        return [DetectionRecord.from_row(row) for row in self.list_detections(asset_id)]

    def list_refined_detections_for_continuity(
        self, asset_id: str, *, project_id: str, start_frame: int | None = None, end_frame: int | None = None,
        scan_axis: str | None = None,
    ) -> list[dict[str, Any]]:
        if scan_axis is not None and scan_axis not in {"x", "y"}:
            raise ValueError("scan_axis must be 'x' or 'y'.")
        clauses = ["frames.asset_id = %s", "assets.project_id = %s"]
        params: list[Any] = [asset_id, project_id]
        if scan_axis == "y":
            clauses.append("(refined.bbox_y = 0 OR refined.bbox_y + refined.bbox_h = frames.height)")
        elif scan_axis == "x":
            clauses.append("(refined.bbox_x = 0 OR refined.bbox_x + refined.bbox_w = frames.width)")
        if start_frame is not None:
            clauses.append("frames.frame_index >= %s")
            params.append(start_frame)
        if end_frame is not None:
            clauses.append("frames.frame_index <= %s")
            params.append(end_frame)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    SELECT refined.id, refined.frame_id, refined.roi_index,
                           refined.bbox_x, refined.bbox_y, refined.bbox_w, refined.bbox_h,
                           jsonb_build_object(
                               'dominant_edge_angle_degrees', refined.metadata->'dominant_edge_angle_degrees',
                               'edge_strength', refined.metadata->'edge_strength'
                           ) AS metadata, frames.asset_id, frames.frame_index,
                           frames.width AS frame_width, frames.height AS frame_height
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY frames.frame_index ASC, refined.roi_index ASC, refined.id ASC
                """, tuple(params))
                # Continuity operates on persisted foreground geometry and
                # refinement metadata.  Do not hydrate ROI or mask payloads
                # while this read holds a database connection.
                return cursor.fetchall()

    def record_roi_continuity(
        self, *, project_id: str, asset_id: str, run_id: str | None, job_id: str | None,
        method: str, parameters: Mapping[str, Any], assemblies: Sequence[Mapping[str, Any]],
        decisions: Sequence[Mapping[str, Any]], metadata: Mapping[str, Any] | None = None,
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        if worker_id is not None and job_id is None:
            raise ValueError("Fenced continuity publication requires job_id.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                self._ensure_project_scope(cursor, project_id, asset_id=asset_id)
                if worker_id is not None and lease_token is not None:
                    # Continuity has no payload I/O. Acquire the fence before
                    # rows reference the job so cancellation cannot race this
                    # audit publication.
                    self._assert_refinement_publication_claim(
                        cursor,
                        job_id=str(job_id),
                        project_id=project_id,
                        worker_id=worker_id,
                        lease_token=lease_token,
                    )
                if job_id is not None:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));",
                        (f"roi-continuity:{job_id}:{asset_id}:{method}",),
                    )
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.roi_continuity_runs
                            WHERE project_id = %s AND job_id = %s AND asset_id = %s AND method = %s
                            ORDER BY created_at DESC, id DESC LIMIT 1 FOR UPDATE""",
                        (project_id, job_id, asset_id, method),
                    )
                    existing = cursor.fetchone()
                    if existing is not None:
                        return existing
                cursor.execute(f"""INSERT INTO {self.schema}.roi_continuity_runs
                    (project_id, job_id, run_id, asset_id, method, parameters, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb) RETURNING *""", (
                    project_id, job_id, run_id, asset_id, method, json.dumps(json_ready(parameters)),
                    json.dumps(json_ready(metadata or {}))))
                continuity_run = cursor.fetchone()
                assembly_ids: dict[str, str] = {}
                for assembly in assemblies:
                    cursor.execute(f"""INSERT INTO {self.schema}.roi_continuity_assemblies
                        (continuity_run_id, assembly_key, metadata) VALUES (%s, %s, %s::jsonb) RETURNING id""", (
                        continuity_run["id"], assembly["assembly_id"], json.dumps(json_ready(assembly))))
                    assembly_ids[str(assembly["assembly_id"])] = str(cursor.fetchone()["id"])
                pair_assemblies = {
                    tuple(str(segment_id) for segment_id in pair): assembly["assembly_id"]
                    for assembly in assemblies
                    for pair in assembly.get("link_pairs", [])
                }
                selected_links = [decision for decision in decisions if decision.get("accepted")]
                if selected_links:
                    link_rows = []
                    for decision in selected_links:
                        pair = (
                            str(decision["source_segment_id"]),
                            str(decision["target_segment_id"]),
                        )
                        link_rows.append((
                            continuity_run["id"],
                            assembly_ids.get(str(pair_assemblies.get(pair))),
                            *pair,
                            decision["score"],
                            True,
                            None,
                            "{}",
                        ))
                    cursor.executemany(f"""INSERT INTO {self.schema}.roi_continuity_links
                        (continuity_run_id, assembly_id, source_refined_detection_id, target_refined_detection_id,
                         score, accepted, reason, features) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)""", link_rows)
            connection.commit()
        return continuity_run

    def list_asset_detection_stats(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        collection: str | None = None,
        kind: str | None = None,
        filename: str | None = None,
        min_detection_count: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        if run_id:
            clauses.append("assets.run_id = %s")
            params.append(run_id)
        if collection:
            clauses.append("%s = ANY(assets.collections)")
            params.append(collection)
        if kind:
            clauses.append("assets.kind = %s")
            params.append(kind)
        if filename:
            clauses.append("assets.filename ILIKE %s")
            params.append(f"%{filename}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        having = "HAVING COUNT(detections.id) >= %s" if min_detection_count is not None else ""
        aggregate_params = tuple(params + ([] if min_detection_count is None else [min_detection_count]))

        query = f"""
            WITH asset_detection_counts AS (
                SELECT
                    assets.id AS asset_id,
                    assets.run_id,
                    assets.filename,
                    assets.kind,
                    assets.collections,
                    COUNT(DISTINCT frames.id) AS frame_count,
                    COUNT(detections.id) AS detection_count
                FROM {self.schema}.raw_assets assets
                LEFT JOIN {self.schema}.frames frames ON frames.asset_id = assets.id
                LEFT JOIN {self.schema}.detection_candidate detections ON detections.frame_id = frames.id
                {where}
                GROUP BY assets.id, assets.run_id, assets.filename, assets.kind, assets.collections
                {having}
            )
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    query
                    + """
                    SELECT
                        COUNT(*) AS total_asset_count,
                        COUNT(*) FILTER (WHERE detection_count > 0) AS identified_asset_count,
                        COALESCE(SUM(detection_count), 0) AS total_detection_count
                    FROM asset_detection_counts
                    """,
                    aggregate_params,
                )
                summary = cursor.fetchone()
                cursor.execute(
                    query
                    + """
                    SELECT *
                    FROM asset_detection_counts
                    ORDER BY detection_count DESC, filename ASC
                    LIMIT %s OFFSET %s
                    """,
                    aggregate_params + (limit, max(0, int(offset))),
                )
                assets = cursor.fetchall()

        return {
            "summary": {
                "total_asset_count": summary["total_asset_count"],
                "identified_asset_count": summary["identified_asset_count"],
                "total_detection_count": summary["total_detection_count"],
            },
            "assets": assets,
        }

    def list_asset_processing_state(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        collection: str | None = None,
        kind: str | None = None,
        filename: str | None = None,
        preprocessing_state: str | None = None,
        detection_state: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        if run_id:
            clauses.append("assets.run_id = %s")
            params.append(run_id)
        if collection:
            clauses.append("%s = ANY(assets.collections)")
            params.append(collection)
        if kind:
            clauses.append("assets.kind = %s")
            params.append(kind)
        if filename:
            clauses.append("assets.filename ILIKE %s")
            params.append(f"%{filename}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        state_clauses = []
        if preprocessing_state in {"has-preprocessed", "has_preprocessed"}:
            state_clauses.append("preprocessed_frame_count > 0")
        elif preprocessing_state in {"needs-preprocessed", "needs_preprocessed", "none"}:
            state_clauses.append("preprocessed_frame_count = 0")
        elif preprocessing_state in {"fully-preprocessed", "fully_preprocessed", "complete"}:
            state_clauses.append("frame_count > 0 AND preprocessed_frame_count = frame_count")
        elif preprocessing_state in {"partially-preprocessed", "partially_preprocessed", "partial"}:
            state_clauses.append("preprocessed_frame_count > 0 AND preprocessed_frame_count < frame_count")

        if detection_state in {"has-detections", "has_detections"}:
            state_clauses.append("detection_count > 0")
        elif detection_state in {"needs-detections", "needs_detections", "none"}:
            state_clauses.append("detection_count = 0")
        elif detection_state in {"fully-detected", "fully_detected", "complete"}:
            state_clauses.append("frame_count > 0 AND detected_frame_count = frame_count")
        elif detection_state in {"partially-detected", "partially_detected", "partial"}:
            state_clauses.append("detected_frame_count > 0 AND detected_frame_count < frame_count")
        state_where = f"WHERE {' AND '.join(state_clauses)}" if state_clauses else ""

        query = f"""
            WITH asset_processing_counts AS (
                SELECT
                    assets.id AS asset_id,
                    assets.run_id,
                    assets.filename,
                    assets.kind,
                    assets.collections,
                    COUNT(DISTINCT frames.id) AS frame_count,
                    COUNT(DISTINCT frames.id) FILTER (
                        WHERE frames.preprocessed_payload_ref IS NOT NULL
                           OR frames.preprocessed_kvstore_hash IS NOT NULL
                    ) AS preprocessed_frame_count,
                    COUNT(DISTINCT frames.id) FILTER (
                        WHERE detections.id IS NOT NULL
                    ) AS detected_frame_count,
                    COUNT(detections.id) AS detection_count
                FROM {self.schema}.raw_assets assets
                LEFT JOIN {self.schema}.frames frames ON frames.asset_id = assets.id
                LEFT JOIN {self.schema}.detection_candidate detections ON detections.frame_id = frames.id
                {where}
                GROUP BY assets.id, assets.run_id, assets.filename, assets.kind, assets.collections
            ),
            asset_processing_state AS (
                SELECT
                    *,
                    CASE
                        WHEN frame_count > 0 AND preprocessed_frame_count = frame_count THEN 'fully-preprocessed'
                        WHEN preprocessed_frame_count > 0 THEN 'partially-preprocessed'
                        ELSE 'needs-preprocessed'
                    END AS preprocessing_state,
                    CASE
                        WHEN frame_count > 0 AND detected_frame_count = frame_count THEN 'fully-detected'
                        WHEN detection_count > 0 THEN 'partially-detected'
                        ELSE 'needs-detections'
                    END AS detection_state
                FROM asset_processing_counts
            )
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    query
                    + f"""
                    SELECT
                        COUNT(*) AS total_asset_count,
                        COALESCE(SUM(frame_count), 0) AS total_frame_count,
                        COALESCE(SUM(preprocessed_frame_count), 0) AS total_preprocessed_frame_count,
                        COALESCE(SUM(detected_frame_count), 0) AS total_detected_frame_count,
                        COALESCE(SUM(detection_count), 0) AS total_detection_count
                    FROM asset_processing_state
                    {state_where}
                    """,
                    tuple(params),
                )
                summary = cursor.fetchone()
                cursor.execute(
                    query
                    + f"""
                    SELECT *
                    FROM asset_processing_state
                    {state_where}
                    ORDER BY filename ASC NULLS LAST, asset_id ASC
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params + [limit, max(0, int(offset))]),
                )
                assets = cursor.fetchall()

        return {
            "summary": {
                "total_asset_count": summary["total_asset_count"],
                "total_frame_count": summary["total_frame_count"],
                "total_preprocessed_frame_count": summary["total_preprocessed_frame_count"],
                "total_detected_frame_count": summary["total_detected_frame_count"],
                "total_detection_count": summary["total_detection_count"],
            },
            "assets": assets,
        }

    def list_frame_processing_state(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        collection: str | None = None,
        kind: str | None = None,
        filename: str | None = None,
        preprocessing_state: str | None = None,
        detection_state: str | None = None,
        refinement_state: str | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        sort_by: str = "asset_frame",
        sort_dir: str = "asc",
        limit: int = 1000,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("assets.project_id = %s")
            params.append(project_id)
        if run_id:
            clauses.append("assets.run_id = %s")
            params.append(run_id)
        if asset_id:
            clauses.append("assets.id = %s")
            params.append(asset_id)
        if collection:
            clauses.append("%s = ANY(assets.collections)")
            params.append(collection)
        if kind:
            clauses.append("assets.kind = %s")
            params.append(kind)
        if filename:
            clauses.append("assets.filename ILIKE %s")
            params.append(f"%{filename}%")
        if start_frame is not None:
            clauses.append("frames.frame_index >= %s")
            params.append(start_frame)
        if end_frame is not None:
            clauses.append("frames.frame_index <= %s")
            params.append(end_frame)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        state_clauses = []
        if preprocessing_state in {"has-preprocessed", "has_preprocessed"}:
            state_clauses.append("has_preprocessed_payload")
        elif preprocessing_state in {"needs-preprocessed", "needs_preprocessed", "none"}:
            state_clauses.append("NOT has_preprocessed_payload")
        elif preprocessing_state in {"fully-preprocessed", "fully_preprocessed", "complete"}:
            state_clauses.append("has_preprocessed_payload")
        elif preprocessing_state in {"partially-preprocessed", "partially_preprocessed", "partial"}:
            state_clauses.append("FALSE")

        if detection_state in {"has-detections", "has_detections"}:
            state_clauses.append("detection_count > 0")
        elif detection_state in {"needs-detections", "needs_detections", "none"}:
            state_clauses.append("detection_count = 0")
        elif detection_state in {"fully-detected", "fully_detected", "complete"}:
            state_clauses.append("detection_count > 0")
        elif detection_state in {"partially-detected", "partially_detected", "partial"}:
            state_clauses.append("FALSE")
        if refinement_state in {"has-refinement", "has_refinement", "refined"}:
            state_clauses.append("refined_candidate_detection_count > 0")
        elif refinement_state in {"needs-refinement", "needs_refinement", "unrefined", "none"}:
            state_clauses.append("unrefined_detection_count > 0")
        elif refinement_state in {"fully-refined", "fully_refined", "complete"}:
            state_clauses.append("detection_count > 0 AND unrefined_detection_count = 0")
        elif refinement_state in {"partially-refined", "partially_refined", "partial"}:
            state_clauses.append("refined_candidate_detection_count > 0 AND unrefined_detection_count > 0")
        elif refinement_state in {"no-detections", "no_detections"}:
            state_clauses.append("detection_count = 0")
        state_where = f"WHERE {' AND '.join(state_clauses)}" if state_clauses else ""
        sort_key = str(sort_by or "asset_frame").lower()
        direction = "DESC" if str(sort_dir or "asc").lower() == "desc" else "ASC"
        order_by_options = {
            "asset_frame": f"asset_filename {direction} NULLS LAST, asset_id {direction}, frame_index {direction}",
            "frame": f"frame_index {direction}, asset_filename ASC NULLS LAST, asset_id ASC",
            "captured_at": f"captured_at {direction} NULLS LAST, asset_filename ASC NULLS LAST, frame_index ASC",
            "filename": f"asset_filename {direction} NULLS LAST, frame_index ASC",
            "roi_count": f"detection_count {direction}, asset_filename ASC NULLS LAST, frame_index ASC",
            "refined_count": f"refined_detection_count {direction}, asset_filename ASC NULLS LAST, frame_index ASC",
        }
        order_by = order_by_options.get(sort_key, order_by_options["asset_frame"])

        query = f"""
            WITH frame_processing_counts AS (
                SELECT
                    frames.id AS frame_id,
                    frames.run_id,
                    frames.asset_id,
                    frames.frame_index,
                    frames.captured_at,
                    assets.filename AS asset_filename,
                    assets.kind,
                    assets.collections,
                    (
                        frames.preprocessed_payload_ref IS NOT NULL
                        OR frames.preprocessed_kvstore_hash IS NOT NULL
                    ) AS has_preprocessed_payload,
                    COUNT(DISTINCT detections.id) AS detection_count,
                    COUNT(DISTINCT detections.id) FILTER (
                        WHERE refined.candidate_detection_id IS NOT NULL
                    ) AS refined_candidate_detection_count,
                    COUNT(refined.id) AS refined_detection_count
                FROM {self.schema}.frames frames
                JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                LEFT JOIN {self.schema}.detection_candidate detections ON detections.frame_id = frames.id
                LEFT JOIN {self.schema}.detections_refined refined ON refined.candidate_detection_id = detections.id
                {where}
                GROUP BY
                    frames.id,
                    frames.run_id,
                    frames.asset_id,
                    frames.frame_index,
                    frames.captured_at,
                    assets.filename,
                    assets.kind,
                    assets.collections,
                    frames.preprocessed_payload_ref,
                    frames.preprocessed_kvstore_hash
            ),
            frame_processing_state AS (
                SELECT
                    *,
                    CASE
                        WHEN has_preprocessed_payload THEN 'fully-preprocessed'
                        ELSE 'needs-preprocessed'
                    END AS preprocessing_state,
                    CASE
                        WHEN detection_count > 0 THEN 'fully-detected'
                        ELSE 'needs-detections'
                    END AS detection_state,
                    GREATEST(detection_count - refined_candidate_detection_count, 0) AS unrefined_detection_count,
                    CASE
                        WHEN detection_count = 0 THEN 'no-detections'
                        WHEN refined_candidate_detection_count = 0 THEN 'needs-refinement'
                        WHEN refined_candidate_detection_count >= detection_count THEN 'fully-refined'
                        ELSE 'partially-refined'
                    END AS refinement_state
                FROM frame_processing_counts
            )
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    query
                    + f"""
                    SELECT
                        COUNT(*) AS total_frame_count,
                        COUNT(*) FILTER (WHERE has_preprocessed_payload) AS total_preprocessed_frame_count,
                        COUNT(*) FILTER (WHERE detection_count > 0) AS total_detected_frame_count,
                        COALESCE(SUM(detection_count), 0) AS total_detection_count,
                        COALESCE(SUM(refined_candidate_detection_count), 0) AS total_refined_candidate_detection_count,
                        COALESCE(SUM(unrefined_detection_count), 0) AS total_unrefined_detection_count,
                        COALESCE(SUM(refined_detection_count), 0) AS total_refined_detection_count
                    FROM frame_processing_state
                    {state_where}
                    """,
                    tuple(params),
                )
                summary = cursor.fetchone()
                cursor.execute(
                    query
                    + f"""
                    SELECT *
                    FROM frame_processing_state
                    {state_where}
                    ORDER BY {order_by}
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params + [limit, max(0, int(offset))]),
                )
                frames = cursor.fetchall()

        return {
            "summary": {
                "total_frame_count": summary["total_frame_count"],
                "total_preprocessed_frame_count": summary["total_preprocessed_frame_count"],
                "total_detected_frame_count": summary["total_detected_frame_count"],
                "total_detection_count": summary["total_detection_count"],
                "total_refined_candidate_detection_count": summary["total_refined_candidate_detection_count"],
                "total_unrefined_detection_count": summary["total_unrefined_detection_count"],
                "total_refined_detection_count": summary["total_refined_detection_count"],
            },
            "frames": frames,
        }

    @staticmethod
    def _normalize_frame_processing_status(status: str | JobStatus) -> str:
        value = status.value if isinstance(status, JobStatus) else status
        normalized = str(value).strip().lower()
        if normalized not in FRAME_PROCESSING_STATUSES:
            raise ValueError(
                f"frame processing status must be one of: {', '.join(sorted(FRAME_PROCESSING_STATUSES))}."
            )
        return normalized

    @staticmethod
    def _frame_status_next_cursor(rows: Sequence[dict[str, Any]], limit: int) -> str | None:
        if len(rows) < limit or not rows:
            return None
        last = rows[-1]
        return f"{last['asset_id']}|{last['frame_index']}|{last['frame_id']}"

    @staticmethod
    def _parse_frame_status_cursor(cursor: str | None) -> tuple[str, int, str] | None:
        if not cursor:
            return None
        parts = str(cursor).split("|")
        if len(parts) != 3:
            raise ValueError("cursor must have the form asset_id|frame_index|frame_id.")
        try:
            frame_index = int(parts[1])
        except ValueError as exc:
            raise ValueError("cursor frame_index must be an integer.") from exc
        return parts[0], frame_index, parts[2]

    def _frame_status_filters(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_id: str | None = None,
        asset_ids: Sequence[str] | None = None,
        frame_ids: Sequence[str] | None = None,
        collection: str | None = None,
        collections: Sequence[str] | None = None,
        preprocessing_status: Sequence[str] | None = None,
        candidate_detection_status: Sequence[str] | None = None,
        roi_refinement_status: Sequence[str] | None = None,
        has_candidates: bool | None = None,
        has_refined_rois: bool | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        cursor: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        clauses = ["status.project_id = %s"]
        params: list[Any] = [project_id]
        if run_id:
            clauses.append("status.run_id = %s")
            params.append(run_id)
        if asset_id:
            clauses.append("status.asset_id = %s")
            params.append(asset_id)
        if asset_ids:
            clauses.append("status.asset_id = ANY(%s::uuid[])")
            params.append(list(dict.fromkeys(str(value) for value in asset_ids if value)))
        if frame_ids:
            clauses.append("status.frame_id = ANY(%s::uuid[])")
            params.append(list(dict.fromkeys(str(value) for value in frame_ids if value)))
        if collection:
            clauses.append("status.collections @> ARRAY[%s]::text[]")
            params.append(collection)
        if collections:
            clauses.append("status.collections && %s::text[]")
            params.append(list(dict.fromkeys(str(value) for value in collections if value)))
        for column, values in (
            ("preprocessing_status", preprocessing_status),
            ("candidate_detection_status", candidate_detection_status),
            ("roi_refinement_status", roi_refinement_status),
        ):
            normalized = [self._normalize_frame_processing_status(value) for value in (values or []) if value]
            if normalized:
                placeholders = ", ".join(["%s" for _ in normalized])
                clauses.append(f"status.{column} IN ({placeholders})")
                params.extend(normalized)
        if has_candidates is not None:
            clauses.append("status.candidate_detection_count > 0" if has_candidates else "status.candidate_detection_count = 0")
        if has_refined_rois is not None:
            clauses.append("status.refined_detection_count > 0" if has_refined_rois else "status.refined_detection_count = 0")
        if start_frame is not None:
            clauses.append("status.frame_index >= %s")
            params.append(start_frame)
        if end_frame is not None:
            clauses.append("status.frame_index <= %s")
            params.append(end_frame)
        parsed_cursor = self._parse_frame_status_cursor(cursor)
        if parsed_cursor is not None:
            cursor_asset_id, cursor_frame_index, cursor_frame_id = parsed_cursor
            clauses.append("(status.asset_id, status.frame_index, status.frame_id) > (%s::uuid, %s, %s::uuid)")
            params.extend([cursor_asset_id, cursor_frame_index, cursor_frame_id])
        return clauses, params

    @staticmethod
    def _frame_status_summary_columns() -> str:
        columns = [
            "COUNT(*)::bigint AS total_frame_count",
            "COUNT(*) FILTER (WHERE preprocessing_status = 'succeeded')::bigint AS preprocessing_succeeded_count",
            "COUNT(*) FILTER (WHERE candidate_detection_status = 'succeeded')::bigint AS candidate_detection_succeeded_count",
            "COUNT(*) FILTER (WHERE roi_refinement_status = 'succeeded')::bigint AS roi_refinement_succeeded_count",
            "COUNT(*) FILTER (WHERE candidate_detection_count > 0)::bigint AS frames_with_candidates_count",
            "COUNT(*) FILTER (WHERE refined_detection_count > 0)::bigint AS frames_with_refined_rois_count",
            "COALESCE(SUM(candidate_detection_count), 0)::bigint AS candidate_detection_count",
            "COALESCE(SUM(refined_detection_count), 0)::bigint AS refined_detection_count",
            "COALESCE(SUM(unrefined_candidate_count), 0)::bigint AS unrefined_candidate_count",
            "MAX(updated_at) AS updated_at",
        ]
        for stage in ("preprocessing", "candidate_detection", "roi_refinement"):
            for status in FRAME_PROCESSING_STATUS_VALUES:
                columns.append(
                    f"COUNT(*) FILTER (WHERE {stage}_status = '{status}')::bigint "
                    f"AS {stage}_{status}_count"
                )
        return ",\n".join(columns)

    @staticmethod
    def _frame_status_summary_from_row(row: dict[str, Any] | None) -> dict[str, Any]:
        row = row or {}
        by_status: dict[str, dict[str, int]] = {}
        for stage in ("preprocessing", "candidate_detection", "roi_refinement"):
            counts = {
                status: int(row.get(f"{stage}_{status}_count") or 0)
                for status in FRAME_PROCESSING_STATUS_VALUES
            }
            by_status[stage] = {status: count for status, count in counts.items() if count > 0}
        return {
            "total_frame_count": row.get("total_frame_count", 0),
            "preprocessing_succeeded_count": row.get("preprocessing_succeeded_count", 0),
            "candidate_detection_succeeded_count": row.get("candidate_detection_succeeded_count", 0),
            "roi_refinement_succeeded_count": row.get("roi_refinement_succeeded_count", 0),
            "frames_with_candidates_count": row.get("frames_with_candidates_count", 0),
            "frames_with_refined_rois_count": row.get("frames_with_refined_rois_count", 0),
            "candidate_detection_count": row.get("candidate_detection_count", 0),
            "refined_detection_count": row.get("refined_detection_count", 0),
            "unrefined_candidate_count": row.get("unrefined_candidate_count", 0),
            "updated_at": row.get("updated_at"),
            "by_status": by_status,
        }

    def ensure_frame_status_rows(
        self,
        *,
        project_id: str,
        frame_ids: Sequence[str] | None = None,
        asset_id: str | None = None,
    ) -> int:
        resolved_project_id = self._required_project_id(project_id, "ensure_frame_status_rows")
        clauses = ["assets.project_id = %s"]
        params: list[Any] = [resolved_project_id]
        if frame_ids:
            clauses.append("frames.id = ANY(%s::uuid[])")
            params.append([str(frame_id) for frame_id in frame_ids])
        if asset_id:
            clauses.append("frames.asset_id = %s")
            params.append(asset_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.frame_processing_status
                        (project_id, frame_id, asset_id, run_id, frame_index, collections,
                         refinement_queue_candidate_count, refinement_queue_refined_candidate_count, updated_at)
                    SELECT
                        assets.project_id,
                        frames.id,
                        frames.asset_id,
                        frames.run_id,
                        frames.frame_index,
                        assets.collections,
                        CASE WHEN NOT EXISTS (SELECT 1 FROM {self.schema}.detection_candidate d WHERE d.frame_id = frames.id) THEN 0 END,
                        CASE WHEN NOT EXISTS (SELECT 1 FROM {self.schema}.detection_candidate d WHERE d.frame_id = frames.id) THEN 0 END,
                        NOW()
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE {' AND '.join(clauses)}
                    ON CONFLICT (project_id, frame_id) DO UPDATE SET
                        asset_id = EXCLUDED.asset_id,
                        run_id = EXCLUDED.run_id,
                        frame_index = EXCLUDED.frame_index,
                        collections = EXCLUDED.collections,
                        updated_at = NOW()
                    """,
                    tuple(params),
                )
                count = cursor.rowcount
            connection.commit()
        return int(count or 0)

    def upsert_frame_stage_status(
        self,
        *,
        project_id: str,
        frame_ids: Sequence[str],
        stage: str,
        status: str,
        job_id: str | None = None,
        candidate_detection_count: int | None = None,
        refined_detection_count: int | None = None,
        unrefined_candidate_count: int | None = None,
        completed_at: datetime | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> int:
        if not frame_ids:
            return 0
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        resolved_project_id = self._required_project_id(project_id, "upsert_frame_stage_status")
        normalized_status = self._normalize_frame_processing_status(status)
        stage_value = stage.value if isinstance(stage, PipelineStage) else str(stage)
        stage_map = {
            "preprocess_frames": ("preprocessing_status", "preprocessing_job_id", "preprocessing_completed_at"),
            "segment": ("candidate_detection_status", "candidate_detection_job_id", "candidate_detection_completed_at"),
            "roi_refinement": ("roi_refinement_status", "roi_refinement_job_id", "roi_refinement_completed_at"),
        }
        if stage_value not in stage_map:
            raise ValueError("stage must be one of: preprocess_frames, segment, roi_refinement.")
        if worker_id is not None and (job_id is None or stage_value != PipelineStage.ROI_REFINEMENT.value):
            raise ValueError("Fenced frame status updates require an ROI refinement job.")
        status_column, job_column, completed_column = stage_map[stage_value]
        self.ensure_frame_status_rows(project_id=resolved_project_id, frame_ids=frame_ids)
        completed_value = completed_at
        if completed_value is None and normalized_status == JobStatus.SUCCEEDED.value:
            completed_value = datetime.now(timezone.utc)
        extra_assignments: list[str] = []
        params: list[Any] = [normalized_status, job_id, completed_value]
        if stage_value == "segment" and candidate_detection_count is not None:
            extra_assignments.append("candidate_detection_count = %s")
            params.append(max(0, int(candidate_detection_count)))
        if stage_value == "roi_refinement":
            if refined_detection_count is not None:
                extra_assignments.append("refined_detection_count = %s")
                params.append(max(0, int(refined_detection_count)))
            if unrefined_candidate_count is not None:
                extra_assignments.append("unrefined_candidate_count = %s")
                params.append(max(0, int(unrefined_candidate_count)))
        params.extend([resolved_project_id, [str(frame_id) for frame_id in frame_ids]])
        extra_sql = ", " + ", ".join(extra_assignments) if extra_assignments else ""
        terminal_guard = ""
        if job_id is not None and normalized_status in {
            JobStatus.SUCCEEDED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value,
            JobStatus.DEAD_LETTERED.value,
        }:
            terminal_guard = f"""
                      AND NOT EXISTS (
                          SELECT 1 FROM {self.schema}.processing_jobs other_jobs
                          WHERE other_jobs.project_id = %s
                            AND other_jobs.stage = %s::{self.schema}.stage_name
                            AND other_jobs.id <> %s::uuid
                            AND other_jobs.status IN ('queued','leased','working','paused')
                            AND (
                                COALESCE(other_jobs.payload->'frame_ids', '[]'::jsonb) ? frame_status.frame_id::text
                                OR EXISTS (
                                    SELECT 1
                                    FROM jsonb_array_elements_text(
                                        COALESCE(other_jobs.payload->'detection_ids', '[]'::jsonb)
                                    ) detection_id
                                    JOIN {self.schema}.detection_candidate detection
                                      ON detection.id = detection_id.value::uuid
                                    WHERE detection.frame_id = frame_status.frame_id
                                )
                            )
                      )"""
            params.extend([resolved_project_id, stage_value, job_id])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if worker_id is not None and lease_token is not None:
                    cursor.execute(
                        f"""SELECT frame_id
                            FROM {self.schema}.frame_processing_status
                            WHERE project_id = %s AND frame_id = ANY(%s::uuid[])
                            ORDER BY frame_id
                            FOR NO KEY UPDATE""",
                        (resolved_project_id, [str(frame_id) for frame_id in frame_ids]),
                    )
                    cursor.fetchall()
                    self._assert_refinement_publication_claim(
                        cursor,
                        job_id=str(job_id),
                        project_id=resolved_project_id,
                        worker_id=worker_id,
                        lease_token=lease_token,
                    )
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.frame_processing_status AS frame_status
                    SET
                        {status_column} = %s,
                        {job_column} = %s,
                        {completed_column} = %s,
                        updated_at = NOW()
                        {extra_sql}
                    WHERE project_id = %s
                      AND frame_id = ANY(%s::uuid[])
                      {terminal_guard}
                    """,
                    tuple(params),
                )
                count = cursor.rowcount
            connection.commit()
        return int(count or 0)

    def refresh_frame_status_counts(
        self,
        *,
        project_id: str,
        frame_ids: Sequence[str] | None = None,
        asset_id: str | None = None,
    ) -> int:
        resolved_project_id = self._required_project_id(project_id, "refresh_frame_status_counts")
        clauses = ["assets.project_id = %s"]
        params: list[Any] = [resolved_project_id]
        if frame_ids:
            clauses.append("frames.id = ANY(%s::uuid[])")
            params.append([str(frame_id) for frame_id in frame_ids])
        if asset_id:
            clauses.append("frames.asset_id = %s")
            params.append(asset_id)
        self.ensure_frame_status_rows(project_id=resolved_project_id, frame_ids=frame_ids, asset_id=asset_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT COUNT(*) FROM (SELECT frames.id FROM {self.schema}.frames frames JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id WHERE {' AND '.join(clauses)} ORDER BY frames.id FOR NO KEY UPDATE OF frames) locked_frames",
                    tuple(params),
                )
                cursor.fetchone()
                cursor.execute(
                    f"""
                    WITH candidate_counts AS (
                        SELECT detections.frame_id, COUNT(*)::integer AS candidate_detection_count
                        FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE {' AND '.join(clauses)}
                        GROUP BY detections.frame_id
                    ),
                    refinement_queue_counts AS (
                        SELECT
                            detections.frame_id,
                            COUNT(DISTINCT detections.id)::integer AS candidate_count,
                            COUNT(DISTINCT refined.candidate_detection_id)::integer AS refined_candidate_count
                        FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        LEFT JOIN {self.schema}.detections_refined refined
                          ON refined.candidate_detection_id = detections.id
                        WHERE {' AND '.join(clauses)}
                          AND detections.roi_payload_ref IS NOT NULL
                        GROUP BY detections.frame_id
                    ),
                    refined_counts AS (
                        SELECT
                            refined.frame_id,
                            COUNT(*)::integer AS refined_detection_count,
                            COUNT(DISTINCT refined.candidate_detection_id)::integer AS refined_candidate_detection_count
                        FROM {self.schema}.detections_refined refined
                        JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE {' AND '.join(clauses)}
                        GROUP BY refined.frame_id
                    ),
                    selected_frames AS (
                        SELECT frames.id AS frame_id
                        FROM {self.schema}.frames frames
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE {' AND '.join(clauses)}
                    )
                    UPDATE {self.schema}.frame_processing_status status
                    SET
                        candidate_detection_count = COALESCE(candidate_counts.candidate_detection_count, 0),
                        refined_detection_count = COALESCE(refined_counts.refined_detection_count, 0),
                        unrefined_candidate_count = GREATEST(
                            COALESCE(candidate_counts.candidate_detection_count, 0)
                            - COALESCE(refined_counts.refined_candidate_detection_count, 0),
                            0
                        ),
                        refinement_queue_candidate_count = COALESCE(refinement_queue_counts.candidate_count, 0),
                        refinement_queue_refined_candidate_count = COALESCE(refinement_queue_counts.refined_candidate_count, 0),
                        updated_at = NOW()
                    FROM selected_frames
                    LEFT JOIN candidate_counts ON candidate_counts.frame_id = selected_frames.frame_id
                    LEFT JOIN refined_counts ON refined_counts.frame_id = selected_frames.frame_id
                    LEFT JOIN refinement_queue_counts ON refinement_queue_counts.frame_id = selected_frames.frame_id
                    WHERE status.project_id = %s
                      AND status.frame_id = selected_frames.frame_id
                    """,
                    tuple(params + params + params + params + [resolved_project_id]),
                )
                count = cursor.rowcount
            connection.commit()
        return int(count or 0)

    def rebuild_frame_status(
        self,
        *,
        project_id: str,
        asset_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "rebuild_frame_status")
        clauses = ["assets.project_id = %s"]
        params: list[Any] = [resolved_project_id]
        if asset_id:
            clauses.append("frames.asset_id = %s")
            params.append(asset_id)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT COUNT(*) FROM (SELECT frames.id FROM {self.schema}.frames frames JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id WHERE {' AND '.join(clauses)} ORDER BY frames.id FOR NO KEY UPDATE OF frames) locked_frames",
                    tuple(params),
                )
                cursor.fetchone()
                cursor.execute(
                    f"""
                    WITH candidate_counts AS (
                        SELECT detections.frame_id, COUNT(*)::integer AS candidate_detection_count
                        FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE {' AND '.join(clauses)}
                        GROUP BY detections.frame_id
                    ),
                    refined_counts AS (
                        SELECT
                            refined.frame_id,
                            COUNT(*)::integer AS refined_detection_count,
                            COUNT(DISTINCT refined.candidate_detection_id)::integer AS refined_candidate_detection_count
                        FROM {self.schema}.detections_refined refined
                        JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE {' AND '.join(clauses)}
                        GROUP BY refined.frame_id
                    ),
                    refinement_queue_counts AS (
                        SELECT detections.frame_id,
                               COUNT(DISTINCT detections.id)::integer AS candidate_count,
                               COUNT(DISTINCT refined.candidate_detection_id)::integer AS refined_candidate_count
                        FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        LEFT JOIN {self.schema}.detections_refined refined
                          ON refined.candidate_detection_id = detections.id
                        WHERE {' AND '.join(clauses)}
                          AND detections.roi_payload_ref IS NOT NULL
                        GROUP BY detections.frame_id
                    ),
                    source_rows AS (
                        SELECT
                            assets.project_id,
                            frames.id AS frame_id,
                            frames.asset_id,
                            frames.run_id,
                            frames.frame_index,
                            assets.collections,
                            CASE
                                WHEN frames.preprocessed_payload_ref IS NOT NULL
                                  OR frames.preprocessed_kvstore_hash IS NOT NULL
                                THEN 'succeeded'
                                ELSE COALESCE(existing.preprocessing_status, 'unknown')
                            END AS preprocessing_status,
                            CASE
                                WHEN COALESCE(candidate_counts.candidate_detection_count, 0) > 0
                                THEN 'succeeded'
                                ELSE COALESCE(existing.candidate_detection_status, 'unknown')
                            END AS candidate_detection_status,
                            COALESCE(candidate_counts.candidate_detection_count, 0) AS candidate_detection_count,
                            CASE
                                WHEN COALESCE(refined_counts.refined_detection_count, 0) > 0
                                THEN 'succeeded'
                                ELSE COALESCE(existing.roi_refinement_status, 'unknown')
                            END AS roi_refinement_status,
                            COALESCE(refined_counts.refined_detection_count, 0) AS refined_detection_count,
                            GREATEST(
                                COALESCE(candidate_counts.candidate_detection_count, 0)
                                - COALESCE(refined_counts.refined_candidate_detection_count, 0),
                                0
                            ) AS unrefined_candidate_count,
                            COALESCE(refinement_queue_counts.candidate_count, 0) AS refinement_queue_candidate_count,
                            COALESCE(refinement_queue_counts.refined_candidate_count, 0) AS refinement_queue_refined_candidate_count
                        FROM {self.schema}.frames frames
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        LEFT JOIN candidate_counts ON candidate_counts.frame_id = frames.id
                        LEFT JOIN refined_counts ON refined_counts.frame_id = frames.id
                        LEFT JOIN refinement_queue_counts ON refinement_queue_counts.frame_id = frames.id
                        LEFT JOIN {self.schema}.frame_processing_status existing
                          ON existing.project_id = assets.project_id
                         AND existing.frame_id = frames.id
                        WHERE {' AND '.join(clauses)}
                    ),
                    upserted AS (
                        INSERT INTO {self.schema}.frame_processing_status
                            (
                                project_id, frame_id, asset_id, run_id, frame_index, collections,
                                preprocessing_status, candidate_detection_status, candidate_detection_count,
                                roi_refinement_status, refined_detection_count, unrefined_candidate_count,
                                refinement_queue_candidate_count, refinement_queue_refined_candidate_count,
                                updated_at
                            )
                        SELECT
                            project_id, frame_id, asset_id, run_id, frame_index, collections,
                            preprocessing_status, candidate_detection_status, candidate_detection_count,
                                roi_refinement_status, refined_detection_count, unrefined_candidate_count,
                                refinement_queue_candidate_count, refinement_queue_refined_candidate_count,
                            NOW()
                        FROM source_rows
                        ON CONFLICT (project_id, frame_id) DO UPDATE SET
                            asset_id = EXCLUDED.asset_id,
                            run_id = EXCLUDED.run_id,
                            frame_index = EXCLUDED.frame_index,
                            collections = EXCLUDED.collections,
                            preprocessing_status = EXCLUDED.preprocessing_status,
                            candidate_detection_status = EXCLUDED.candidate_detection_status,
                            candidate_detection_count = EXCLUDED.candidate_detection_count,
                            roi_refinement_status = EXCLUDED.roi_refinement_status,
                            refined_detection_count = EXCLUDED.refined_detection_count,
                            unrefined_candidate_count = EXCLUDED.unrefined_candidate_count,
                            refinement_queue_candidate_count = EXCLUDED.refinement_queue_candidate_count,
                            refinement_queue_refined_candidate_count = EXCLUDED.refinement_queue_refined_candidate_count,
                            updated_at = NOW()
                        RETURNING frame_id
                    )
                    SELECT COUNT(*)::bigint AS rebuilt_frame_count FROM upserted
                    """,
                    tuple(params + params + params + params),
                )
                row = cursor.fetchone()
            connection.commit()
        summary = self.get_frame_status_summary(project_id=resolved_project_id, asset_id=asset_id)
        return {
            "rebuilt_frame_count": 0 if row is None else row["rebuilt_frame_count"],
            "summary": summary,
        }

    def touch_processing_status_snapshot(
        self,
        *,
        project_id: str,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "touch_processing_status_snapshot")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if session_id is None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.project_processing_status_snapshots
                        SET status_version = status_version + 1,
                            updated_at = NOW()
                        WHERE project_id = %s
                          AND session_id IS NULL
                        RETURNING *
                        """,
                        (resolved_project_id,),
                    )
                else:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.project_processing_status_snapshots
                        SET status_version = status_version + 1,
                            updated_at = NOW()
                        WHERE project_id = %s
                          AND session_id = %s
                        RETURNING *
                        """,
                        (resolved_project_id, session_id),
                    )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.project_processing_status_snapshots
                            (project_id, session_id, status_version, updated_at, summary)
                        VALUES (%s, %s, 1, NOW(), '{{}}'::jsonb)
                        RETURNING *
                        """,
                        (resolved_project_id, session_id),
                    )
                    row = cursor.fetchone()
            connection.commit()
        return row

    def list_frame_status(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_id: str | None = None,
        collection: str | None = None,
        preprocessing_status: Sequence[str] | None = None,
        candidate_detection_status: Sequence[str] | None = None,
        roi_refinement_status: Sequence[str] | None = None,
        has_candidates: bool | None = None,
        has_refined_rois: bool | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        limit: int = 1000,
        cursor: str | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "list_frame_status")
        bounded_limit = min(max(1, int(limit)), 10000)
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id,
            run_id=run_id,
            asset_id=asset_id,
            collection=collection,
            preprocessing_status=preprocessing_status,
            candidate_detection_status=candidate_detection_status,
            roi_refinement_status=roi_refinement_status,
            has_candidates=has_candidates,
            has_refined_rois=has_refined_rois,
            start_frame=start_frame,
            end_frame=end_frame,
            cursor=cursor,
        )
        offset_sql = "" if cursor else "OFFSET %s"
        query_params = tuple(params + [bounded_limit] + ([] if cursor else [max(0, int(offset))]))
        with self.connect() as connection:
            with connection.cursor() as cursor_obj:
                cursor_obj.execute(
                    f"""
                    SELECT
                        status.*,
                        assets.filename AS asset_filename,
                        assets.kind AS asset_kind
                    FROM {self.schema}.frame_processing_status status
                    JOIN {self.schema}.raw_assets assets ON assets.id = status.asset_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY status.asset_id ASC, status.frame_index ASC, status.frame_id ASC
                    LIMIT %s
                    {offset_sql}
                    """,
                    query_params,
                )
                rows = cursor_obj.fetchall()
        return {
            "frames": rows,
            "next_cursor": self._frame_status_next_cursor(rows, bounded_limit),
        }

    def list_frame_status_ids(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_id: str | None = None,
        collection: str | None = None,
        preprocessing_status: Sequence[str] | None = None,
        candidate_detection_status: Sequence[str] | None = None,
        roi_refinement_status: Sequence[str] | None = None,
        has_candidates: bool | None = None,
        has_refined_rois: bool | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        limit: int = 5000,
        cursor: str | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        result = self.list_frame_status(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            collection=collection,
            preprocessing_status=preprocessing_status,
            candidate_detection_status=candidate_detection_status,
            roi_refinement_status=roi_refinement_status,
            has_candidates=has_candidates,
            has_refined_rois=has_refined_rois,
            start_frame=start_frame,
            end_frame=end_frame,
            limit=limit,
            cursor=cursor,
            offset=offset,
        )
        return {
            "frame_ids": [str(row["frame_id"]) for row in result["frames"]],
            "next_cursor": result["next_cursor"],
        }

    def get_frame_status_summary(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_id: str | None = None,
        collection: str | None = None,
        preprocessing_status: Sequence[str] | None = None,
        candidate_detection_status: Sequence[str] | None = None,
        roi_refinement_status: Sequence[str] | None = None,
        has_candidates: bool | None = None,
        has_refined_rois: bool | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "get_frame_status_summary")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id,
            run_id=run_id,
            asset_id=asset_id,
            collection=collection,
            preprocessing_status=preprocessing_status,
            candidate_detection_status=candidate_detection_status,
            roi_refinement_status=roi_refinement_status,
            has_candidates=has_candidates,
            has_refined_rois=has_refined_rois,
            start_frame=start_frame,
            end_frame=end_frame,
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {self._frame_status_summary_columns()}
                    FROM {self.schema}.frame_processing_status status
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
        return self._frame_status_summary_from_row(row)

    def get_refinement_queue_counts(
        self, *, project_id: str, asset_ids: Sequence[str] | None = None,
        collections: Sequence[str] | None = None, min_area: float | None = None,
        max_area: float | None = None, count_mode: str = "exact",
    ) -> dict[str, Any]:
        """Count candidate parents, optionally estimating informational previews."""
        resolved_project_id = self._required_project_id(project_id, "get_refinement_queue_counts")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id, asset_ids=asset_ids, collections=collections,
        )
        area_clauses, area_params = self._candidate_bbox_area_clauses(
            min_area=min_area, max_area=max_area,
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if not area_clauses:
                    sample = count_sample(cursor, self.schema, "frame_processing_status", count_mode)
                    cursor.execute(
                        f"""SELECT
                            COUNT(*)::bigint AS matching_rows,
                            COUNT(*) FILTER (WHERE refinement_queue_candidate_count IS NULL
                                               OR refinement_queue_refined_candidate_count IS NULL)::bigint
                                AS uninitialized_frames,
                            COALESCE(SUM(refinement_queue_candidate_count), 0)::bigint AS candidates,
                            COALESCE(SUM(refinement_queue_refined_candidate_count), 0)::bigint AS refined
                        FROM {self.schema}.frame_processing_status status{sample.sql}
                        WHERE {' AND '.join(clauses)}""", tuple(params),
                    )
                    row = cursor.fetchone() or {}
                    if int(row.get("uninitialized_frames") or 0) == 0:
                        candidates = sample.count(row.get("candidates"))
                        refined = sample.count(row.get("refined"))
                        result = {"candidates": candidates, "refined": refined,
                                  "unrefined": max(0, candidates - refined)}
                        if count_mode == "auto":
                            result["counts"] = sample.metadata(int(row.get("matching_rows") or 0))
                        return result
                # Area gates cannot use the frame totals. Likewise, legacy
                # frames without initialized totals need candidate-level reads.
                sample = count_sample(cursor, self.schema, "detection_candidate", count_mode)
                cursor.execute(
                    f"""WITH eligible AS MATERIALIZED (
                        SELECT detections.id,
                            EXISTS (SELECT 1 FROM {self.schema}.detections_refined refined
                                    WHERE refined.candidate_detection_id = detections.id) AS refined
                        FROM {self.schema}.detection_candidate detections{sample.sql}
                        JOIN {self.schema}.frame_processing_status status ON status.frame_id = detections.frame_id
                        WHERE {' AND '.join([*clauses, 'detections.roi_payload_ref IS NOT NULL', *area_clauses])}
                    )
                    SELECT COUNT(*)::bigint AS candidates,
                           COUNT(*) FILTER (WHERE refined)::bigint AS refined
                    FROM eligible""", tuple([*params, *area_params]),
                )
                row = cursor.fetchone() or {}
        candidates = sample.count(row.get("candidates"))
        refined = sample.count(row.get("refined"))
        result = {"candidates": candidates, "refined": refined,
                  "unrefined": max(0, candidates - refined)}
        if count_mode == "auto":
            result["counts"] = sample.metadata(int(row.get("candidates") or 0))
        return result

    @staticmethod
    def _candidate_bbox_area_clauses(
        *, min_area: float | None, max_area: float | None,
        alias: str = "detections",
    ) -> tuple[list[str], list[float]]:
        """Build inclusive, validated bounding-box area predicates in px²."""
        values = {"min_area": min_area, "max_area": max_area}
        normalized: dict[str, float] = {}
        for key, value in values.items():
            if value is None:
                continue
            numeric = float(value)
            if not math.isfinite(numeric) or numeric < 0:
                raise ValueError("ROI bounding-box area limits must be finite non-negative values.")
            normalized[key] = numeric
        if (minimum := normalized.get("min_area")) is not None and (maximum := normalized.get("max_area")) is not None and minimum > maximum:
            raise ValueError("min_area must be less than or equal to max_area.")
        expression = f"({alias}.bbox_w::double precision * {alias}.bbox_h)"
        clauses: list[str] = []
        params: list[float] = []
        if "min_area" in normalized:
            clauses.append(f"{expression} >= %s")
            params.append(normalized["min_area"])
        if "max_area" in normalized:
            clauses.append(f"{expression} <= %s")
            params.append(normalized["max_area"])
        return clauses, params

    def get_frame_status_facets(
        self,
        *,
        project_id: str,
        run_id: str | None = None,
        asset_ids: Sequence[str] | None = None,
        collections: Sequence[str] | None = None,
        preprocessing_status: Sequence[str] | None = None,
        candidate_detection_status: Sequence[str] | None = None,
        roi_refinement_status: Sequence[str] | None = None,
        has_candidates: bool | None = None,
        has_refined_rois: bool | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        count_mode: str = "exact",
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "get_frame_status_facets")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id,
            run_id=run_id,
            asset_ids=asset_ids,
            collections=collections,
            preprocessing_status=preprocessing_status,
            candidate_detection_status=candidate_detection_status,
            roi_refinement_status=roi_refinement_status,
            has_candidates=has_candidates,
            has_refined_rois=has_refined_rois,
            start_frame=start_frame,
            end_frame=end_frame,
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                sample = count_sample(cursor, self.schema, "frame_processing_status", count_mode)
                cursor.execute(
                    f"""
                    WITH filtered AS MATERIALIZED (
                        SELECT
                            asset_id,
                            collections,
                            preprocessing_status,
                            candidate_detection_status,
                            roi_refinement_status,
                            candidate_detection_count,
                            refined_detection_count,
                            unrefined_candidate_count,
                            updated_at
                        FROM {self.schema}.frame_processing_status status{sample.sql}
                        WHERE {' AND '.join(clauses)}
                    ),
                    summary AS (
                        SELECT {self._frame_status_summary_columns()}
                        FROM filtered status
                    ),
                    asset_counts AS (
                        SELECT asset_id::text AS value, COUNT(*)::bigint AS unit_count
                        FROM filtered
                        GROUP BY asset_id
                    ),
                    collection_counts AS (
                        SELECT collection AS value, COUNT(*)::bigint AS unit_count
                        FROM filtered
                        CROSS JOIN LATERAL unnest(collections) AS collection
                        GROUP BY collection
                    )
                    SELECT
                        summary.*,
                        COALESCE(
                            (SELECT jsonb_object_agg(value, unit_count) FROM asset_counts),
                            '{{}}'::jsonb
                        ) AS asset_facets,
                        COALESCE(
                            (SELECT jsonb_object_agg(value, unit_count) FROM collection_counts),
                            '{{}}'::jsonb
                        ) AS collection_facets
                    FROM summary
                    """,
                    tuple(params),
                )
                row = cursor.fetchone() or {}
        matching_rows = int(row.get("total_frame_count") or 0)
        summary = self._frame_status_summary_from_row(row)
        if sample.fraction != 1:
            summary = {
                key: ({stage: {state: sample.count(count) for state, count in counts.items()}
                       for stage, counts in value.items()} if key == "by_status"
                      else value if key == "updated_at" else sample.count(value))
                for key, value in summary.items()
            }
        result = {
            "summary": summary,
            "facets": {
                "assets": {key: sample.count(value) for key, value in (row.get("asset_facets") or {}).items()},
                "collections": {key: sample.count(value) for key, value in (row.get("collection_facets") or {}).items()},
                "preprocessing_status": summary["by_status"]["preprocessing"],
                "candidate_detection_status": summary["by_status"]["candidate_detection"],
                "roi_refinement_status": summary["by_status"]["roi_refinement"],
                "refinement_state": {
                    "refined": summary["refined_detection_count"],
                    "unrefined": summary["unrefined_candidate_count"],
                },
            },
        }
        if count_mode == "auto":
            result["counts"] = sample.metadata(matching_rows)
        return result

    def get_processing_status_snapshot(
        self,
        *,
        project_id: str,
    ) -> dict[str, Any] | None:
        resolved_project_id = self._required_project_id(project_id, "get_processing_status_snapshot")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT *
                    FROM {self.schema}.project_processing_status_snapshots
                    WHERE project_id = %s
                      AND session_id IS NULL
                    """,
                    (resolved_project_id,),
                )
                return cursor.fetchone()

    def get_or_create_processing_status_snapshot(
        self,
        *,
        project_id: str,
        session_id: str | None = None,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "get_or_create_processing_status_snapshot")
        summary_payload = json.dumps(json_ready(summary or {}))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if session_id is None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.project_processing_status_snapshots
                        SET
                            status_version = CASE
                                WHEN summary IS DISTINCT FROM %s::jsonb
                                THEN status_version + 1
                                ELSE status_version
                            END,
                            generated_at = NOW(),
                            updated_at = NOW(),
                            summary = %s::jsonb
                        WHERE project_id = %s
                          AND session_id IS NULL
                        RETURNING *
                        """,
                        (summary_payload, summary_payload, resolved_project_id),
                    )
                else:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.project_processing_status_snapshots
                        SET
                            status_version = CASE
                                WHEN summary IS DISTINCT FROM %s::jsonb
                                THEN status_version + 1
                                ELSE status_version
                            END,
                            generated_at = NOW(),
                            updated_at = NOW(),
                            summary = %s::jsonb
                        WHERE project_id = %s
                          AND session_id = %s
                        RETURNING *
                        """,
                        (summary_payload, summary_payload, resolved_project_id, session_id),
                    )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.project_processing_status_snapshots
                            (project_id, session_id, status_version, generated_at, updated_at, summary)
                        VALUES (%s, %s, 1, NOW(), NOW(), %s::jsonb)
                        RETURNING *
                        """,
                        (resolved_project_id, session_id, summary_payload),
                    )
                    row = cursor.fetchone()
            connection.commit()
        return row

    def register_model(
        self,
        model: ModelRecord,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(
            project_id or model.metadata.get("project_id"),
            "register_model",
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.models
                    (project_id, model_key, model_name, version, task, artifact_uri, labels, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                    ON CONFLICT (model_key) DO UPDATE SET
                        project_id = EXCLUDED.project_id,
                        model_name = EXCLUDED.model_name,
                        version = EXCLUDED.version,
                        task = EXCLUDED.task,
                        artifact_uri = EXCLUDED.artifact_uri,
                        labels = EXCLUDED.labels,
                        metadata = EXCLUDED.metadata
                    RETURNING *;
                    """,
                    (
                        resolved_project_id,
                        model.model_key,
                        model.model_name,
                        model.version,
                        model.task,
                        model.artifact_uri,
                        json.dumps(model.labels),
                        json.dumps(json_ready(model.metadata)),
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def list_models(
        self,
        project_id: str | None = None,
        model_key: str | None = None,
        model_name: str | None = None,
        version: str | None = None,
        task: str | None = None,
        artifact_uri: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = %s")
            params.append(project_id)
        if model_key:
            clauses.append("model_key ILIKE %s")
            params.append(f"%{model_key}%")
        if model_name:
            clauses.append("model_name ILIKE %s")
            params.append(f"%{model_name}%")
        if version:
            clauses.append("version = %s")
            params.append(version)
        if task:
            clauses.append("task = %s")
            params.append(task)
        if artifact_uri:
            clauses.append("artifact_uri ILIKE %s")
            params.append(f"%{artifact_uri}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.models {where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    tuple(params),
                )
                return cursor.fetchall()

    def get_model(self, model_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["id = %s"]
                params: list[Any] = [model_id]
                if project_id:
                    clauses.append("project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.models WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                return cursor.fetchone()

    def get_model_by_key(self, model_key: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                clauses = ["model_key = %s"]
                params: list[Any] = [model_key]
                if project_id:
                    clauses.append("project_id = %s")
                    params.append(project_id)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.models WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                return cursor.fetchone()

    def replace_classification_results(
        self,
        model_id: str,
        detection_ids: Sequence[str],
        results: Sequence[ClassificationResultRecord],
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if detection_ids:
                    cursor.execute(
                        f"""
                        DELETE FROM {self.schema}.classification_results
                        WHERE model_id = %s AND detection_id = ANY(%s)
                        """,
                        (model_id, list(detection_ids)),
                    )
                inserted: list[dict[str, Any]] = []
                for result in results:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.classification_results
                        (detection_id, model_id, label, score, scores, embedding, metadata)
                        VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
                        RETURNING *;
                        """,
                        (
                            result.detection_id,
                            result.model_id,
                            result.label,
                            result.score,
                            json.dumps(json_ready(result.scores)),
                            json.dumps(json_ready(result.embedding)),
                            json.dumps(json_ready(result.metadata)),
                        ),
                    )
                    inserted.append(cursor.fetchone())
            connection.commit()
        return inserted

    def list_curation_labels(
        self,
        *,
        project_id: str,
        include_deprecated: bool = False,
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH latest_evidence AS (
                        SELECT DISTINCT ON (refined_detection_id)
                               refined_detection_id, predicted_label_id
                        FROM {self.schema}.classification_evidence
                        ORDER BY refined_detection_id, created_at DESC, id DESC
                    )
                    SELECT labels.*,
                           count(DISTINCT annotations.id) FILTER (
                               WHERE annotations.is_current AND annotations.status <> 'deprecated'
                                 AND annotations.refined_detection_id IS NOT NULL
                           ) AS annotation_count,
                           count(DISTINCT evidence.refined_detection_id) AS prediction_count
                    FROM {self.schema}.classification_labels labels
                    LEFT JOIN {self.schema}.roi_label_annotations annotations
                      ON annotations.label_id = labels.id
                    LEFT JOIN latest_evidence evidence
                      ON evidence.predicted_label_id = labels.id
                    WHERE labels.project_id = %s
                      AND (%s OR labels.deprecated_at IS NULL)
                    GROUP BY labels.id
                    ORDER BY labels.deprecated_at NULLS FIRST,
                             coalesce(labels.display_name, labels.name)
                    """,
                    (project_id, include_deprecated),
                )
                return cursor.fetchall()

    def create_curation_label(
        self,
        *,
        project_id: str,
        name: str,
        display_name: str | None = None,
        stable_concept_id: str | None = None,
        parent_label_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if parent_label_id is not None:
                    cursor.execute(
                        f"SELECT id FROM {self.schema}.classification_labels WHERE id = %s AND project_id = %s",
                        (parent_label_id, project_id),
                    )
                    if cursor.fetchone() is None:
                        raise KeyError(parent_label_id)
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.classification_labels
                        (project_id, name, display_name, stable_concept_id,
                         parent_label_id, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    RETURNING *
                    """,
                    (
                        project_id,
                        name.strip(),
                        display_name,
                        stable_concept_id,
                        parent_label_id,
                        json.dumps(json_ready(metadata or {})),
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def import_curation_label_dictionary(
        self,
        *,
        project_id: str,
        dictionary: dict[str, Any],
    ) -> dict[str, Any]:
        """Materialize selectable taxonomy concepts as idempotent project labels."""

        vocabulary = dictionary.get("vocabulary") or {}
        nodes = dictionary.get("labels") or []
        nodes_by_id = {str(node["id"]): node for node in nodes}
        selectable_nodes = [node for node in nodes if bool(node.get("selectable", True))]
        created_count = 0
        updated_count = 0
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.classification_labels WHERE project_id = %s FOR UPDATE",
                    (project_id,),
                )
                existing_rows = list(cursor.fetchall())
                by_concept = {
                    str(row["stable_concept_id"]): row
                    for row in existing_rows
                    if row.get("stable_concept_id")
                }
                by_name = {str(row["name"]).casefold(): row for row in existing_rows}
                materialized: dict[str, str] = {
                    concept_id: str(row["id"]) for concept_id, row in by_concept.items()
                }

                def parent_label_id(node: dict[str, Any]) -> str | None:
                    parent_id = node.get("parent_id")
                    while parent_id:
                        resolved = materialized.get(str(parent_id))
                        if resolved:
                            return resolved
                        parent = nodes_by_id.get(str(parent_id)) or {}
                        parent_id = parent.get("parent_id")
                    return None

                for node in selectable_nodes:
                    concept_id = str(node["id"])
                    name = str(node["name"])
                    display_name = str(node.get("display_name") or name)
                    metadata = {
                        "label_dictionary": {
                            "key": dictionary.get("key"),
                            "filename": dictionary.get("filename"),
                            "vocabulary": vocabulary,
                            "concept": node,
                        }
                    }
                    existing = by_concept.get(concept_id) or by_name.get(name.casefold())
                    if existing is None:
                        cursor.execute(
                            f"""
                            INSERT INTO {self.schema}.classification_labels
                                (project_id, name, display_name, stable_concept_id,
                                 parent_label_id, rank, description, metadata)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                            RETURNING *
                            """,
                            (
                                project_id, name, display_name, concept_id,
                                parent_label_id(node), node.get("rank"),
                                node.get("description"), json.dumps(json_ready(metadata)),
                            ),
                        )
                        row = cursor.fetchone()
                        created_count += 1
                    else:
                        cursor.execute(
                            f"""
                            UPDATE {self.schema}.classification_labels
                            SET display_name = %s, stable_concept_id = %s,
                                parent_label_id = %s, rank = %s, description = %s,
                                metadata = metadata || %s::jsonb, deprecated_at = NULL
                            WHERE id = %s
                            RETURNING *
                            """,
                            (
                                display_name, concept_id, parent_label_id(node),
                                node.get("rank"), node.get("description"),
                                json.dumps(json_ready(metadata)), existing["id"],
                            ),
                        )
                        row = cursor.fetchone()
                        updated_count += 1
                    by_concept[concept_id] = row
                    by_name[name.casefold()] = row
                    materialized[concept_id] = str(row["id"])
            connection.commit()
        return {
            "dictionary_key": dictionary.get("key"),
            "created_count": created_count,
            "updated_count": updated_count,
            "labels": self.list_curation_labels(project_id=project_id),
        }

    def list_curation_rois(
        self,
        *,
        project_id: str,
        annotation_state: str = "all",
        review_state: str = "all",
        label_id: str | None = None,
        label_source: str = "any",
        evidence_state: str = "all",
        search: str | None = None,
        telemetry_filters: Sequence[Mapping[str, Any]] | None = None,
        sort_by: str = "oldest",
        limit: int = 120,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["assets.project_id = %s"]
        params: list[Any] = [project_id]
        if annotation_state == "labeled":
            clauses.append("annotation.id IS NOT NULL AND annotation.status <> 'deprecated'")
        elif annotation_state == "unlabeled":
            clauses.append("(annotation.id IS NULL OR annotation.status = 'deprecated')")
        if review_state == "unreviewed":
            clauses.append("annotation.id IS NOT NULL AND review.id IS NULL")
        elif review_state in {"verified", "rejected", "needs_review"}:
            clauses.append("review.decision = %s")
            params.append(review_state)
        if label_id:
            if label_source == "human":
                clauses.append("annotation.label_id = %s")
                params.append(label_id)
            elif label_source == "prediction":
                clauses.append("evidence.predicted_label_id = %s")
                params.append(label_id)
            else:
                clauses.append("(annotation.label_id = %s OR evidence.predicted_label_id = %s)")
                params.extend([label_id, label_id])
        if evidence_state == "available":
            clauses.append(
                "(evidence.id IS NOT NULL OR cluster_evidence.id IS NOT NULL "
                "OR embedding_evidence.id IS NOT NULL)"
            )
        elif evidence_state == "missing":
            clauses.append(
                "evidence.id IS NULL AND cluster_evidence.id IS NULL "
                "AND embedding_evidence.id IS NULL"
            )
        elif evidence_state == "disagreement":
            clauses.append(
                "evidence.id IS NOT NULL AND ((evidence.prototype_class_index IS NOT NULL AND "
                "evidence.prototype_class_index <> evidence.predicted_class_index) OR "
                "(evidence.knn_class_index IS NOT NULL AND "
                "evidence.knn_class_index <> evidence.predicted_class_index))"
            )
        if search:
            clauses.append(
                "(refined.id::text ILIKE %s OR frames.id::text ILIKE %s "
                "OR assets.filename ILIKE %s)"
            )
            token = f"%{search}%"
            params.extend([token, token, token])
        telemetry_clauses, telemetry_params = self._telemetry_filter_clauses(
            telemetry_filters,
            timestamp_sql="frames.captured_at",
            run_sql="refined.run_id",
            project_sql="assets.project_id",
        )
        clauses.extend(telemetry_clauses)
        params.extend(telemetry_params)
        order = {
            "oldest": "refined.created_at ASC, refined.id ASC",
            "newest": "refined.created_at DESC, refined.id DESC",
            "area_asc": "(refined.bbox_w::double precision * refined.bbox_h) ASC, refined.id ASC",
            "area_desc": "(refined.bbox_w::double precision * refined.bbox_h) DESC, refined.id ASC",
            "confidence_asc": "evidence.confidence ASC NULLS FIRST, refined.id ASC",
            "confidence_desc": "evidence.confidence DESC NULLS LAST, refined.id ASC",
            "disagreement": "(coalesce(evidence.prototype_class_index <> evidence.predicted_class_index, false)::int + coalesce(evidence.knn_class_index <> evidence.predicted_class_index, false)::int) DESC, refined.id ASC",
        }.get(sort_by, "refined.created_at ASC, refined.id ASC")
        where = " AND ".join(clauses)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT refined.id, refined.run_id, refined.frame_id,
                           refined.candidate_detection_id, refined.roi_index,
                           refined.bbox_x, refined.bbox_y, refined.bbox_w, refined.bbox_h,
                           refined.crop_bbox_x, refined.crop_bbox_y,
                           refined.crop_bbox_w, refined.crop_bbox_h,
                           refined.area, refined.perimeter, refined.roi_shape,
                           refined.centroid_x, refined.centroid_y,
                           refined.major_axis_center_x, refined.major_axis_center_y,
                           refined.major_axis_orientation_degrees,
                           refined.major_axis_direction_degrees,
                           refined.roi_encoding, refined.created_at,
                           frames.frame_index, frames.captured_at AS captured_at,
                           frames.width AS frame_width, frames.height AS frame_height,
                           assets.id AS asset_id,
                           assets.filename AS asset_filename,
                           annotation.id AS annotation_id,
                           annotation.label_id, annotation.status AS annotation_status,
                           annotation.actor_username, annotation.created_at AS annotation_created_at,
                           label.name AS label_name,
                           coalesce(label.display_name, label.name) AS label_display_name,
                           review.decision AS review_decision,
                           evidence.id AS evidence_id,
                           evidence.predicted_label_id, evidence.predicted_label_name,
                           evidence.predicted_class_index, evidence.confidence,
                           evidence.entropy, evidence.probability_margin,
                           evidence.prototype_class_index, evidence.prototype_similarity,
                           evidence.prototype_margin, evidence.knn_class_index,
                           evidence.knn_agreement, evidence.knn_weighted_support,
                           evidence.knn_margin, evidence.inference_run_id,
                           cluster_evidence.id AS clustering_evidence_id,
                           cluster_evidence.cluster_index,
                           cluster_evidence.cluster_id,
                           cluster_evidence.similarity AS cluster_similarity,
                           cluster_evidence.novel AS cluster_novel,
                           cluster_evidence.abstained AS cluster_abstained,
                           cluster_evidence.inference_run_id AS clustering_inference_run_id,
                           embedding_evidence.id AS embedding_evidence_id,
                           embedding_evidence.embedding_normalized,
                           embedding_evidence.inference_run_id AS embedding_inference_run_id,
                           embedding_evidence.model_artifact_id AS embedding_model_artifact_id,
                           count(*) OVER() AS total_count
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_label_annotations current_annotation
                        WHERE current_annotation.refined_detection_id = refined.id
                          AND current_annotation.is_current
                        ORDER BY current_annotation.created_at DESC, current_annotation.id DESC
                        LIMIT 1
                    ) annotation ON true
                    LEFT JOIN {self.schema}.classification_labels label
                      ON label.id = annotation.label_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_annotation_reviews latest_review
                        WHERE latest_review.annotation_id = annotation.id
                        ORDER BY latest_review.created_at DESC, latest_review.id DESC
                        LIMIT 1
                    ) review ON true
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.classification_evidence latest_evidence
                        WHERE latest_evidence.refined_detection_id = refined.id
                        ORDER BY latest_evidence.created_at DESC, latest_evidence.id DESC
                        LIMIT 1
                    ) evidence ON true
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.clustering_evidence latest_cluster_evidence
                        WHERE latest_cluster_evidence.refined_detection_id = refined.id
                        ORDER BY latest_cluster_evidence.created_at DESC, latest_cluster_evidence.id DESC
                        LIMIT 1
                    ) cluster_evidence ON true
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.embedding_evidence latest_embedding_evidence
                        WHERE latest_embedding_evidence.refined_detection_id = refined.id
                        ORDER BY latest_embedding_evidence.created_at DESC, latest_embedding_evidence.id DESC
                        LIMIT 1
                    ) embedding_evidence ON true
                    WHERE {where}
                    ORDER BY {order}
                    LIMIT %s OFFSET %s
                    """,
                    (*params, limit, offset),
                )
                rows = list(cursor.fetchall())
        return {
            "items": rows,
            "total": int(rows[0]["total_count"]) if rows else 0,
            "limit": limit,
            "offset": offset,
        }

    def get_curation_roi(self, roi_id: str, *, project_id: str) -> dict[str, Any] | None:
        page = self.list_curation_rois(project_id=project_id, search=roi_id, limit=10)
        row = next((item for item in page["items"] if str(item["id"]) == roi_id), None)
        if row is None:
            return None
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT annotations.*, labels.name AS label_name,
                           coalesce(labels.display_name, labels.name) AS label_display_name
                    FROM {self.schema}.roi_label_annotations annotations
                    JOIN {self.schema}.classification_labels labels ON labels.id = annotations.label_id
                    WHERE annotations.refined_detection_id = %s
                    ORDER BY annotations.created_at DESC, annotations.id DESC
                    """,
                    (roi_id,),
                )
                row["annotations"] = list(cursor.fetchall())
                for annotation in row["annotations"]:
                    annotation.pop("versioned_observation_id", None)
                cursor.execute(
                    f"""
                    SELECT reviews.*
                    FROM {self.schema}.roi_annotation_reviews reviews
                    JOIN {self.schema}.roi_label_annotations annotations
                      ON annotations.id = reviews.annotation_id
                    WHERE annotations.refined_detection_id = %s
                    ORDER BY reviews.created_at DESC, reviews.id DESC
                    """,
                    (roi_id,),
                )
                row["reviews"] = list(cursor.fetchall())
                cursor.execute(
                    f"""
                    SELECT evidence.*, runs.model_selector, artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint,
                           coalesce(json_agg(neighbors ORDER BY neighbors.rank)
                               FILTER (WHERE neighbors.evidence_id IS NOT NULL), '[]'::json) AS neighbors
                    FROM {self.schema}.classification_evidence evidence
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = runs.model_artifact_id
                    LEFT JOIN {self.schema}.classification_evidence_neighbors neighbors
                      ON neighbors.evidence_id = evidence.id
                    WHERE evidence.refined_detection_id = %s
                    GROUP BY evidence.id, runs.model_selector, artifacts.artifact_id,
                             artifacts.run_id, artifacts.artifact_fingerprint
                    ORDER BY evidence.created_at DESC, evidence.id DESC
                """,
                    (roi_id,),
                )
                row["evidence"] = list(cursor.fetchall())
                cursor.execute(
                    f"""
                    SELECT evidence.*, runs.model_selector,
                           artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint
                    FROM {self.schema}.clustering_evidence evidence
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = evidence.model_artifact_id
                    WHERE evidence.refined_detection_id = %s
                    ORDER BY evidence.created_at DESC, evidence.id DESC
                    """,
                    (roi_id,),
                )
                row["clustering_evidence"] = list(cursor.fetchall())
                cursor.execute(
                    f"""
                    SELECT evidence.*, runs.model_selector,
                           artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint
                    FROM {self.schema}.embedding_evidence evidence
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = evidence.model_artifact_id
                    WHERE evidence.refined_detection_id = %s
                    ORDER BY evidence.created_at DESC, evidence.id DESC
                    """,
                    (roi_id,),
                )
                row["embedding_evidence"] = list(cursor.fetchall())
        return row

    def list_feature_space_sources(self, *, project_id: str) -> list[dict[str, Any]]:
        """List persisted embedding spaces without treating them as interchangeable.

        Every row is tied to one inference run and model artifact.  Callers must
        select one source before comparing vectors.
        """

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT 'classification' AS source_kind,
                           runs.id AS inference_run_id,
                           runs.model_selector,
                           artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint,
                           count(*) AS evidence_count,
                           count(evidence.embedding_payload_ref) AS embedding_count,
                           (jsonb_agg(evidence.embedding_shape)
                              FILTER (WHERE evidence.embedding_shape IS NOT NULL))->0
                              AS embedding_shape,
                           max(evidence.created_at) AS latest_evidence_at
                    FROM {self.schema}.classification_inference_runs runs
                    JOIN {self.schema}.classification_evidence evidence
                      ON evidence.inference_run_id = runs.id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = runs.model_artifact_id
                    WHERE runs.project_id = %s
                    GROUP BY runs.id, runs.model_selector, artifacts.artifact_id,
                             artifacts.run_id, artifacts.artifact_fingerprint
                    HAVING count(evidence.embedding_payload_ref) > 0
                    UNION ALL
                    SELECT 'clustering' AS source_kind,
                           runs.id AS inference_run_id,
                           runs.model_selector,
                           artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint,
                           count(*) AS evidence_count,
                           count(evidence.embedding_payload_ref) AS embedding_count,
                           (jsonb_agg(evidence.embedding_shape)
                              FILTER (WHERE evidence.embedding_shape IS NOT NULL))->0
                              AS embedding_shape,
                           max(evidence.created_at) AS latest_evidence_at
                    FROM {self.schema}.classification_inference_runs runs
                    JOIN {self.schema}.clustering_evidence evidence
                      ON evidence.inference_run_id = runs.id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = evidence.model_artifact_id
                    WHERE runs.project_id = %s
                    GROUP BY runs.id, runs.model_selector, artifacts.artifact_id,
                             artifacts.run_id, artifacts.artifact_fingerprint
                    HAVING count(evidence.embedding_payload_ref) > 0
                    UNION ALL
                    SELECT 'embedding' AS source_kind,
                           runs.id AS inference_run_id,
                           runs.model_selector,
                           artifacts.artifact_id,
                           artifacts.run_id AS model_run_id,
                           artifacts.artifact_fingerprint,
                           count(*) AS evidence_count,
                           count(evidence.embedding_payload_ref) AS embedding_count,
                           (jsonb_agg(evidence.embedding_shape)
                              FILTER (WHERE evidence.embedding_shape IS NOT NULL))->0
                              AS embedding_shape,
                           max(evidence.created_at) AS latest_evidence_at
                    FROM {self.schema}.classification_inference_runs runs
                    JOIN {self.schema}.embedding_evidence evidence
                      ON evidence.inference_run_id = runs.id
                    LEFT JOIN {self.schema}.model_artifacts artifacts
                      ON artifacts.id = evidence.model_artifact_id
                    WHERE runs.project_id = %s
                    GROUP BY runs.id, runs.model_selector, artifacts.artifact_id,
                             artifacts.run_id, artifacts.artifact_fingerprint
                    HAVING count(evidence.embedding_payload_ref) > 0
                    ORDER BY latest_evidence_at DESC, source_kind, model_selector
                    """,
                    (project_id, project_id, project_id),
                )
                return list(cursor.fetchall())

    def list_feature_space_embeddings(
        self,
        *,
        project_id: str,
        source_kind: str,
        inference_run_id: str,
        limit: int,
        offset: int = 0,
        sort_by: str = "original",
    ) -> list[dict[str, Any]]:
        """Return embedding references for one immutable evidence source."""

        if source_kind not in {"classification", "clustering", "embedding"}:
            raise ValueError(f"Unsupported feature-space source kind: {source_kind}")
        table = {
            "classification": "classification_evidence",
            "clustering": "clustering_evidence",
            "embedding": "embedding_evidence",
        }[source_kind]
        order_by = {
            "original": "evidence.refined_detection_id",
            "image_area_asc": "(refined.roi_shape->>0)::bigint * (refined.roi_shape->>1)::bigint ASC NULLS LAST, evidence.refined_detection_id",
            "image_area_desc": "(refined.roi_shape->>0)::bigint * (refined.roi_shape->>1)::bigint DESC NULLS LAST, evidence.refined_detection_id",
            "longest_side_asc": "GREATEST((refined.roi_shape->>0)::integer, (refined.roi_shape->>1)::integer) ASC NULLS LAST, evidence.refined_detection_id",
            "longest_side_desc": "GREATEST((refined.roi_shape->>0)::integer, (refined.roi_shape->>1)::integer) DESC NULLS LAST, evidence.refined_detection_id",
        }.get(sort_by, "evidence.refined_detection_id")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT evidence.refined_detection_id,
                           evidence.embedding_payload_ref,
                           evidence.embedding_dtype,
                           evidence.embedding_shape,
                           evidence.embedding_sha256
                    FROM {self.schema}.{table} evidence
                    JOIN {self.schema}.detections_refined refined
                      ON refined.id = evidence.refined_detection_id
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    WHERE evidence.project_id = %s
                      AND evidence.inference_run_id = %s
                      AND runs.project_id = %s
                      AND evidence.embedding_payload_ref IS NOT NULL
                    ORDER BY {order_by}
                    LIMIT %s OFFSET %s
                    """,
                    (project_id, inference_run_id, project_id, limit, offset),
                )
                return list(cursor.fetchall())

    def count_feature_space_embeddings(
        self,
        *,
        project_id: str,
        source_kind: str,
        inference_run_id: str,
    ) -> int:
        """Count persisted ROI vectors for one immutable feature-space source."""

        if source_kind not in {"classification", "clustering", "embedding"}:
            raise ValueError(f"Unsupported feature-space source kind: {source_kind}")
        table = {
            "classification": "classification_evidence",
            "clustering": "clustering_evidence",
            "embedding": "embedding_evidence",
        }[source_kind]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT count(*) AS total
                    FROM {self.schema}.{table} evidence
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    WHERE evidence.project_id = %s
                      AND evidence.inference_run_id = %s
                      AND runs.project_id = %s
                      AND evidence.embedding_payload_ref IS NOT NULL
                    """,
                    (project_id, inference_run_id, project_id),
                )
                row = cursor.fetchone()
        return int(row["total"] if row else 0)

    def list_feature_space_roi_summaries(
        self, *, project_id: str, roi_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        """Return compact, project-scoped ROI cards for feature-space results."""

        resolved_ids = list(dict.fromkeys(str(value) for value in roi_ids if value))
        if not resolved_ids:
            return []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT refined.id, refined.frame_id, refined.roi_index, refined.area,
                           CASE WHEN refined.metadata->'roi_measurements'->>'version' = '1'
                                     AND refined.metadata->'roi_measurements'->>'area_method' = 'opencv_external_contours'
                                THEN refined.area ELSE NULL END AS contour_area,
                           refined.bbox_w, refined.bbox_h, refined.roi_shape, refined.created_at,
                           assets.id AS asset_id, assets.filename AS asset_filename,
                           coalesce(labels.display_name, labels.name) AS label_display_name,
                           review.decision AS review_decision
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_label_annotations annotation
                        WHERE annotation.refined_detection_id = refined.id
                          AND annotation.is_current
                        ORDER BY annotation.created_at DESC, annotation.id DESC
                        LIMIT 1
                    ) annotation ON true
                    LEFT JOIN {self.schema}.classification_labels labels
                      ON labels.id = annotation.label_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_annotation_reviews latest_review
                        WHERE latest_review.annotation_id = annotation.id
                        ORDER BY latest_review.created_at DESC, latest_review.id DESC
                        LIMIT 1
                    ) review ON true
                    WHERE assets.project_id = %s
                      AND refined.id = ANY(%s::uuid[])
                    """,
                    (project_id, resolved_ids),
                )
                return list(cursor.fetchall())

    def list_feature_space_clusters(
        self, *, project_id: str, inference_run_id: str
    ) -> list[dict[str, Any]]:
        """Summarize run-local clusters with their strongest Pelagia ROI card."""

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH assigned AS (
                        SELECT *
                        FROM {self.schema}.clustering_evidence
                        WHERE project_id = %s
                          AND inference_run_id = %s
                          AND cluster_id IS NOT NULL
                    ), counts AS (
                        SELECT cluster_id, min(cluster_index) AS cluster_index,
                               count(*) AS roi_count,
                               avg(similarity) AS mean_similarity,
                               min(similarity) AS min_similarity,
                               max(similarity) AS max_similarity,
                               count(*) FILTER (WHERE novel OR abstained) AS novelty_count
                        FROM assigned
                        GROUP BY cluster_id
                    ), representatives AS (
                        SELECT DISTINCT ON (cluster_id)
                               cluster_id, refined_detection_id AS representative_detection_id,
                               similarity AS representative_similarity
                        FROM assigned
                        ORDER BY cluster_id, similarity DESC NULLS LAST, refined_detection_id
                    )
                    SELECT counts.*, representatives.representative_detection_id,
                           representatives.representative_similarity
                    FROM counts
                    JOIN representatives USING (cluster_id)
                    ORDER BY counts.roi_count DESC, counts.cluster_id
                    """,
                    (project_id, inference_run_id),
                )
                return list(cursor.fetchall())

    def list_feature_space_label_prototypes(
        self, *, project_id: str, inference_run_id: str
    ) -> list[dict[str, Any]]:
        """Summarize a classification run by its recorded label prototypes.

        These are model-provided prototype assignments, not self-supervised
        clusters and not human taxonomy assertions.  They remain scoped to the
        inference run and artifact that generated the classification evidence.
        """

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH assigned AS (
                        SELECT evidence.refined_detection_id,
                               evidence.prototype_class_index,
                               evidence.prototype_similarity,
                               coalesce(labels.display_name, labels.name,
                                        mappings.oracle_label_name,
                                        'Class ' || evidence.prototype_class_index::text)
                                   AS cluster_name
                        FROM {self.schema}.classification_evidence evidence
                        JOIN {self.schema}.classification_inference_runs runs
                          ON runs.id = evidence.inference_run_id
                        LEFT JOIN {self.schema}.model_class_mappings mappings
                          ON mappings.model_artifact_id = runs.model_artifact_id
                         AND mappings.class_index = evidence.prototype_class_index
                        LEFT JOIN {self.schema}.classification_labels labels
                          ON labels.id = mappings.project_label_id
                        WHERE evidence.project_id = %s
                          AND evidence.inference_run_id = %s
                          AND runs.project_id = %s
                          AND evidence.prototype_class_index IS NOT NULL
                    ), counts AS (
                        SELECT prototype_class_index,
                               max(cluster_name) AS cluster_name,
                               count(*) AS roi_count,
                               avg(prototype_similarity) AS mean_similarity,
                               min(prototype_similarity) AS min_similarity,
                               max(prototype_similarity) AS max_similarity
                        FROM assigned
                        GROUP BY prototype_class_index
                    ), representatives AS (
                        SELECT DISTINCT ON (prototype_class_index)
                               prototype_class_index,
                               refined_detection_id AS representative_detection_id,
                               prototype_similarity AS representative_similarity
                        FROM assigned
                        ORDER BY prototype_class_index,
                                 prototype_similarity DESC NULLS LAST,
                                 refined_detection_id
                    )
                    SELECT 'label-prototype:' || counts.prototype_class_index::text AS cluster_id,
                           counts.prototype_class_index AS cluster_index,
                           counts.cluster_name,
                           counts.roi_count,
                           counts.mean_similarity,
                           counts.min_similarity,
                           counts.max_similarity,
                           0::bigint AS novelty_count,
                           representatives.representative_detection_id,
                           representatives.representative_similarity
                    FROM counts
                    JOIN representatives USING (prototype_class_index)
                    ORDER BY counts.roi_count DESC, counts.prototype_class_index
                    """,
                    (project_id, inference_run_id, project_id),
                )
                return list(cursor.fetchall())

    def list_feature_space_cluster_members(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        cluster_id: str,
        limit: int,
        offset: int,
        minimum: float = -1.0,
    ) -> dict[str, Any]:
        """Page one run-local cluster without collapsing it into a taxonomy label."""

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT refined.id, refined.frame_id, refined.roi_index, refined.area,
                           CASE WHEN refined.metadata->'roi_measurements'->>'version' = '1'
                                     AND refined.metadata->'roi_measurements'->>'area_method' = 'opencv_external_contours'
                                THEN refined.area ELSE NULL END AS contour_area,
                           refined.roi_shape, refined.created_at,
                           assets.id AS asset_id, assets.filename AS asset_filename,
                           coalesce(labels.display_name, labels.name) AS label_display_name,
                           review.decision AS review_decision,
                           evidence.cluster_id, evidence.cluster_index,
                           evidence.similarity, evidence.novel, evidence.abstained,
                           count(*) OVER() AS total_count
                    FROM {self.schema}.clustering_evidence evidence
                    JOIN {self.schema}.detections_refined refined
                      ON refined.id = evidence.refined_detection_id
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_label_annotations annotation
                        WHERE annotation.refined_detection_id = refined.id
                          AND annotation.is_current
                        ORDER BY annotation.created_at DESC, annotation.id DESC
                        LIMIT 1
                    ) annotation ON true
                    LEFT JOIN {self.schema}.classification_labels labels
                      ON labels.id = annotation.label_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_annotation_reviews latest_review
                        WHERE latest_review.annotation_id = annotation.id
                        ORDER BY latest_review.created_at DESC, latest_review.id DESC
                        LIMIT 1
                    ) review ON true
                    WHERE evidence.project_id = %s
                      AND evidence.inference_run_id = %s
                      AND evidence.cluster_id = %s
                      AND evidence.similarity >= %s
                      AND assets.project_id = %s
                    ORDER BY evidence.similarity DESC NULLS LAST, refined.id
                    LIMIT %s OFFSET %s
                    """,
                    (project_id, inference_run_id, cluster_id, minimum, project_id, limit, offset),
                )
                rows = list(cursor.fetchall())
        return {
            "items": rows,
            "total": int(rows[0]["total_count"]) if rows else 0,
            "limit": limit,
            "offset": offset,
        }

    def list_feature_space_label_prototype_members(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        prototype_id: str,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Page one run-local classification label-prototype group."""

        prefix = "label-prototype:"
        if not prototype_id.startswith(prefix):
            raise ValueError("Label prototype ID must use the label-prototype:<class-index> form")
        try:
            prototype_class_index = int(prototype_id.removeprefix(prefix))
        except ValueError as exc:
            raise ValueError("Label prototype ID has an invalid class index") from exc
        if prototype_class_index < 0:
            raise ValueError("Label prototype class index must be non-negative")

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT refined.id, refined.frame_id, refined.roi_index, refined.area,
                           CASE WHEN refined.metadata->'roi_measurements'->>'version' = '1'
                                     AND refined.metadata->'roi_measurements'->>'area_method' = 'opencv_external_contours'
                                THEN refined.area ELSE NULL END AS contour_area,
                           refined.roi_shape, refined.created_at,
                           assets.id AS asset_id, assets.filename AS asset_filename,
                           coalesce(annotations_labels.display_name, annotations_labels.name)
                               AS label_display_name,
                           review.decision AS review_decision,
                           'label-prototype:' || evidence.prototype_class_index::text AS cluster_id,
                           evidence.prototype_class_index AS cluster_index,
                           coalesce(prototype_labels.display_name, prototype_labels.name,
                                    mappings.oracle_label_name,
                                    'Class ' || evidence.prototype_class_index::text)
                               AS cluster_name,
                           evidence.prototype_similarity AS similarity,
                           false AS novel,
                           false AS abstained,
                           count(*) OVER() AS total_count
                    FROM {self.schema}.classification_evidence evidence
                    JOIN {self.schema}.classification_inference_runs runs
                      ON runs.id = evidence.inference_run_id
                    JOIN {self.schema}.detections_refined refined
                      ON refined.id = evidence.refined_detection_id
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    LEFT JOIN {self.schema}.model_class_mappings mappings
                      ON mappings.model_artifact_id = runs.model_artifact_id
                     AND mappings.class_index = evidence.prototype_class_index
                    LEFT JOIN {self.schema}.classification_labels prototype_labels
                      ON prototype_labels.id = mappings.project_label_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_label_annotations annotation
                        WHERE annotation.refined_detection_id = refined.id
                          AND annotation.is_current
                        ORDER BY annotation.created_at DESC, annotation.id DESC
                        LIMIT 1
                    ) annotation ON true
                    LEFT JOIN {self.schema}.classification_labels annotations_labels
                      ON annotations_labels.id = annotation.label_id
                    LEFT JOIN LATERAL (
                        SELECT * FROM {self.schema}.roi_annotation_reviews latest_review
                        WHERE latest_review.annotation_id = annotation.id
                        ORDER BY latest_review.created_at DESC, latest_review.id DESC
                        LIMIT 1
                    ) review ON true
                    WHERE evidence.project_id = %s
                      AND evidence.inference_run_id = %s
                      AND runs.project_id = %s
                      AND evidence.prototype_class_index = %s
                      AND assets.project_id = %s
                    ORDER BY evidence.prototype_similarity DESC NULLS LAST, refined.id
                    LIMIT %s OFFSET %s
                    """,
                    (
                        project_id,
                        inference_run_id,
                        project_id,
                        prototype_class_index,
                        project_id,
                        limit,
                        offset,
                    ),
                )
                rows = list(cursor.fetchall())
        return {
            "items": rows,
            "total": int(rows[0]["total_count"]) if rows else 0,
            "limit": limit,
            "offset": offset,
        }

    def get_feature_space_cluster_assignment(
        self, *, project_id: str, inference_run_id: str, refined_detection_id: str
    ) -> dict[str, Any] | None:
        """Return the recorded run-local cluster for one ROI."""

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT cluster_id
                    FROM {self.schema}.clustering_evidence
                    WHERE project_id = %s
                      AND inference_run_id = %s
                      AND refined_detection_id = %s
                      AND cluster_id IS NOT NULL
                    """,
                    (project_id, inference_run_id, refined_detection_id),
                )
                return cursor.fetchone()

    def assign_curation_labels(
        self,
        *,
        project_id: str,
        roi_ids: Sequence[str],
        label_id: str,
        actor_user_id: str | None,
        actor_username: str,
        suggested_by_evidence_id: str | None = None,
        notes: str | None = None,
    ) -> list[dict[str, Any]]:
        created: list[dict[str, Any]] = []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT id FROM {self.schema}.classification_labels WHERE id = %s AND project_id = %s AND deprecated_at IS NULL",
                    (label_id, project_id),
                )
                if cursor.fetchone() is None:
                    raise KeyError(label_id)
                for roi_id in dict.fromkeys(roi_ids):
                    cursor.execute(
                        f"""
                        SELECT annotations.id
                        FROM {self.schema}.detections_refined refined
                        JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        LEFT JOIN {self.schema}.roi_label_annotations annotations
                          ON annotations.refined_detection_id = refined.id AND annotations.is_current
                        WHERE refined.id = %s AND assets.project_id = %s
                        FOR UPDATE OF refined
                        """,
                        (roi_id, project_id),
                    )
                    current = cursor.fetchone()
                    if current is None:
                        raise KeyError(roi_id)
                    if suggested_by_evidence_id is not None:
                        cursor.execute(
                            f"""
                            SELECT id FROM {self.schema}.classification_evidence
                            WHERE id = %s AND project_id = %s
                              AND refined_detection_id = %s
                            """,
                            (suggested_by_evidence_id, project_id, roi_id),
                        )
                        if cursor.fetchone() is None:
                            raise KeyError(suggested_by_evidence_id)
                    parent_id = current.get("id")
                    if parent_id:
                        cursor.execute(
                            f"UPDATE {self.schema}.roi_label_annotations SET is_current = false WHERE id = %s",
                            (parent_id,),
                        )
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.roi_label_annotations
                            (project_id, refined_detection_id, label_id, actor_user_id,
                             actor_username, parent_annotation_id,
                             suggested_by_evidence_id, notes)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                        (
                            project_id, roi_id, label_id, actor_user_id,
                            actor_username, parent_id, suggested_by_evidence_id, notes,
                        ),
                    )
                    assertion = cursor.fetchone()
                    assertion.pop("versioned_observation_id", None)
                    created.append(assertion)
            connection.commit()
        return created

    def review_curation_annotations(
        self,
        *,
        project_id: str,
        roi_ids: Sequence[str],
        decision: str,
        reviewer_user_id: str | None,
        reviewer_username: str,
        notes: str | None = None,
    ) -> list[dict[str, Any]]:
        reviews: list[dict[str, Any]] = []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                for roi_id in dict.fromkeys(roi_ids):
                    cursor.execute(
                        f"""
                        SELECT annotation.id
                        FROM {self.schema}.roi_label_annotations annotation
                        WHERE annotation.project_id = %s
                          AND annotation.refined_detection_id = %s
                          AND annotation.is_current
                          AND annotation.status <> 'deprecated'
                        """,
                        (project_id, roi_id),
                    )
                    annotation = cursor.fetchone()
                    if annotation is None:
                        raise KeyError(roi_id)
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.roi_annotation_reviews
                            (annotation_id, reviewer_user_id, reviewer_username,
                             decision, notes)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                        (
                            annotation["id"], reviewer_user_id, reviewer_username,
                            decision, notes,
                        ),
                    )
                    reviews.append(cursor.fetchone())
            connection.commit()
        return reviews

    def remove_curation_labels(
        self,
        *,
        project_id: str,
        roi_ids: Sequence[str],
        actor_username: str,
        notes: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retire current human assertions without deleting their audit history."""

        retired: list[dict[str, Any]] = []
        with self.connect() as connection:
            with connection.cursor() as cursor:
                for roi_id in dict.fromkeys(roi_ids):
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.roi_label_annotations
                        SET is_current = false,
                            status = 'deprecated',
                            metadata = metadata || %s::jsonb
                        WHERE project_id = %s
                          AND refined_detection_id = %s
                          AND is_current
                        RETURNING *
                        """,
                        (
                            json.dumps(
                                json_ready(
                                    {
                                        "retired_by": actor_username,
                                        "retired_notes": notes,
                                        "retired_at": datetime.now(timezone.utc).isoformat(),
                                    }
                                )
                            ),
                            project_id,
                            roi_id,
                        ),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise KeyError(roi_id)
                    retired.append(row)
            connection.commit()
        return retired

    def _classification_target_query(
        self,
        *,
        project_id: str,
        model_ref: str,
        evidence_kind: str = "classification",
        roi_ids: Sequence[str] = (),
        selection: Mapping[str, Any] | None = None,
    ) -> tuple[str, str, list[Any]]:
        """Build the shared target query used by previews, counts, and workers."""

        if evidence_kind not in {"classification", "clustering", "embedding"}:
            raise ValueError(f"Unsupported evidence kind: {evidence_kind}")
        evidence_table = {
            "classification": "classification_evidence",
            "clustering": "clustering_evidence",
            "embedding": "embedding_evidence",
        }[evidence_kind]

        filters = dict(selection or {})
        clauses = ["assets.project_id = %s", "refined.roi_payload_ref IS NOT NULL"]
        where_params: list[Any] = [project_id]
        if roi_ids:
            clauses.append("refined.id = ANY(%s::uuid[])")
            where_params.append(list(dict.fromkeys(roi_ids)))
        asset_ids = [str(value) for value in filters.get("asset_ids") or () if value]
        if asset_ids:
            clauses.append("assets.id = ANY(%s::uuid[])")
            where_params.append(list(dict.fromkeys(asset_ids)))
        collections = [str(value) for value in filters.get("collections") or () if value]
        if collections:
            clauses.append("assets.collections && %s::text[]")
            where_params.append(list(dict.fromkeys(collections)))

        annotation_state = str(filters.get("annotation_state") or "all")
        if annotation_state == "labeled":
            clauses.append("annotation.id IS NOT NULL AND annotation.status <> 'deprecated'")
        elif annotation_state == "unlabeled":
            clauses.append("(annotation.id IS NULL OR annotation.status = 'deprecated')")

        review_state = str(filters.get("review_state") or "all")
        if review_state == "unreviewed":
            clauses.append("annotation.id IS NOT NULL AND review.id IS NULL")
        elif review_state in {"verified", "rejected", "needs_review"}:
            clauses.append("review.decision = %s")
            where_params.append(review_state)

        label_id = filters.get("label_id")
        if label_id:
            if evidence_kind != "classification" and str(filters.get("label_source") or "any") != "human":
                raise ValueError("Non-classification evidence queries cannot filter by predicted label")
            label_source = str(filters.get("label_source") or "any")
            if label_source == "human":
                clauses.append("annotation.label_id = %s")
                where_params.append(str(label_id))
            elif label_source == "prediction":
                clauses.append("model_evidence.predicted_label_id = %s")
                where_params.append(str(label_id))
            else:
                clauses.append(
                    "(annotation.label_id = %s OR model_evidence.predicted_label_id = %s)"
                )
                where_params.extend([str(label_id), str(label_id)])

        evidence_state = str(filters.get("evidence_state") or "missing_model")
        if evidence_state == "missing_model":
            clauses.append("model_evidence.id IS NULL")
        elif evidence_state == "available_model":
            clauses.append("model_evidence.id IS NOT NULL")
        elif evidence_state == "missing_any":
            clauses.append(
                f"NOT EXISTS (SELECT 1 FROM {self.schema}.{evidence_table} any_evidence "
                "WHERE any_evidence.refined_detection_id = refined.id)"
            )
        elif evidence_state == "available_any":
            clauses.append(
                f"EXISTS (SELECT 1 FROM {self.schema}.{evidence_table} any_evidence "
                "WHERE any_evidence.refined_detection_id = refined.id)"
            )
        elif evidence_state == "disagreement":
            if evidence_kind != "classification":
                raise ValueError("Non-classification evidence does not have classification disagreement state")
            clauses.append(
                "model_evidence.id IS NOT NULL AND ((model_evidence.prototype_class_index IS NOT NULL AND "
                "model_evidence.prototype_class_index <> model_evidence.predicted_class_index) OR "
                "(model_evidence.knn_class_index IS NOT NULL AND "
                "model_evidence.knn_class_index <> model_evidence.predicted_class_index))"
            )

        min_area = filters.get("min_area")
        if min_area is not None:
            clauses.append("(refined.bbox_w::double precision * refined.bbox_h) >= %s")
            where_params.append(float(min_area))
        max_area = filters.get("max_area")
        if max_area is not None:
            clauses.append("(refined.bbox_w::double precision * refined.bbox_h) <= %s")
            where_params.append(float(max_area))
        search = str(filters.get("search") or "").strip()
        if search:
            token = f"%{search}%"
            clauses.append(
                "(refined.id::text ILIKE %s OR frames.id::text ILIKE %s OR assets.filename ILIKE %s)"
            )
            where_params.extend([token, token, token])

        joins = f"""
            LEFT JOIN LATERAL (
                SELECT * FROM {self.schema}.roi_label_annotations current_annotation
                WHERE current_annotation.refined_detection_id = refined.id
                  AND current_annotation.is_current
                ORDER BY current_annotation.created_at DESC, current_annotation.id DESC
                LIMIT 1
            ) annotation ON true
            LEFT JOIN LATERAL (
                SELECT * FROM {self.schema}.roi_annotation_reviews latest_review
                WHERE latest_review.annotation_id = annotation.id
                ORDER BY latest_review.created_at DESC, latest_review.id DESC
                LIMIT 1
            ) review ON true
            LEFT JOIN LATERAL (
                SELECT evidence.*
                FROM {self.schema}.{evidence_table} evidence
                JOIN {self.schema}.classification_inference_runs inference_run
                  ON inference_run.id = evidence.inference_run_id
                WHERE evidence.refined_detection_id = refined.id
                  AND inference_run.model_selector = %s
                ORDER BY evidence.created_at DESC, evidence.id DESC
                LIMIT 1
            ) model_evidence ON true
        """
        return joins, " AND ".join(clauses), [model_ref, *where_params]

    def list_classification_targets(
        self,
        *,
        project_id: str,
        model_ref: str,
        evidence_kind: str = "classification",
        roi_ids: Sequence[str] = (),
        selection: Mapping[str, Any] | None = None,
        after_created_at: datetime | None = None,
        after_id: str | None = None,
        limit: int = 128,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        joins, where, params = self._classification_target_query(
            project_id=project_id,
            model_ref=model_ref,
            evidence_kind=evidence_kind,
            roi_ids=roi_ids,
            selection=selection,
        )
        if after_created_at is not None and after_id:
            where += " AND (refined.created_at, refined.id) > (%s, %s::uuid)"
            params.extend([after_created_at, after_id])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT refined.*
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    {joins}
                    WHERE {where}
                    ORDER BY refined.created_at, refined.id
                    LIMIT %s OFFSET %s
                    """,
                    (*params, limit, offset),
                )
                return self._hydrate_detection_rows(cursor.fetchall(), cursor=cursor)

    def count_classification_targets(
        self,
        *,
        project_id: str,
        model_ref: str,
        evidence_kind: str = "classification",
        roi_ids: Sequence[str] = (),
        selection: Mapping[str, Any] | None = None,
    ) -> int:
        """Count the refined ROIs that can actually be sent for classification."""

        joins, where, params = self._classification_target_query(
            project_id=project_id,
            model_ref=model_ref,
            evidence_kind=evidence_kind,
            roi_ids=roi_ids,
            selection=selection,
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT count(*) AS target_count
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.frames frames ON frames.id = refined.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    {joins}
                    WHERE {where}
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
        return int((row or {}).get("target_count") or 0)

    def create_classification_inference_run(
        self,
        *,
        project_id: str,
        job_id: str | None,
        model_selector: str,
        evidence_kind: str = "classification",
        parameters: dict[str, Any] | None = None,
        artifact_id: str | None = None,
        artifact_fingerprint: str | None = None,
        output_schema_version: str | None = None,
    ) -> dict[str, Any]:
        pinned_contract = (artifact_id, artifact_fingerprint, output_schema_version)
        if any(pinned_contract) and not all(pinned_contract):
            raise ValueError(
                "Oracle V2 inference runs require artifact_id, artifact_fingerprint, "
                "and output_schema_version together."
            )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if job_id is not None:
                    cursor.execute(
                        f"""
                        SELECT *
                        FROM {self.schema}.classification_inference_runs
                        WHERE project_id = %s AND job_id = %s
                          AND oracle_artifact_id IS NOT NULL
                        FOR UPDATE
                        """,
                        (project_id, job_id),
                    )
                    existing = cursor.fetchone()
                    if existing is not None:
                        if any(
                            str(existing.get(column) or "") != str(value or "")
                            for column, value in (
                                ("oracle_artifact_id", artifact_id),
                                ("oracle_artifact_fingerprint_sha256", artifact_fingerprint),
                                ("oracle_output_schema_version", output_schema_version),
                            )
                        ):
                            raise ValueError(
                                "Inference job is already pinned to a different Oracle V2 contract."
                            )
                        connection.commit()
                        return existing
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.classification_inference_runs
                        (project_id, job_id, model_selector, evidence_kind, parameters,
                         oracle_artifact_id, oracle_artifact_fingerprint_sha256,
                         oracle_output_schema_version)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        project_id,
                        job_id,
                        model_selector,
                        evidence_kind,
                        json.dumps(json_ready(parameters or {})),
                        artifact_id,
                        artifact_fingerprint,
                        output_schema_version,
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def reserve_classification_inference_batch(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        request_id: str,
        batch_index: int,
        items: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Reserve an immutable V2 request correlation before sending its bytes.

        Retrying the same request ID must name exactly the same inputs.  The
        item ledger gives response handling a durable first-success boundary
        even if a client times out after Oracle Builder accepted it.
        """
        if not request_id:
            raise ValueError("request_id is required")
        if batch_index < 0:
            raise ValueError("batch_index must be non-negative")
        normalized = [
            {
                "refined_detection_id": str(item["refined_detection_id"]),
                "item_id": str(item["item_id"]),
                "input_sha256": str(item["input_sha256"]),
            }
            for item in items
        ]
        if not normalized:
            raise ValueError("An inference batch must contain at least one item")
        if len({item["item_id"] for item in normalized}) != len(normalized):
            raise ValueError("Inference batch item_id values must be unique")
        if len({item["refined_detection_id"] for item in normalized}) != len(normalized):
            raise ValueError("Inference batch refined_detection_id values must be unique")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id FROM {self.schema}.classification_inference_runs
                    WHERE id = %s AND project_id = %s
                    """,
                    (inference_run_id, project_id),
                )
                if cursor.fetchone() is None:
                    raise KeyError(inference_run_id)
                cursor.execute(
                    f"""
                    SELECT count(*) AS count
                    FROM {self.schema}.detections_refined refined
                    JOIN {self.schema}.runs run ON run.id = refined.run_id
                    WHERE run.project_id = %s
                      AND refined.id = ANY(%s::uuid[])
                    """,
                    (
                        project_id,
                        [item["refined_detection_id"] for item in normalized],
                    ),
                )
                if int(cursor.fetchone()["count"]) != len(normalized):
                    raise ValueError(
                        "Inference batch items must belong to the inference run project."
                    )
                cursor.execute(
                    f"""
                    SELECT * FROM {self.schema}.classification_inference_batches
                    WHERE inference_run_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (inference_run_id, request_id),
                )
                batch = cursor.fetchone()
                if batch is None:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.classification_inference_batches
                            (project_id, inference_run_id, request_id, batch_index)
                        VALUES (%s, %s, %s, %s)
                        RETURNING *
                        """,
                        (project_id, inference_run_id, request_id, batch_index),
                    )
                    batch = cursor.fetchone()
                    cursor.executemany(
                        f"""
                        INSERT INTO {self.schema}.classification_inference_batch_items
                            (project_id, inference_run_id, batch_id, refined_detection_id,
                             item_id, input_sha256)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                project_id, inference_run_id, batch["id"],
                                item["refined_detection_id"], item["item_id"],
                                item["input_sha256"],
                            )
                            for item in normalized
                        ],
                    )
                else:
                    if int(batch["batch_index"]) != batch_index:
                        raise ValueError("request_id is already reserved for another batch index")
                    cursor.execute(
                        f"""
                        SELECT refined_detection_id::text, item_id, input_sha256
                        FROM {self.schema}.classification_inference_batch_items
                        WHERE batch_id = %s
                        ORDER BY item_id
                        """,
                        (batch["id"],),
                    )
                    existing_items = list(cursor.fetchall())
                    expected_items = sorted(normalized, key=lambda item: item["item_id"])
                    if existing_items != expected_items:
                        raise ValueError("request_id is already reserved for different inference inputs")
            connection.commit()
        return batch

    def complete_classification_inference_batch(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        request_id: str,
        results: Sequence[Mapping[str, Any]],
        error: str | None = None,
        _connection=None,
    ) -> dict[str, Any]:
        """Record V2 outcomes while preserving the first successful item result.

        Oracle Builder may report a retryable per-item failure.  A later
        success supersedes that failure, but an existing success is immutable.
        """
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT * FROM {self.schema}.classification_inference_batches
                    WHERE project_id = %s AND inference_run_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (project_id, inference_run_id, request_id),
                )
                batch = cursor.fetchone()
                if batch is None:
                    raise KeyError(request_id)
                for result in results:
                    status = str(result["status"])
                    if status not in {"succeeded", "failed"}:
                        raise ValueError("Inference item status must be succeeded or failed")
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.classification_inference_batch_items
                        SET status = %s, detail = %s::jsonb, completed_at = NOW()
                        WHERE batch_id = %s
                          AND item_id = %s
                          AND refined_detection_id = %s
                          AND input_sha256 = %s
                          AND status <> 'succeeded'
                        """,
                        (
                            status, json.dumps(json_ready(result.get("detail") or {})),
                            batch["id"], str(result["item_id"]),
                            str(result["refined_detection_id"]), str(result["input_sha256"]),
                        ),
                    )
                    if cursor.rowcount == 0:
                        cursor.execute(
                            f"""
                            SELECT id FROM {self.schema}.classification_inference_batch_items
                            WHERE batch_id = %s
                              AND item_id = %s
                              AND refined_detection_id = %s
                              AND input_sha256 = %s
                            """,
                            (
                                batch["id"], str(result["item_id"]),
                                str(result["refined_detection_id"]), str(result["input_sha256"]),
                            ),
                        )
                        if cursor.fetchone() is None:
                            raise ValueError(
                                "Inference result does not match a reserved batch item."
                            )
                cursor.execute(
                    f"""
                    SELECT count(*) FILTER (WHERE status = 'reserved') AS reserved_count,
                           count(*) FILTER (WHERE status = 'failed') AS failed_count
                    FROM {self.schema}.classification_inference_batch_items
                    WHERE batch_id = %s
                    """,
                    (batch["id"],),
                )
                counts = cursor.fetchone()
                if int(counts["reserved_count"]) == 0:
                    status = "failed" if int(counts["failed_count"]) else "complete"
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.classification_inference_batches
                        SET status = %s, error_detail = %s, completed_at = NOW()
                        WHERE id = %s
                        RETURNING *
                        """,
                        (status, error, batch["id"]),
                    )
                    batch = cursor.fetchone()
        return batch

    def list_classification_inference_batches(
        self,
        *,
        project_id: str,
        inference_run_id: str,
    ) -> list[dict[str, Any]]:
        """Return the project-scoped V2 batch ledger needed for exact job resume."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT batch.*,
                           coalesce(
                               jsonb_agg(
                                   jsonb_build_object(
                                       'refined_detection_id', item.refined_detection_id::text,
                                       'item_id', item.item_id,
                                       'input_sha256', item.input_sha256,
                                       'status', item.status,
                                       'detail', item.detail,
                                       'completed_at', item.completed_at
                                   )
                                   ORDER BY item.item_id
                               ) FILTER (WHERE item.id IS NOT NULL),
                               '[]'::jsonb
                           ) AS items
                    FROM {self.schema}.classification_inference_batches batch
                    LEFT JOIN {self.schema}.classification_inference_batch_items item
                      ON item.batch_id = batch.id
                    WHERE batch.project_id = %s
                      AND batch.inference_run_id = %s
                    GROUP BY batch.id
                    ORDER BY batch.batch_index, batch.created_at, batch.id
                    """,
                    (project_id, inference_run_id),
                )
                return list(cursor.fetchall())

    def _ensure_classification_artifact(
        self,
        cursor,
        *,
        project_id: str,
        model: dict[str, Any],
        probabilities: Sequence[dict[str, Any]],
    ) -> tuple[str, dict[int, str]]:
        cursor.execute(
            f"""
            INSERT INTO {self.schema}.model_artifacts
                (project_id, artifact_id, run_id, artifact_fingerprint,
                 task, architecture, contract_version, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (project_id, artifact_id) DO UPDATE SET
                run_id = EXCLUDED.run_id,
                architecture = EXCLUDED.architecture,
                contract_version = EXCLUDED.contract_version
            WHERE {self.schema}.model_artifacts.artifact_fingerprint IS NOT DISTINCT FROM EXCLUDED.artifact_fingerprint
            RETURNING id
            """,
            (
                project_id,
                model["artifact_id"],
                model.get("run_id"),
                model.get("artifact_fingerprint"),
                model.get("task", "classification"),
                model.get("architecture"),
                model.get("contract_version"),
                json.dumps(json_ready(model)),
            ),
        )
        artifact_row = cursor.fetchone()
        if artifact_row is None:
            raise ValueError("Oracle artifact ID is already registered with a different fingerprint")
        artifact_row_id = str(artifact_row["id"])
        mappings: dict[int, str] = {}
        for probability in probabilities:
            class_index = int(probability["class_index"])
            oracle_name = str(probability.get("label_name") or f"class-{class_index}")
            cursor.execute(
                f"""
                INSERT INTO {self.schema}.classification_labels
                    (project_id, name, display_name, metadata)
                VALUES (%s, %s, %s, %s::jsonb)
                ON CONFLICT (project_id, name) DO UPDATE SET
                    display_name = coalesce({self.schema}.classification_labels.display_name, EXCLUDED.display_name)
                RETURNING id
                """,
                (
                    project_id,
                    oracle_name,
                    oracle_name,
                    json.dumps(
                        {
                            "source": "oracle_builder",
                            "oracle_label_id": probability.get("label_id"),
                        }
                    ),
                ),
            )
            project_label_id = str(cursor.fetchone()["id"])
            mappings[class_index] = project_label_id
            cursor.execute(
                f"""
                INSERT INTO {self.schema}.model_class_mappings
                    (model_artifact_id, class_index, oracle_label_id,
                     oracle_label_name, project_label_id)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (model_artifact_id, class_index) DO UPDATE SET
                    oracle_label_id = EXCLUDED.oracle_label_id,
                    oracle_label_name = EXCLUDED.oracle_label_name,
                    project_label_id = EXCLUDED.project_label_id
                """,
                (
                    artifact_row_id,
                    class_index,
                    probability.get("label_id"),
                    oracle_name,
                    project_label_id,
                ),
            )
        return artifact_row_id, mappings

    def prepare_classification_evidence_context(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        model: dict[str, Any],
        probabilities: Sequence[dict[str, Any]],
    ) -> ClassificationEvidenceContext:
        """Resolve the invariant model catalog rows once for an inference run."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                artifact_row_id, mappings = self._ensure_classification_artifact(
                    cursor,
                    project_id=project_id,
                    model=model,
                    probabilities=probabilities,
                )
                cursor.execute(
                    f"UPDATE {self.schema}.classification_inference_runs SET model_artifact_id = %s WHERE id = %s",
                    (artifact_row_id, inference_run_id),
                )
            connection.commit()
        return ClassificationEvidenceContext(
            project_id=project_id,
            inference_run_id=inference_run_id,
            model_artifact_id=artifact_row_id,
            class_label_ids=mappings,
        )

    def _ensure_evidence_artifact(
        self,
        cursor,
        *,
        project_id: str,
        model: dict[str, Any],
    ) -> str:
        """Register a non-classification evidence model without inventing labels."""

        cursor.execute(
            f"""
            INSERT INTO {self.schema}.model_artifacts
                (project_id, artifact_id, run_id, artifact_fingerprint,
                 task, architecture, contract_version, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (project_id, artifact_id) DO UPDATE SET
                run_id = EXCLUDED.run_id,
                architecture = EXCLUDED.architecture,
                contract_version = EXCLUDED.contract_version,
                metadata = {self.schema}.model_artifacts.metadata || EXCLUDED.metadata
            WHERE {self.schema}.model_artifacts.artifact_fingerprint IS NOT DISTINCT FROM EXCLUDED.artifact_fingerprint
            RETURNING id
            """,
            (
                project_id,
                model["artifact_id"],
                model.get("run_id"),
                model.get("artifact_fingerprint"),
                model.get("task", "clustering"),
                model.get("architecture"),
                model.get("contract_version"),
                json.dumps(json_ready(model)),
            ),
        )
        artifact_row = cursor.fetchone()
        if artifact_row is None:
            raise ValueError("Oracle artifact ID is already registered with a different fingerprint")
        return str(artifact_row["id"])

    def prepare_clustering_evidence_context(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        model: dict[str, Any],
    ) -> ClusteringEvidenceContext:
        """Resolve the immutable Oracle artifact for a clustering run."""

        with self.connect() as connection:
            with connection.cursor() as cursor:
                artifact_row_id = self._ensure_evidence_artifact(
                    cursor, project_id=project_id, model=model
                )
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.classification_inference_runs
                    SET model_artifact_id = %s
                    WHERE id = %s
                    """,
                    (artifact_row_id, inference_run_id),
                )
            connection.commit()
        return ClusteringEvidenceContext(
            project_id=project_id,
            inference_run_id=inference_run_id,
            model_artifact_id=artifact_row_id,
        )

    def _validate_completed_inference_batch(
        self,
        cursor,
        *,
        project_id: str,
        inference_run_id: str,
        request_id: str,
        refined_detection_ids: Sequence[str],
    ) -> None:
        """Ensure a V2 evidence write follows recorded successful item results."""
        cursor.execute(
            f"""
            SELECT item.refined_detection_id::text
            FROM {self.schema}.classification_inference_batch_items item
            JOIN {self.schema}.classification_inference_batches batch
              ON batch.id = item.batch_id
            WHERE batch.project_id = %s
              AND batch.inference_run_id = %s
              AND batch.request_id = %s
              AND item.status = 'succeeded'
              AND item.refined_detection_id = ANY(%s::uuid[])
            """,
            (project_id, inference_run_id, request_id, list(refined_detection_ids)),
        )
        completed = {str(row["refined_detection_id"]) for row in cursor.fetchall()}
        expected = {str(value) for value in refined_detection_ids}
        if completed != expected:
            raise ValueError(
                "Evidence may only be stored for successful, reserved Oracle V2 batch items."
            )

    def store_clustering_evidence_batch(
        self,
        *,
        evidence_context: ClusteringEvidenceContext,
        records: Sequence[dict[str, Any]],
        batch_request_id: str | None = None,
        _connection=None,
    ) -> list[dict[str, Any]]:
        """Persist Oracle Builder's per-ROI clustering packets idempotently."""

        if not records:
            return []
        values: list[tuple[Any, ...]] = []
        for record in records:
            packet = dict(record.get("evidence_packet") or {})
            decision = dict(packet.get("decision") or {})
            values.append(
                (
                    evidence_context.project_id,
                    str(record["refined_detection_id"]),
                    evidence_context.inference_run_id,
                    evidence_context.model_artifact_id,
                    record.get("embedding_payload_ref"),
                    record.get("embedding_dtype"),
                    json.dumps(list(record.get("embedding_shape") or [])),
                    record.get("embedding_sha256"),
                    decision.get("cluster_index"),
                    decision.get("cluster_id"),
                    decision.get("similarity"),
                    decision.get("similarity_floor"),
                    decision.get("novelty_similarity_threshold"),
                    decision.get("novel"),
                    decision.get("abstained"),
                    json.dumps(json_ready(packet.get("clusters") or [])),
                    json.dumps(json_ready(packet.get("nearest_neighbors") or [])),
                    json.dumps(json_ready(packet)),
                    json.dumps(json_ready(record.get("oracle_result") or {})),
                )
            )
        columns = """
            project_id, refined_detection_id, inference_run_id, model_artifact_id,
            embedding_payload_ref, embedding_dtype, embedding_shape, embedding_sha256,
            cluster_index, cluster_id, similarity, similarity_floor,
            novelty_similarity_threshold, novel, abstained, candidate_clusters,
            nearest_neighbors, evidence_packet, oracle_result
        """
        placeholders = "(" + ", ".join(
            ["%s"] * 6 + ["%s::jsonb"] + ["%s"] * 8 + ["%s::jsonb"] * 4
        ) + ")"
        sql_text = f"""
            INSERT INTO {self.schema}.clustering_evidence ({columns})
            VALUES {", ".join(placeholders for _ in values)}
            ON CONFLICT (inference_run_id, refined_detection_id) DO NOTHING
            RETURNING id, refined_detection_id
        """
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if batch_request_id is not None:
                    self._validate_completed_inference_batch(
                        cursor,
                        project_id=evidence_context.project_id,
                        inference_run_id=evidence_context.inference_run_id,
                        request_id=batch_request_id,
                        refined_detection_ids=[str(record["refined_detection_id"]) for record in records],
                    )
                cursor.execute(sql_text, tuple(value for row in values for value in row))
                rows = cursor.fetchall()
        return rows

    def prepare_embedding_evidence_context(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        model: dict[str, Any],
    ) -> EmbeddingEvidenceContext:
        """Resolve the immutable Oracle artifact for an embedding run."""

        with self.connect() as connection:
            with connection.cursor() as cursor:
                artifact_row_id = self._ensure_evidence_artifact(
                    cursor, project_id=project_id, model=model
                )
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.classification_inference_runs
                    SET model_artifact_id = %s
                    WHERE id = %s
                    """,
                    (artifact_row_id, inference_run_id),
                )
            connection.commit()
        return EmbeddingEvidenceContext(
            project_id=project_id,
            inference_run_id=inference_run_id,
            model_artifact_id=artifact_row_id,
        )

    def store_embedding_evidence_batch(
        self,
        *,
        evidence_context: EmbeddingEvidenceContext,
        records: Sequence[dict[str, Any]],
        batch_request_id: str | None = None,
        _connection=None,
    ) -> list[dict[str, Any]]:
        """Persist Oracle Builder embedding-model results idempotently."""

        if not records:
            return []
        values = [
            (
                evidence_context.project_id,
                str(record["refined_detection_id"]),
                evidence_context.inference_run_id,
                evidence_context.model_artifact_id,
                record["embedding_payload_ref"],
                record["embedding_dtype"],
                json.dumps(list(record["embedding_shape"])),
                record["embedding_sha256"],
                record["embedding_normalized"],
                json.dumps(json_ready(record.get("output") or {})),
                json.dumps(json_ready(record.get("oracle_result") or {})),
            )
            for record in records
        ]
        columns = """
            project_id, refined_detection_id, inference_run_id, model_artifact_id,
            embedding_payload_ref, embedding_dtype, embedding_shape, embedding_sha256,
            embedding_normalized, output, oracle_result
        """
        placeholder = "(" + ", ".join(["%s"] * 6 + ["%s::jsonb"] + ["%s"] * 2 + ["%s::jsonb"] * 2) + ")"
        sql_text = f"""
            INSERT INTO {self.schema}.embedding_evidence ({columns})
            VALUES {", ".join(placeholder for _ in values)}
            ON CONFLICT (inference_run_id, refined_detection_id) DO NOTHING
            RETURNING id, refined_detection_id
        """
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if batch_request_id is not None:
                    self._validate_completed_inference_batch(
                        cursor,
                        project_id=evidence_context.project_id,
                        inference_run_id=evidence_context.inference_run_id,
                        request_id=batch_request_id,
                        refined_detection_ids=[str(record["refined_detection_id"]) for record in records],
                    )
                cursor.execute(sql_text, tuple(value for row in values for value in row))
                rows = cursor.fetchall()
        return rows

    def store_classification_evidence_batch(
        self,
        *,
        evidence_context: ClassificationEvidenceContext,
        records: Sequence[dict[str, Any]],
        batch_request_id: str | None = None,
        _connection=None,
    ) -> list[dict[str, Any]]:
        """Persist one Oracle response batch in one database transaction.

        ``records`` contain only values that vary by ROI.  Model catalog rows and
        class mappings are provided by ``evidence_context`` and are never written
        again here.  The method remains idempotent for a run/ROI pair.
        """
        if not records:
            return []

        values: list[tuple[Any, ...]] = []
        neighbors_by_detection: dict[str, list[tuple[Any, ...]]] = {}
        for record in records:
            output = dict(record["output"])
            probabilities = list(output.get("probabilities") or [])
            decision = dict(output.get("decision") or {})
            packet = dict(output.get("evidence") or {})
            prototype = dict(packet.get("prototype") or {})
            knn = dict(packet.get("knn") or {})
            probability_values = sorted(
                (float(value.get("probability") or 0.0) for value in probabilities),
                reverse=True,
            )
            entropy = -sum(value * math.log(value) for value in probability_values if value > 0)
            margin = (
                probability_values[0] - probability_values[1]
                if len(probability_values) > 1
                else (probability_values[0] if probability_values else 0.0)
            )
            predicted_class_index = decision.get("class_index")
            prototype_class = prototype.get("predicted_class")
            knn_class = knn.get("strongest_label")
            prototype_similarities = prototype.get("similarities") or {}
            weighted_support = knn.get("weighted_label_support") or {}
            refined_detection_id = str(record["refined_detection_id"])
            values.append(
                (
                    evidence_context.project_id,
                    refined_detection_id,
                    evidence_context.inference_run_id,
                    evidence_context.class_label_ids.get(int(predicted_class_index))
                    if predicted_class_index is not None
                    else None,
                    predicted_class_index,
                    decision.get("label_name"),
                    max(probability_values) if probability_values else None,
                    entropy,
                    margin,
                    prototype_class,
                    prototype_similarities.get(str(prototype_class)) if prototype_class is not None else None,
                    prototype.get("similarity_margin"),
                    knn_class,
                    knn.get("label_agreement"),
                    weighted_support.get(str(knn_class)) if knn_class is not None else None,
                    knn.get("label_support_margin"),
                    record.get("embedding_payload_ref"),
                    record.get("embedding_dtype"),
                    json.dumps(list(record.get("embedding_shape") or [])),
                    record.get("embedding_sha256"),
                    json.dumps(json_ready(probabilities)),
                    json.dumps(json_ready(packet)),
                    json.dumps(json_ready(record.get("oracle_result") or {})),
                )
            )
            label_names = {
                value.get("class_index"): value.get("label_name") for value in probabilities
            }
            neighbors_by_detection[refined_detection_id] = [
                (
                    rank,
                    str(neighbor["uuid"]),
                    neighbor.get("label"),
                    label_names.get(neighbor.get("label")),
                    neighbor.get("similarity"),
                )
                for rank, neighbor in enumerate(knn.get("neighbors") or [])
            ]

        columns = """
            project_id, refined_detection_id, inference_run_id,
            predicted_label_id, predicted_class_index, predicted_label_name,
            confidence, entropy, probability_margin,
            prototype_class_index, prototype_similarity, prototype_margin,
            knn_class_index, knn_agreement, knn_weighted_support, knn_margin,
            embedding_payload_ref, embedding_dtype, embedding_shape,
            embedding_sha256, probabilities, evidence_packet, oracle_result
        """
        row_placeholder = "(" + ", ".join(
            ["%s"] * 18 + ["%s::jsonb", "%s", "%s::jsonb", "%s::jsonb", "%s::jsonb"]
        ) + ")"
        evidence_sql = f"""
            INSERT INTO {self.schema}.classification_evidence ({columns})
            VALUES {", ".join(row_placeholder for _ in values)}
            ON CONFLICT (inference_run_id, refined_detection_id) DO NOTHING
            RETURNING id, refined_detection_id
        """
        parameters = tuple(value for row in values for value in row)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if batch_request_id is not None:
                    self._validate_completed_inference_batch(
                        cursor,
                        project_id=evidence_context.project_id,
                        inference_run_id=evidence_context.inference_run_id,
                        request_id=batch_request_id,
                        refined_detection_ids=[str(record["refined_detection_id"]) for record in records],
                    )
                cursor.execute(evidence_sql, parameters)
                evidence_rows = cursor.fetchall()
                evidence_ids = [row["id"] for row in evidence_rows]
                cursor.execute(
                    f"DELETE FROM {self.schema}.classification_evidence_neighbors WHERE evidence_id = ANY(%s)",
                    (evidence_ids,),
                )
                evidence_ids_by_detection = {
                    str(row["refined_detection_id"]): row["id"] for row in evidence_rows
                }
                neighbor_values = [
                    (evidence_ids_by_detection[detection_id], *neighbor)
                    for detection_id, neighbors in neighbors_by_detection.items()
                    for neighbor in neighbors
                ]
                if neighbor_values:
                    neighbor_placeholder = "(" + ", ".join(["%s"] * 6) + ")"
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.classification_evidence_neighbors
                            (evidence_id, rank, exemplar_id, class_index, label_name, similarity)
                        VALUES {", ".join(neighbor_placeholder for _ in neighbor_values)}
                        """,
                        tuple(value for row in neighbor_values for value in row),
                    )
        return evidence_rows

    def finalize_classification_inference_batch(
        self,
        *,
        project_id: str,
        inference_run_id: str,
        request_id: str,
        evidence_kind: str,
        results: Sequence[Mapping[str, Any]],
        classification_context: ClassificationEvidenceContext | None = None,
        classification_records: Sequence[dict[str, Any]] = (),
        embedding_context: EmbeddingEvidenceContext | None = None,
        embedding_records: Sequence[dict[str, Any]] = (),
        clustering_context: ClusteringEvidenceContext | None = None,
        clustering_records: Sequence[dict[str, Any]] = (),
        error: str | None = None,
    ) -> dict[str, Any]:
        """Atomically commit V2 item outcomes and their durable evidence.

        A successful ledger item is a recovery boundary: once visible, its
        primary evidence row must also be visible.  Evidence inserts keep their
        run/ROI uniqueness constraint, so retries preserve the first committed
        scientific result even if Oracle produces a different later response.
        """

        if evidence_kind not in {"classification", "embedding", "clustering"}:
            raise ValueError("Unsupported inference evidence kind")

        result_item_ids = [str(result["item_id"]) for result in results]
        result_detection_ids = [str(result["refined_detection_id"]) for result in results]
        if len(result_item_ids) != len(set(result_item_ids)) or len(result_detection_ids) != len(
            set(result_detection_ids)
        ):
            raise ValueError("An inference batch contains duplicate item outcomes")
        successful_ids = {
            str(result["refined_detection_id"])
            for result in results
            if str(result["status"]) == "succeeded"
        }

        def record_ids(records: Sequence[dict[str, Any]]) -> set[str]:
            ids = [str(record["refined_detection_id"]) for record in records]
            if len(ids) != len(set(ids)):
                raise ValueError("An inference batch contains duplicate evidence records")
            return set(ids)

        class_ids = record_ids(classification_records)
        embedding_ids = record_ids(embedding_records)
        cluster_ids = record_ids(clustering_records)
        primary_ids = {
            "classification": class_ids,
            "embedding": embedding_ids,
            "clustering": cluster_ids,
        }[evidence_kind]
        if primary_ids != successful_ids:
            raise ValueError(
                "Every successful inference item must have exactly one primary evidence record."
            )
        if not (class_ids | embedding_ids | cluster_ids).issubset(successful_ids):
            raise ValueError("Evidence records may only be supplied for successful items")

        contexts_and_records = (
            (classification_context, classification_records),
            (embedding_context, embedding_records),
            (clustering_context, clustering_records),
        )
        for evidence_context, records in contexts_and_records:
            if records and evidence_context is None:
                raise ValueError("Evidence records require their prepared evidence context")
            if evidence_context is not None and (
                evidence_context.project_id != project_id
                or evidence_context.inference_run_id != inference_run_id
            ):
                raise ValueError("Evidence context does not match the project-scoped inference run")

        with self.connect() as connection:
            try:
                batch = self.complete_classification_inference_batch(
                    project_id=project_id,
                    inference_run_id=inference_run_id,
                    request_id=request_id,
                    results=results,
                    error=error,
                    _connection=connection,
                )
                if classification_records:
                    self.store_classification_evidence_batch(
                        evidence_context=classification_context,
                        records=classification_records,
                        batch_request_id=request_id,
                        _connection=connection,
                    )
                if embedding_records:
                    self.store_embedding_evidence_batch(
                        evidence_context=embedding_context,
                        records=embedding_records,
                        batch_request_id=request_id,
                        _connection=connection,
                    )
                if clustering_records:
                    self.store_clustering_evidence_batch(
                        evidence_context=clustering_context,
                        records=clustering_records,
                        batch_request_id=request_id,
                        _connection=connection,
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def complete_classification_inference_run(
        self,
        inference_run_id: str,
        *,
        status: str,
        metadata: dict[str, Any] | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.classification_inference_runs runs
                    SET status = %s, metadata = metadata || %s::jsonb,
                        completed_at = NOW()
                    WHERE runs.id = %s
                      AND (
                          %s::text IS NULL
                          OR EXISTS (
                              SELECT 1 FROM {self.schema}.processing_jobs jobs
                              WHERE jobs.id = runs.job_id
                                AND jobs.worker_id = %s
                                AND jobs.lease_token = %s::uuid
                                AND jobs.status IN ('leased', 'working')
                          )
                      )
                    RETURNING *
                    """,
                    (
                        status, json.dumps(json_ready(metadata or {})), inference_run_id,
                        worker_id, worker_id, lease_token,
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def _job_frame_status_ids(
        self,
        cursor,
        *,
        project_id: str,
        stage: str,
        payload_frame_ids: Sequence[str],
        payload_detection_ids: Sequence[str],
    ) -> list[str]:
        if stage in {
            PipelineStage.PREPROCESS_FRAMES.value,
            PipelineStage.SEGMENT.value,
        }:
            return list(dict.fromkeys(str(frame_id) for frame_id in payload_frame_ids if frame_id))
        if stage != PipelineStage.ROI_REFINEMENT.value or not payload_detection_ids:
            return []
        cursor.execute(
            f"""
            SELECT DISTINCT detections.frame_id
            FROM {self.schema}.detection_candidate detections
            JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
            JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
            WHERE assets.project_id = %s
              AND detections.id = ANY(%s::uuid[])
            ORDER BY detections.frame_id
            """,
            (project_id, [str(detection_id) for detection_id in payload_detection_ids]),
        )
        return [str(row["frame_id"]) for row in cursor.fetchall()]

    def _ensure_frame_status_rows_in_cursor(
        self,
        cursor,
        *,
        project_id: str,
        frame_ids: Sequence[str],
    ) -> None:
        if not frame_ids:
            return
        cursor.execute(
            f"""
            INSERT INTO {self.schema}.frame_processing_status
                (project_id, frame_id, asset_id, run_id, frame_index, collections,
                 refinement_queue_candidate_count, refinement_queue_refined_candidate_count, updated_at)
            SELECT
                assets.project_id,
                frames.id,
                frames.asset_id,
                frames.run_id,
                frames.frame_index,
                assets.collections,
                CASE WHEN NOT EXISTS (SELECT 1 FROM {self.schema}.detection_candidate d WHERE d.frame_id = frames.id) THEN 0 END,
                CASE WHEN NOT EXISTS (SELECT 1 FROM {self.schema}.detection_candidate d WHERE d.frame_id = frames.id) THEN 0 END,
                NOW()
            FROM {self.schema}.frames frames
            JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
            WHERE assets.project_id = %s
              AND frames.id = ANY(%s::uuid[])
            ON CONFLICT (project_id, frame_id) DO UPDATE SET
                asset_id = EXCLUDED.asset_id,
                run_id = EXCLUDED.run_id,
                frame_index = EXCLUDED.frame_index,
                collections = EXCLUDED.collections,
                updated_at = NOW()
            """,
            (project_id, [str(frame_id) for frame_id in frame_ids]),
        )

    def _upsert_frame_stage_status_in_cursor(
        self,
        cursor,
        *,
        project_id: str,
        frame_ids: Sequence[str],
        stage: str,
        status: str,
        job_id: str | None = None,
    ) -> None:
        if not frame_ids:
            return
        normalized_status = self._normalize_frame_processing_status(status)
        stage_map = {
            PipelineStage.PREPROCESS_FRAMES.value: (
                "preprocessing_status",
                "preprocessing_job_id",
                "preprocessing_completed_at",
            ),
            PipelineStage.SEGMENT.value: (
                "candidate_detection_status",
                "candidate_detection_job_id",
                "candidate_detection_completed_at",
            ),
            PipelineStage.ROI_REFINEMENT.value: (
                "roi_refinement_status",
                "roi_refinement_job_id",
                "roi_refinement_completed_at",
            ),
        }
        if stage not in stage_map:
            return
        status_column, job_column, completed_column = stage_map[stage]
        completed_value = datetime.now(timezone.utc) if normalized_status == JobStatus.SUCCEEDED.value else None
        self._ensure_frame_status_rows_in_cursor(cursor, project_id=project_id, frame_ids=frame_ids)
        cursor.execute(
            f"""
            UPDATE {self.schema}.frame_processing_status
            SET
                {status_column} = %s,
                {job_column} = %s,
                {completed_column} = %s,
                updated_at = NOW()
            WHERE project_id = %s
              AND frame_id = ANY(%s::uuid[])
            """,
            (
                normalized_status,
                job_id,
                completed_value,
                project_id,
                [str(frame_id) for frame_id in frame_ids],
            ),
        )

    def _touch_processing_status_snapshot_in_cursor(self, cursor, *, project_id: str) -> None:
        cursor.execute(
            f"""
            UPDATE {self.schema}.project_processing_status_snapshots
            SET status_version = status_version + 1,
                updated_at = NOW()
            WHERE project_id = %s
              AND session_id IS NULL
            RETURNING id
            """,
            (project_id,),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                f"""
                INSERT INTO {self.schema}.project_processing_status_snapshots
                    (project_id, session_id, status_version, updated_at, summary)
                VALUES (%s, NULL, 1, NOW(), '{{}}'::jsonb)
                """,
                (project_id,),
            )

    def _assert_project_assets_open_in_cursor(
        self, cursor, project_id: str, *, operation: str,
    ) -> None:
        """Lock the lifecycle boundary in the writer transaction.

        Migration 0061 also installs publication triggers. This explicit guard
        rejects new work before queue mutation and gives API/CLI callers a stable
        application error while the trigger remains the bypass protection.
        """
        cursor.execute(
            f"""SELECT state FROM {self.schema}.project_asset_lifecycle
            WHERE project_id = %s FOR SHARE""",
            (project_id,),
        )
        lifecycle = cursor.fetchone()
        if lifecycle is not None and lifecycle["state"] != "open":
            raise ProjectAssetsFinalized(
                f"Project assets are {lifecycle['state']}; thaw them before attempting to {operation}."
            )

    def create_job(
        self,
        stage: PipelineStage | str,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        status: JobStatus | str = JobStatus.QUEUED,
        priority: int | None = None,
        max_attempts: int | None = None,
        payload: dict[str, Any] | None = None,
        depends_on: Sequence[str] | None = None,
        summary: str | None = None,
        progress: dict[str, Any] | None = None,
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
        idempotency_key: str | None = None,
        _connection=None,
    ) -> dict[str, Any]:
        stage_value = stage.value if isinstance(stage, PipelineStage) else stage
        status_value = status.value if isinstance(status, JobStatus) else status
        resolved_project_id = self._required_project_id(project_id, "create_job")
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if stage_value not in {
                    PipelineStage.FEATURE_SPACE_ANALYSIS.value,
                    PipelineStage.EXPORT_BUNDLE.value,
                    PipelineStage.REGISTRY_EXPORT.value,
                    PipelineStage.STORAGE_REENCODE.value,
                    PipelineStage.INTERCHANGE_CREATE.value,
                }:
                    self._assert_project_assets_open_in_cursor(
                        cursor, resolved_project_id, operation="queue scientific processing",
                    )
                resolved_payload = payload or {}
                payload_frame_ids = [
                    str(frame_id)
                    for frame_id in (resolved_payload.get("frame_ids") or [])
                    if frame_id
                ]
                if resolved_payload.get("frame_id"):
                    payload_frame_ids.append(str(resolved_payload["frame_id"]))
                payload_detection_ids = [
                    str(detection_id)
                    for detection_id in (resolved_payload.get("detection_ids") or [])
                    if detection_id
                ]
                resolved_progress = progress or _initial_job_progress(
                    stage_value,
                    status_value,
                    resolved_payload,
                )
                self._ensure_project_scope(
                    cursor,
                    resolved_project_id,
                    run_id=run_id,
                    asset_id=asset_id,
                    job_ids=depends_on,
                    frame_ids=list(dict.fromkeys(payload_frame_ids)),
                    detection_ids=list(dict.fromkeys(payload_detection_ids)),
                )
                # Fast path for recovery after an interrupted outbox
                # materialization.  The unique index below remains the race
                # protection, while this lookup also makes the operation
                # idempotent against older schemas during a rolling upgrade.
                if idempotency_key is not None:
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.processing_jobs "
                        "WHERE project_id = %s AND idempotency_key = %s",
                        (resolved_project_id, idempotency_key),
                    )
                    existing = cursor.fetchone()
                    if existing is not None:
                        return existing
                insert_conflict_sql = "ON CONFLICT DO NOTHING" if idempotency_key is not None else ""
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.processing_jobs
                    (project_id, run_id, asset_id, stage, status, priority, attempt_count, max_attempts, payload, progress, summary,
                     submitted_by_user_id, submitted_by_username, idempotency_key)
                    VALUES (%s, %s, %s, %s::{self.schema}.stage_name, %s::{self.schema}.job_status, %s, 0, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
                    {insert_conflict_sql}
                    RETURNING *;
                    """,
                    (
                        resolved_project_id,
                        run_id,
                        asset_id,
                        stage_value,
                        status_value,
                        priority if priority is not None else self.config.queue.default_priority,
                        max_attempts if max_attempts is not None else self.config.queue.max_attempts,
                        json.dumps(json_ready(resolved_payload)),
                        json.dumps(json_ready(resolved_progress)),
                        summary,
                        submitted_by_user_id,
                        submitted_by_username,
                        idempotency_key,
                    ),
                )
                row = cursor.fetchone()
                # A duplicate submission returns the original job without
                # emitting duplicate events, dependencies, or frame updates.
                if row is None and idempotency_key is not None:
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.processing_jobs WHERE project_id = %s AND idempotency_key = %s",
                        (resolved_project_id, idempotency_key),
                    )
                    row = cursor.fetchone()
                    if row is not None:
                        return row
                if row is None:
                    raise RuntimeError("Job creation did not return a row")
                for dependency in depends_on or []:
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.processing_job_dependencies (job_id, depends_on_job_id)
                        VALUES (%s, %s)
                        """,
                        (row["id"], dependency),
                    )
                self._append_job_event(
                    cursor,
                    row["id"],
                    "job.created",
                    {
                        "stage": row["stage"],
                        "status": row["status"],
                        "project_id": row.get("project_id"),
                        "run_id": row.get("run_id"),
                        "asset_id": row.get("asset_id"),
                        "priority": row.get("priority"),
                        "depends_on": [str(dependency) for dependency in depends_on or []],
                        "submitted_by_user_id": submitted_by_user_id,
                        "submitted_by_username": submitted_by_username,
                    },
                )
                status_frame_ids = self._job_frame_status_ids(
                    cursor,
                    project_id=resolved_project_id,
                    stage=stage_value,
                    payload_frame_ids=payload_frame_ids,
                    payload_detection_ids=payload_detection_ids,
                )
                if status_frame_ids:
                    self._upsert_frame_stage_status_in_cursor(
                        cursor,
                        project_id=resolved_project_id,
                        frame_ids=status_frame_ids,
                        stage=stage_value,
                        status=status_value,
                        job_id=str(row["id"]),
                    )
                    self._touch_processing_status_snapshot_in_cursor(
                        cursor,
                        project_id=resolved_project_id,
                    )
        return row

    def enqueue_project_storage_reencode(
        self,
        *,
        project_id: str,
        policy: dict[str, Any],
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Queue one policy snapshot per project; a project lock prevents races."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT id FROM {self.schema}.projects WHERE id = %s FOR UPDATE",
                    (project_id,),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Project was not found.")
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.processing_jobs
                    WHERE project_id = %s AND stage = 'storage_reencode'
                      AND status IN ('queued', 'leased', 'working', 'paused')
                    ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (project_id,),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    return existing, False
                cursor.execute("SELECT NOW() AS created_before")
                created_before = cursor.fetchone()["created_before"]
                job = self.create_job(
                    PipelineStage.STORAGE_REENCODE,
                    project_id=project_id,
                    payload={"policy": policy, "created_before": created_before.isoformat()},
                    summary="Updating project datastores",
                    submitted_by_user_id=submitted_by_user_id,
                    submitted_by_username=submitted_by_username,
                    _connection=connection,
                )
            connection.commit()
        return job, True

    def latest_project_storage_reencode_job(self, project_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.processing_jobs
                    WHERE project_id = %s AND stage = 'storage_reencode'
                    ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (project_id,),
                )
                return cursor.fetchone()

    def has_online_worker_capability(self, capability: str) -> bool:
        """Report whether a recent, non-shutting-down worker can claim a stage."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT EXISTS (
                        SELECT 1 FROM {self.schema}.worker_sessions
                        WHERE capabilities ? %s AND NOT shutdown_requested
                          AND status NOT IN ('stopped', 'failed')
                          AND last_heartbeat >= NOW() - (%s * INTERVAL '1 second')
                    ) AS available""",
                    (capability, self.config.queue.heartbeat_interval_seconds * 2),
                )
                return bool(cursor.fetchone()["available"])

    def list_storage_reencode_page(
        self,
        *,
        project_id: str,
        resource: str,
        created_before: str,
        after_created_at: str | None = None,
        after_id: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        tables = {
            "frames": "frames",
            "detection_candidate": "detection_candidate",
            "detections_refined": "detections_refined",
        }
        if resource not in tables:
            raise ValueError("Unknown storage re-encode resource.")
        table = tables[resource]
        join = (
            f"JOIN {self.schema}.raw_assets assets ON assets.id = item.asset_id"
            if resource == "frames" else
            f"JOIN {self.schema}.frames frames ON frames.id = item.frame_id "
            f"JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id"
        )
        if resource == "detections_refined":
            seek_clause = "item.id > %s::uuid"
            seek_params: tuple[Any, ...] = (after_id or "00000000-0000-0000-0000-000000000000",)
            order = "item.id"
        else:
            seek_clause = "(item.created_at, item.id) > (%s::timestamptz, %s::uuid)"
            seek_params = (after_created_at or "-infinity",
                           after_id or "00000000-0000-0000-0000-000000000000")
            order = "item.created_at, item.id"
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT item.id, item.created_at
                    FROM {self.schema}.{table} item {join}
                    WHERE assets.project_id = %s AND item.created_at <= %s::timestamptz
                      AND {seek_clause}
                    ORDER BY {order} LIMIT %s""",
                    (project_id, created_before, *seek_params, max(1, min(100, int(limit)))),
                )
                return cursor.fetchall()

    def get_storage_reencode_row(
        self, *, project_id: str, resource: str, resource_id: str,
    ) -> dict[str, Any] | None:
        if resource not in {"frames", "detection_candidate", "detections_refined"}:
            raise ValueError("Unknown storage re-encode resource.")
        join = (
            f"JOIN {self.schema}.raw_assets assets ON assets.id = item.asset_id"
            if resource == "frames" else
            f"JOIN {self.schema}.frames frames ON frames.id = item.frame_id "
            f"JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id"
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT item.*, item.xmin::text AS row_version
                    FROM {self.schema}.{resource} item {join}
                    WHERE item.id = %s AND assets.project_id = %s""",
                    (resource_id, project_id),
                )
                row = cursor.fetchone()
        return self._hydrate_detection_rows([row])[0] if row is not None and resource != "frames" else row

    def update_storage_reencode_frame(
        self, *, project_id: str, frame_id: str, row_version: str,
        variant: str, old_ref: str, new_ref: str, encoding: str, format: str,
        dtype: str, shape: list[int], metadata: dict[str, Any],
        preview_thumbhash: bytes | None = None,
    ) -> bool:
        columns = {
            "original": ("kvstore_hash", "payload_ref", "payload_encoding", "payload_format", "payload_dtype", "payload_shape", "metadata", "preview_thumbhash"),
            "preprocessed": ("preprocessed_kvstore_hash", "preprocessed_payload_ref", "preprocessed_payload_encoding", "preprocessed_payload_format", "preprocessed_payload_dtype", "preprocessed_payload_shape", "preprocessed_metadata", "preprocessed_preview_thumbhash"),
            "background": ("background_kvstore_hash", "background_payload_ref", "background_payload_encoding", "background_payload_format", "background_payload_dtype", "background_payload_shape", "background_metadata", None),
        }
        if variant not in columns:
            raise ValueError("Unknown frame payload variant.")
        hash_col, ref_col, enc_col, fmt_col, dtype_col, shape_col, meta_col, preview_col = columns[variant]
        preview_set = f", {preview_col} = %s" if preview_col and preview_thumbhash is not None else ""
        values: list[Any] = [new_ref, new_ref, encoding, format, dtype,
                             json.dumps(json_ready(shape)), json.dumps(json_ready(metadata))]
        if preview_set:
            values.append(preview_thumbhash)
        values.extend([frame_id, project_id, row_version, old_ref])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.schema}.frames item SET
                    {hash_col} = %s, {ref_col} = %s, {enc_col} = %s, {fmt_col} = %s,
                    {dtype_col} = %s, {shape_col} = %s::jsonb, {meta_col} = %s::jsonb
                    {preview_set}
                    FROM {self.schema}.raw_assets assets
                    WHERE item.id = %s AND item.asset_id = assets.id
                      AND assets.project_id = %s AND item.xmin::text = %s
                      AND COALESCE(item.{ref_col}, item.{hash_col}) = %s
                    RETURNING item.id""",
                    tuple(values),
                )
                updated = cursor.fetchone() is not None
            connection.commit()
        return updated

    def update_storage_reencode_detection(
        self, *, project_id: str, resource: str, resource_id: str, row_version: str,
        roi_payload: bytes | None, roi_encoding: str | None, roi_format: str | None,
        mask_payload: bytes | None, mask_encoding: str | None, mask_format: str | None,
        metadata: dict[str, Any],
    ) -> bool:
        if resource not in {"detection_candidate", "detections_refined"}:
            raise ValueError("Unknown ROI resource.")
        store = self.hot_store_for_project(project_id)
        if store is None:
            raise RuntimeError("Hot object storage is not configured for ROI payloads.")
        payloads = []
        for payload in (roi_payload, mask_payload):
            if payload is not None and payload not in payloads:
                payloads.append(payload)
        if payloads:
            put_many = getattr(store, "put_many", None)
            refs = list(put_many(payloads)) if callable(put_many) else [store.put_store(payload) for payload in payloads]
            if len(refs) != len(payloads):
                raise RuntimeError("Hot object storage returned an incorrect number of references.")
            refs_by_payload = dict(zip(payloads, refs, strict=True))
        else:
            refs_by_payload = {}
        roi_ref = None if roi_payload is None else refs_by_payload[roi_payload]
        mask_ref = None if mask_payload is None else refs_by_payload[mask_payload]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                # Locate the frame before changing payload eligibility, then
                # serialize coverage changes through its frame lock.
                cursor.execute(
                    f"""SELECT item.frame_id
                    FROM {self.schema}.{resource} item
                    JOIN {self.schema}.frames frames ON frames.id = item.frame_id
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE item.id = %s AND assets.project_id = %s""",
                    (resource_id, project_id),
                )
                target = cursor.fetchone()
                if target is None:
                    return False
                frame_ids = [str(target["frame_id"])]
                self._lock_refinement_queue_frames(cursor, frame_ids)
                cursor.execute(
                    f"""UPDATE {self.schema}.{resource} item SET
                    roi_payload_ref = %s, roi_payload_bytes = %s, roi_encoding = %s, roi_format = %s,
                    mask_payload_ref = %s, mask_payload_bytes = %s, mask_encoding = %s, mask_format = %s,
                    metadata = %s::jsonb
                    FROM {self.schema}.frames frames
                    JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                    WHERE item.id = %s AND item.frame_id = frames.id
                      AND assets.project_id = %s AND item.xmin::text = %s
                    RETURNING item.id""",
                    (roi_ref, None if roi_payload is None else len(roi_payload), roi_encoding, roi_format,
                     mask_ref, None if mask_payload is None else len(mask_payload), mask_encoding,
                     mask_format, json.dumps(json_ready(metadata)), resource_id, project_id,
                     row_version),
                )
                updated = cursor.fetchone() is not None
                if updated:
                    self._refresh_refinement_queue_frames(cursor, frame_ids)
            connection.commit()
        return updated

    def migrate_roi_payloads_to_hot_storage(
        self, *, project_id: str | None = None, batch_size: int = 100,
    ) -> dict[str, int]:
        """Move legacy PostgreSQL ROI and mask bytea values into hot storage.

        This one-way development migration is restartable: an object upload may
        be repeated safely because SkerryKV addresses objects by their bytes.
        """
        if self.hot_store is None:
            raise RuntimeError("Hot object storage is not configured.")
        if batch_size < 1:
            raise ValueError("batch_size must be positive.")
        result = {"candidate_rows": 0, "refined_rows": 0, "objects": 0}
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""SELECT count(*) AS count FROM information_schema.columns
                    WHERE table_schema = %s
                      AND table_name IN ('detection_candidate', 'detections_refined')
                      AND column_name IN ('roi_payload', 'mask_payload')""", (self.schema,))
                count = cursor.fetchone()["count"]
        if count == 0:
            return result
        if count != 4:
            raise RuntimeError("Inline detection payload columns are in an incomplete migration state.")
        for table, counter in (("detection_candidate", "candidate_rows"), ("detections_refined", "refined_rows")):
            # Restrict repeated batch scans to rows which still need copying.
            with self.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {table}_skerry_pending_idx
                        ON {self.schema}.{table} (id)
                        WHERE roi_payload IS NOT NULL OR mask_payload IS NOT NULL""")
                connection.commit()
            while True:
                with self.connect() as connection:
                    with connection.cursor() as cursor:
                        clauses = ["(item.roi_payload IS NOT NULL OR item.mask_payload IS NOT NULL)"]
                        params: list[Any] = []
                        join = (f"JOIN {self.schema}.frames frames ON frames.id = item.frame_id "
                                f"JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id")
                        if project_id is not None:
                            clauses.append("assets.project_id = %s")
                            params.append(project_id)
                        params.append(batch_size)
                        # Discover a bounded set without locking candidate rows.
                        # The frame lock comes first so this follows the same
                        # order as normal detection replacement (frame, then
                        # candidate) and cannot deadlock with that path.
                        cursor.execute(
                            f"""SELECT item.id, item.frame_id
                            FROM {self.schema}.{table} item {join}
                            WHERE {' AND '.join(clauses)}
                            ORDER BY item.id LIMIT %s""", tuple(params),
                        )
                        candidates = cursor.fetchall()
                        frame_ids = sorted({str(row["frame_id"]) for row in candidates})
                        self._lock_refinement_queue_frames(cursor, frame_ids)
                        candidate_ids = [str(row["id"]) for row in candidates]
                        if candidate_ids:
                            cursor.execute(
                                f"""SELECT id, frame_id, roi_payload, mask_payload
                                FROM {self.schema}.{table}
                                WHERE id = ANY(%s::uuid[])
                                  AND (roi_payload IS NOT NULL OR mask_payload IS NOT NULL)
                                ORDER BY id FOR UPDATE""",
                                (candidate_ids,),
                            )
                            rows = cursor.fetchall()
                        else:
                            rows = []
                        stores = self._hot_stores_for_frames({str(row["frame_id"]) for row in rows}, cursor=cursor)
                        from concurrent.futures import ThreadPoolExecutor

                        def copy_row(row):
                            refs = []
                            for field in ("roi_payload", "mask_payload"):
                                value = row.get(field)
                                if value is None:
                                    refs.append(None)
                                    continue
                                payload = bytes(value)
                                store = stores[str(row["frame_id"])]
                                ref = store.put_store(payload)
                                if store.get_store(ref) != payload:
                                    raise RuntimeError(f"Hot storage verification failed for {field} on {row['id']}.")
                                refs.append(ref)
                            return refs

                        with ThreadPoolExecutor(max_workers=16) as executor:
                            references = list(executor.map(copy_row, rows))
                        for row, (roi_ref, mask_ref) in zip(rows, references):
                            roi = row.get("roi_payload")
                            mask = row.get("mask_payload")
                            cursor.execute(
                                f"""UPDATE {self.schema}.{table}
                                SET roi_payload_ref = COALESCE(%s, roi_payload_ref),
                                    roi_payload_bytes = COALESCE(%s, roi_payload_bytes),
                                    mask_payload_ref = COALESCE(%s, mask_payload_ref),
                                    mask_payload_bytes = COALESCE(%s, mask_payload_bytes),
                                    roi_payload = NULL, mask_payload = NULL
                                WHERE id = %s""",
                                (roi_ref, None if roi is None else len(roi), mask_ref,
                                 None if mask is None else len(mask), row["id"]),
                            )
                            result[counter] += 1
                            result["objects"] += int(roi is not None) + int(mask is not None)
                        if table == "detection_candidate":
                            self._refresh_refinement_queue_frames(cursor, frame_ids)
                    connection.commit()
                if not candidates:
                    break
            with self.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(f"DROP INDEX IF EXISTS {self.schema}.{table}_skerry_pending_idx")
                connection.commit()
        return result

    def enqueue_feature_space_analysis(
        self,
        *,
        project_id: str,
        payload: dict[str, Any],
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
        force: bool = False,
    ) -> tuple[dict[str, Any], str]:
        """Return a reusable short-lived analysis cache entry or queue one job.

        The project-row lock makes the two-active-analysis limit atomic without
        introducing a permanent analysis-results table.
        """
        cache_key = str(payload["cache_key"])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT id FROM {self.schema}.projects WHERE id = %s FOR UPDATE", (project_id,))
                if cursor.fetchone() is None:
                    raise ValueError("Project was not found.")
                cursor.execute(
                    f"""DELETE FROM {self.schema}.processing_jobs
                    WHERE project_id = %s AND stage = 'feature_space_analysis'::{self.schema}.stage_name
                      AND status IN ('succeeded', 'failed', 'cancelled', 'dead_lettered')
                      AND COALESCE(finished_at, created_at) < NOW() - INTERVAL '30 minutes'""",
                    (project_id,),
                )
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.processing_jobs
                    WHERE project_id = %s AND stage = 'feature_space_analysis'::{self.schema}.stage_name
                      AND payload ->> 'cache_key' = %s
                    ORDER BY created_at DESC LIMIT 1""",
                    (project_id, cache_key),
                )
                existing = cursor.fetchone()
                if existing is not None and existing["status"] in {"queued", "leased", "working", "paused"}:
                    connection.commit()
                    return existing, "active"
                if not force and existing is not None and existing["status"] == "succeeded" and existing.get("finished_at"):
                    cursor.execute("SELECT %s::timestamptz >= NOW() - INTERVAL '15 minutes' AS cache_fresh", (existing["finished_at"],))
                    if cursor.fetchone()["cache_fresh"]:
                        connection.commit()
                        return existing, "cached"
                cursor.execute(
                    f"""SELECT COUNT(*) AS count FROM {self.schema}.processing_jobs
                    WHERE project_id = %s AND stage = 'feature_space_analysis'::{self.schema}.stage_name
                      AND status IN ('queued', 'leased', 'working', 'paused')""",
                    (project_id,),
                )
                if int(cursor.fetchone()["count"]) >= 2:
                    raise RuntimeError("At most two active feature-space analysis jobs are allowed per project.")
                progress = _initial_job_progress("feature_space_analysis", "queued", payload)
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_jobs
                    (project_id, stage, status, priority, attempt_count, max_attempts, payload, progress, summary,
                     submitted_by_user_id, submitted_by_username)
                    VALUES (%s, 'feature_space_analysis'::{self.schema}.stage_name, 'queued'::{self.schema}.job_status,
                            %s, 0, 1, %s::jsonb, %s::jsonb, %s, %s, %s) RETURNING *""",
                    (project_id, self.config.queue.default_priority, json.dumps(json_ready(payload)), json.dumps(json_ready(progress)),
                     "Ephemeral UMAP/HDBSCAN analysis", submitted_by_user_id, submitted_by_username),
                )
                row = cursor.fetchone()
                self._append_job_event(cursor, row["id"], "job.created", {"stage": "feature_space_analysis", "cache_key": cache_key})
            connection.commit()
        return row, "queued"

    # Processing series deliberately wrap, rather than alter, ordinary jobs.  This
    # keeps historical queue rows and direct job APIs compatible with series work.
    def create_processing_submission(
        self,
        *,
        project_id: str,
        request_id: str,
        kind: str,
        request: Mapping[str, Any],
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Persist a criteria request before a dispatcher expands its units.

        The project/request key is the idempotency boundary.  Reusing it with
        different canonical input is deliberately an error rather than a
        surprising second submission.
        """
        if kind not in {"queue", "series", "versioned_population"}:
            raise ValueError(
                "Processing submission kind must be 'queue', 'series', or "
                "'versioned_population'."
            )
        resolved_project_id = self._required_project_id(project_id, "create_processing_submission")
        canonical_value = _canonical_submission_request(json_ready(dict(request)))
        canonical_request = json.dumps(canonical_value, sort_keys=True, separators=(",", ":"))
        request_hash = hashlib.sha256(f"{kind}:{canonical_request}".encode("utf-8")).hexdigest()
        with self.connect() as connection:
            with connection.cursor() as cursor:
                # request_id remains the strict idempotency boundary: callers
                # must never be allowed to reuse one key for different input.
                cursor.execute(
                    f"SELECT * FROM {self.schema}.processing_submissions WHERE project_id = %s AND request_id = %s",
                    (resolved_project_id, request_id),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    existing_request = json.dumps(
                        _canonical_submission_request(existing["request"]),
                        sort_keys=True, separators=(",", ":"),
                    )
                    existing_hash = hashlib.sha256(
                        f"{existing['kind']}:{existing_request}".encode("utf-8")
                    ).hexdigest()
                    if existing["kind"] != kind or existing_hash != request_hash:
                        raise ValueError("request_id was already used with a different processing submission.")
                    return existing, False
                # Serialize identical active requests without serializing all
                # submissions for the project.  This makes two browser clicks
                # with different request IDs converge on the same durable row.
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"{self.schema}:processing-request:{resolved_project_id}:{request_hash}",),
                )
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.processing_submissions
                    WHERE project_id = %s AND kind = %s
                      AND status IN ('accepted', 'planning', 'processing')
                    ORDER BY created_at, id""",
                    (resolved_project_id, kind),
                )
                for active in cursor.fetchall():
                    active_request = json.dumps(
                        _canonical_submission_request(active["request"]),
                        sort_keys=True, separators=(",", ":"),
                    )
                    active_hash = hashlib.sha256(
                        f"{kind}:{active_request}".encode("utf-8")
                    ).hexdigest()
                    if active_hash == request_hash:
                        return {**active, "_reused_active_submission": True}, False
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_submissions
                    (project_id, request_id, kind, request, request_hash, submitted_by_user_id, submitted_by_username)
                    VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s)
                    ON CONFLICT (project_id, request_id) DO NOTHING RETURNING *""",
                    (resolved_project_id, request_id, kind, canonical_request, request_hash,
                     submitted_by_user_id, submitted_by_username),
                )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.processing_submissions WHERE project_id = %s AND request_id = %s",
                        (resolved_project_id, request_id),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise RuntimeError("Processing submission idempotency lookup failed.")
                    if row["kind"] != kind or row["request_hash"] != request_hash:
                        raise ValueError("request_id was already used with a different processing submission.")
                    connection.commit()
                    return row, False
            connection.commit()
        return row, True

    def get_processing_submission(self, submission_id: str, *, project_id: str) -> dict[str, Any] | None:
        resolved_project_id = self._required_project_id(project_id, "get_processing_submission")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.processing_submissions WHERE id = %s AND project_id = %s",
                    (submission_id, resolved_project_id),
                )
                row = cursor.fetchone()
        return self._processing_submission_projection(row) if row is not None else None

    def list_processing_submissions(self, *, project_id: str, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        resolved_project_id = self._required_project_id(project_id, "list_processing_submissions")
        bounded_limit = min(max(1, int(limit)), 250)
        kind_filter = " AND kind = %s" if kind is not None else ""
        params = (resolved_project_id, bounded_limit) if kind is None else (resolved_project_id, kind, bounded_limit)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.processing_submissions WHERE project_id = %s{kind_filter}
                    ORDER BY (status IN ('accepted', 'planning', 'processing')) DESC, created_at DESC, id DESC LIMIT %s""",
                    params,
                )
                rows = cursor.fetchall()
        return [self._processing_submission_projection(row) for row in rows]

    def _processing_submission_projection(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """Overlay current job counts on a persisted planning checkpoint."""
        submission = dict(row)
        submission_status = str(submission.get("status"))
        progress = dict(submission.get("progress") or {})
        persisted_waiting_for = progress.get("waiting_for_submission_id")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT
                        COUNT(submission_jobs.job_id)::bigint AS job_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status = 'queued')::bigint AS queued_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status IN ('leased','working'))::bigint AS running_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status = 'paused')::bigint AS paused_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status = 'succeeded')::bigint AS completed_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status IN ('failed','dead_lettered'))::bigint AS failed_count,
                        COUNT(submission_jobs.job_id) FILTER (WHERE jobs.status = 'cancelled')::bigint AS cancelled_count
                    FROM {self.schema}.processing_submission_jobs submission_jobs
                    JOIN {self.schema}.processing_jobs jobs ON jobs.id = submission_jobs.job_id
                    WHERE submission_jobs.submission_id = %s""",
                    (submission["id"],),
                )
                counts = cursor.fetchone() or {}
                waiting_for = None
                future_series_steps = False
                if submission.get("kind") == "series" and str(submission.get("status")) == "processing":
                    cursor.execute(
                        f"""SELECT EXISTS (
                            SELECT 1 FROM {self.schema}.processing_series series
                            JOIN {self.schema}.processing_series_steps steps ON steps.series_id = series.id
                            WHERE series.submission_id = %s
                              AND series.status IN ('queued','active')
                              AND steps.status IN ('queued','planning')
                        ) AS value""",
                        (submission["id"],),
                    )
                    future_series_steps = bool(cursor.fetchone()["value"])
                if persisted_waiting_for is not None and submission_status in {"accepted", "planning"}:
                    cursor.execute(
                        f"""SELECT id FROM {self.schema}.processing_submissions
                        WHERE id = %s AND project_id = %s
                          AND status IN ('accepted','planning','processing')""",
                        (persisted_waiting_for, submission["project_id"]),
                    )
                    blocker = cursor.fetchone()
                    waiting_for = None if blocker is None else str(blocker["id"])
                if waiting_for is None and submission_status == "accepted":
                    cursor.execute(
                        f"""SELECT id FROM {self.schema}.processing_submissions
                        WHERE project_id = %s AND id <> %s AND status = 'planning'
                          AND claim_token IS NOT NULL AND claim_expires_at >= NOW()
                        ORDER BY COALESCE(last_planned_at, created_at), created_at, id LIMIT 1""",
                        (submission["project_id"], submission["id"]),
                    )
                    blocker = cursor.fetchone()
                    waiting_for = None if blocker is None else str(blocker["id"])
        progress.update({key: int(counts.get(key) or 0) for key in (
            "job_count", "queued_count", "running_count", "paused_count",
            "completed_count", "failed_count", "cancelled_count",
        )})
        status = submission_status
        progress["more_jobs_being_prepared"] = status in {"accepted", "planning"} or future_series_steps
        if waiting_for is not None:
            progress["phase"] = "waiting"
            progress["waiting_for_submission_id"] = waiting_for
        elif status == "accepted":
            progress["phase"] = "finding_eligible"
        elif status == "planning":
            progress["phase"] = "planning_and_processing" if progress["job_count"] else "finding_eligible"
        elif status == "processing":
            progress["phase"] = "planning_and_processing" if future_series_steps else "processing"
        elif status in {"succeeded", "failed", "cancelled"}:
            progress["phase"] = "complete" if status == "succeeded" else status
        if waiting_for is None:
            progress["waiting_for_submission_id"] = None
        if status == "cancelled":
            with self.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"SELECT EXISTS (SELECT 1 FROM {self.schema}.processing_submission_units WHERE submission_id = %s AND released_at IS NULL) AS value",
                        (submission["id"],),
                    )
                    progress["cancellation_pending"] = bool(cursor.fetchone()["value"])
        submission["progress"] = progress
        return submission

    def claim_processing_submission(self, *, lease_seconds: float = 300.0) -> dict[str, Any] | None:
        """Claim one accepted or abandoned submission using a fenced durable lease."""
        timeout = max(1.0, float(lease_seconds))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""WITH candidate AS (
                        SELECT id FROM {self.schema}.processing_submissions
                        WHERE status = 'accepted'
                           OR (status = 'planning' AND COALESCE(next_plan_at, NOW()) <= NOW()
                               AND (claim_token IS NULL OR claim_expires_at < NOW()))
                        ORDER BY COALESCE(last_planned_at, created_at), created_at, id
                        FOR UPDATE SKIP LOCKED LIMIT 1
                    ) UPDATE {self.schema}.processing_submissions submission
                    SET status = 'planning', claim_token = gen_random_uuid(),
                        claim_expires_at = NOW() + (%s * INTERVAL '1 second'), error = NULL
                    FROM candidate WHERE submission.id = candidate.id
                    RETURNING submission.*""",
                    (timeout,),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    @contextmanager
    def processing_submission_transaction(self, submission_id: str, *, claim_token: str, project_id: str):
        """Yield one fenced materialization transaction, or ``None`` if stale.

        The xact advisory lock serializes overlapping criteria per project
        without holding a dedicated connection while workers expand a request.
        One page's planner reads, job writes, reservations, and checkpoint must
        share the yielded connection so an interruption rolls back that page.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (
                    f"{self.schema}:processing-submission:{project_id}",
                ))
                cursor.execute(
                    f"""SELECT id FROM {self.schema}.processing_submissions
                    WHERE id = %s AND project_id = %s AND status = 'planning' AND claim_token = %s FOR UPDATE""",
                    (submission_id, project_id, claim_token),
                )
                valid = cursor.fetchone() is not None
            try:
                yield connection if valid else None
            except Exception:
                connection.rollback()
                raise
            else:
                if valid:
                    connection.commit()

    def complete_processing_submission(self, submission_id: str, *, claim_token: str, result: Mapping[str, Any], _connection=None) -> dict[str, Any] | None:
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_submissions
                    SET status = 'succeeded', result = %s::jsonb, error = NULL,
                        claim_token = NULL, claim_expires_at = NULL, finished_at = NOW()
                    WHERE id = %s AND status = 'planning' AND claim_token = %s RETURNING *""",
                    (json.dumps(json_ready(dict(result))), submission_id, claim_token),
                )
                row = cursor.fetchone()
        return row

    def checkpoint_processing_submission(
        self, submission_id: str, *, claim_token: str, project_id: str,
        boundary: Mapping[str, Any], cursor: Mapping[str, Any], scheduled_count: int,
        job_id: str | None, stage: str, unit_ids: Sequence[str], has_more: bool,
        result: Mapping[str, Any] | None = None, step_id: str | None = None,
        next_status_override: str | None = None,
        waiting_for_submission_id: str | None = None, _connection=None,
    ) -> dict[str, Any] | None:
        """Commit one seek page and its cursor under the current claim fence."""
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as db_cursor:
                if job_id is not None and unit_ids:
                    db_cursor.execute(
                        f"""INSERT INTO {self.schema}.processing_submission_jobs (submission_id, job_id, step_id)
                        VALUES (%s, %s, %s) ON CONFLICT (submission_id, job_id) DO NOTHING""",
                        (submission_id, job_id, step_id),
                    )
                    db_cursor.executemany(
                        f"""INSERT INTO {self.schema}.processing_submission_units
                        (submission_id, project_id, stage, step_id, unit_id, job_id)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (submission_id, stage, unit_id) DO NOTHING""",
                        [(submission_id, project_id, stage, step_id, unit_id, job_id) for unit_id in unit_ids],
                    )
                next_status = next_status_override or (
                    "planning" if has_more else ("processing" if job_id is not None or scheduled_count else "succeeded")
                )
                next_phase = "planning_and_processing" if has_more and (job_id is not None or scheduled_count) else (
                    "finding_eligible" if has_more else "processing" if next_status == "processing"
                    else next_status if next_status in {"failed", "cancelled"} else "complete"
                )
                if waiting_for_submission_id is not None and job_id is None:
                    next_phase = "waiting"
                db_cursor.execute(
                    f"""UPDATE {self.schema}.processing_submissions
                    SET status = %s, selection_boundary = %s::jsonb, planning_cursor = %s::jsonb,
                        progress = progress || jsonb_build_object(
                            'phase', %s::text,
                            'scheduled_count', COALESCE((progress->>'scheduled_count')::bigint, 0) + %s,
                            'job_count', COALESCE((progress->>'job_count')::bigint, 0) + %s,
                            'more_jobs_being_prepared', %s::boolean,
                            'waiting_for_submission_id', %s::text
                        ),
                        result = COALESCE(%s::jsonb, result), error = NULL,
                        last_planned_at = NOW(), planning_finished_at = CASE WHEN %s THEN NULL ELSE NOW() END,
                        next_plan_at = CASE WHEN %s::text IS NOT NULL AND %s::uuid IS NULL
                                           THEN NOW() + INTERVAL '2 seconds' ELSE NULL END,
                        claim_token = NULL, claim_expires_at = NULL,
                        finished_at = CASE WHEN %s IN ('succeeded','failed','cancelled') THEN NOW() ELSE NULL END
                    WHERE id = %s AND project_id = %s AND status = 'planning' AND claim_token = %s
                    RETURNING *""",
                    (next_status, json.dumps(json_ready(dict(boundary))), json.dumps(json_ready(dict(cursor))),
                     next_phase, len(unit_ids), 1 if job_id is not None else 0, has_more,
                     waiting_for_submission_id,
                     None if result is None else json.dumps(json_ready(dict(result))), has_more,
                     waiting_for_submission_id, job_id,
                     next_status, submission_id, project_id, claim_token),
                )
                return db_cursor.fetchone()

    def checkpoint_processing_series_step(
        self, *, series_id: str, step_id: str, boundary: Mapping[str, Any],
        planning_cursor: Mapping[str, Any], job_id: str | None,
        matched_count: int, has_more: bool, _connection=None,
    ) -> dict[str, Any]:
        """Attach one series job and durably advance that step's seek cursor."""
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if job_id is not None:
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.processing_work_units (series_id, step_id, job_id)
                        VALUES (%s, %s, %s) ON CONFLICT (job_id) DO NOTHING""",
                        (series_id, step_id, job_id),
                    )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_series_steps
                    SET selection_boundary = %s::jsonb, planning_cursor = %s::jsonb,
                        matched_count = matched_count + %s, job_count = job_count + %s,
                        planning_complete = NOT %s,
                        status = CASE WHEN %s THEN 'planning'
                                      WHEN job_count + %s > 0 THEN 'active' ELSE 'skipped' END,
                        skip_reason = CASE WHEN NOT %s AND job_count + %s = 0 THEN 'no_eligible_units' ELSE NULL END,
                        finished_at = CASE WHEN NOT %s AND job_count + %s = 0 THEN NOW() ELSE NULL END,
                        updated_at = NOW()
                    WHERE id = %s AND series_id = %s AND status = 'planning'
                    RETURNING *""",
                    (json.dumps(json_ready(dict(boundary))), json.dumps(json_ready(dict(planning_cursor))),
                     matched_count, 1 if job_id is not None else 0, has_more, has_more,
                     1 if job_id is not None else 0, has_more, 1 if job_id is not None else 0,
                     has_more, 1 if job_id is not None else 0, step_id, series_id),
                )
                step = cursor.fetchone()
                if step is None:
                    raise RuntimeError("Processing series step was no longer owned by this planner.")
                cursor.execute(
                    f"UPDATE {self.schema}.processing_series SET status = 'active', updated_at = NOW() WHERE id = %s RETURNING *",
                    (series_id,),
                )
                series = cursor.fetchone()
                if not has_more and step["status"] == "active":
                    cursor.execute(
                        f"""SELECT
                            COUNT(*) FILTER (WHERE jobs.status IN ('queued','leased','working','paused')) AS active,
                            COUNT(*) FILTER (WHERE jobs.status IN ('failed','dead_lettered','cancelled')) AS failed
                        FROM {self.schema}.processing_work_units units
                        JOIN {self.schema}.processing_jobs jobs ON jobs.id = units.job_id
                        WHERE units.step_id = %s""",
                        (step_id,),
                    )
                    counts = cursor.fetchone()
                    if int(counts.get("active") or 0) == 0:
                        cursor.execute(
                            f"SELECT failure_policy FROM {self.schema}.processing_series WHERE id = %s",
                            (series_id,),
                        )
                        series_policy = str(cursor.fetchone()["failure_policy"])
                        failed = int(counts.get("failed") or 0) > 0
                        terminal_step = "failed" if failed and (step.get("failure_policy") or series_policy) == "fail_fast" else "succeeded"
                        cursor.execute(
                            f"UPDATE {self.schema}.processing_series_steps SET status = %s, finished_at = NOW(), updated_at = NOW() WHERE id = %s RETURNING *",
                            (terminal_step, step_id),
                        )
                        step = cursor.fetchone()
                        if terminal_step == "failed":
                            cursor.execute(
                                f"UPDATE {self.schema}.processing_series SET status = 'failed', finished_at = NOW(), updated_at = NOW() WHERE id = %s RETURNING *",
                                (series_id,),
                            )
                            series = cursor.fetchone()
                if not has_more and step["status"] == "skipped":
                    cursor.execute(
                        f"SELECT 1 FROM {self.schema}.processing_series_steps WHERE series_id = %s AND status = 'queued' LIMIT 1",
                        (series_id,),
                    )
                    if cursor.fetchone() is None:
                        cursor.execute(
                            f"UPDATE {self.schema}.processing_series SET status = 'succeeded', finished_at = NOW(), updated_at = NOW() WHERE id = %s RETURNING *",
                            (series_id,),
                        )
                        series = cursor.fetchone()
                if not has_more and step["status"] == "succeeded":
                    cursor.execute(
                        f"SELECT 1 FROM {self.schema}.processing_series_steps WHERE series_id = %s AND status = 'queued' LIMIT 1",
                        (series_id,),
                    )
                    if cursor.fetchone() is None:
                        cursor.execute(
                            f"UPDATE {self.schema}.processing_series SET status = 'succeeded', finished_at = NOW(), updated_at = NOW() WHERE id = %s RETURNING *",
                            (series_id,),
                        )
                        series = cursor.fetchone()
        return {"step": step, "series": series}

    def get_processing_submission_for_series(self, series_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT submissions.* FROM {self.schema}.processing_series series
                    JOIN {self.schema}.processing_submissions submissions ON submissions.id = series.submission_id
                    WHERE series.id = %s""",
                    (series_id,),
                )
                return cursor.fetchone()

    def wake_processing_submission_for_series(self, series_id: str) -> dict[str, Any] | None:
        """Return a durable series submission to the planner after one step finishes."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT series.status AS series_status, series.submission_id
                    FROM {self.schema}.processing_series series WHERE series.id = %s FOR UPDATE""",
                    (series_id,),
                )
                series = cursor.fetchone()
                if series is None or series.get("submission_id") is None:
                    return None
                terminal = str(series["series_status"]) in {"succeeded", "failed", "cancelled"}
                paused = str(series["series_status"]) == "paused"
                next_status = str(series["series_status"]) if terminal else "processing" if paused else "planning"
                # ``waiting`` is reserved for a named reservation blocker.
                # Paused series remain in processing and expose paused_count.
                next_phase = "processing" if paused else "complete" if next_status == "succeeded" else next_status
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_submissions
                    SET status = %s, claim_token = NULL, claim_expires_at = NULL,
                        progress = progress || jsonb_build_object(
                            'phase', %s::text, 'more_jobs_being_prepared', %s::boolean,
                            'waiting_for_submission_id', NULL
                        ), finished_at = CASE WHEN %s THEN NOW() ELSE NULL END
                    WHERE id = %s AND status IN ('planning','processing') RETURNING *""",
                    (next_status, next_phase, not terminal and not paused, terminal, series["submission_id"]),
                )
                row = cursor.fetchone()
            connection.commit()
        if terminal and row is not None:
            self.release_terminal_processing_submission_reservations(submission_id=str(row["id"]))
        return row

    def reconcile_processing_submissions(self, *, limit: int = 100) -> int:
        """Make combined submission status terminal after every linked job is terminal."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                # Preparation roots enqueue bounded segmentation successors
                # only after extraction commits. Attach materialized children
                # before deciding that a population has completed.
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_submission_jobs (submission_id, job_id)
                    SELECT population.submission_id, dispatch.child_job_id
                    FROM {self.schema}.processing_job_dispatches dispatch
                    JOIN {self.schema}.processing_population_assets population
                      ON population.child_job_id = dispatch.parent_job_id
                    JOIN {self.schema}.processing_submissions submission
                      ON submission.id = population.submission_id
                    WHERE dispatch.child_job_id IS NOT NULL
                      AND submission.status = 'processing'
                      AND submission.kind = 'versioned_population'
                    ON CONFLICT (submission_id, job_id) DO NOTHING"""
                )
                cursor.execute(
                    f"""WITH oldest AS (
                        SELECT id, planning_finished_at
                        FROM {self.schema}.processing_submissions
                        WHERE status = 'processing' AND kind IN ('queue', 'versioned_population')
                        ORDER BY planning_finished_at, id LIMIT %s
                    ), candidates AS (
                        SELECT oldest.id,
                               COUNT(DISTINCT jobs.id) FILTER (WHERE jobs.status IN ('queued','leased','working','paused')) AS active,
                               COUNT(DISTINCT jobs.id) FILTER (WHERE jobs.status IN ('failed','dead_lettered','cancelled')) AS failed,
                               COALESCE((SELECT COUNT(*) FROM {self.schema}.processing_population_assets population
                                         WHERE population.submission_id = oldest.id
                                           AND population.state = 'blocked'), 0) AS blocked,
                               COALESCE((SELECT COUNT(*)
                                         FROM {self.schema}.processing_population_assets population
                                         JOIN {self.schema}.processing_job_dispatches dispatch
                                           ON dispatch.parent_job_id = population.child_job_id
                                         WHERE population.submission_id = oldest.id
                                           AND dispatch.status = 'pending'), 0) AS pending_dispatches
                        FROM oldest
                        JOIN {self.schema}.processing_submission_jobs submission_jobs ON submission_jobs.submission_id = oldest.id
                        JOIN {self.schema}.processing_jobs jobs ON jobs.id = submission_jobs.job_id
                        GROUP BY oldest.id
                        HAVING COUNT(DISTINCT jobs.id) FILTER (WHERE jobs.status IN ('queued','leased','working','paused')) = 0
                    )
                    UPDATE {self.schema}.processing_submissions submissions
                    SET status = CASE WHEN candidates.failed > 0 OR candidates.blocked > 0 THEN 'failed' ELSE 'succeeded' END,
                        error = CASE
                            WHEN candidates.failed > 0 THEN 'One or more processing jobs failed or were cancelled.'
                            WHEN candidates.blocked > 0 THEN 'One or more frozen population members were blocked.'
                            ELSE NULL END,
                        progress = progress || jsonb_build_object(
                            'phase', CASE WHEN candidates.failed > 0 OR candidates.blocked > 0 THEN 'failed' ELSE 'complete' END,
                            'more_jobs_being_prepared', false,
                            'waiting_for_submission_id', NULL
                        ), finished_at = NOW()
                    FROM candidates WHERE submissions.id = candidates.id
                      AND submissions.status = 'processing'
                      AND candidates.pending_dispatches = 0
                    RETURNING submissions.id""",
                    (min(max(1, int(limit)), 1000),),
                )
                rows = cursor.fetchall()
            connection.commit()
        return len(rows)

    def list_ready_processing_submission_series(self, *, limit: int = 25) -> list[dict[str, Any]]:
        """Find series steps whose completion callback raced the last planning page."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT DISTINCT ON (steps.id) units.job_id, steps.series_id
                    FROM {self.schema}.processing_submissions submissions
                    JOIN {self.schema}.processing_series series ON series.submission_id = submissions.id
                    JOIN {self.schema}.processing_series_steps steps ON steps.series_id = series.id
                    JOIN {self.schema}.processing_work_units units ON units.step_id = steps.id
                    WHERE submissions.status = 'processing' AND steps.status = 'active'
                      AND steps.planning_complete
                      AND NOT EXISTS (
                          SELECT 1 FROM {self.schema}.processing_work_units active_units
                          JOIN {self.schema}.processing_jobs active_jobs ON active_jobs.id = active_units.job_id
                          WHERE active_units.step_id = steps.id
                            AND active_jobs.status IN ('queued','leased','working','paused')
                      )
                    ORDER BY steps.id, units.created_at, units.id LIMIT %s""",
                    (min(max(1, int(limit)), 100),),
                )
                return cursor.fetchall()

    def release_terminal_processing_submission_reservations(
        self, *, limit: int = 50_000, submission_id: str | None = None,
    ) -> int:
        """Release terminal reservations in bounded cleanup passes."""
        bounded_limit = min(max(1, int(limit)), 100_000)
        submission_filter = "" if submission_id is None else "AND submissions.id = %s"
        parameters = (bounded_limit,) if submission_id is None else (submission_id, bounded_limit)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""WITH releasable AS (
                        SELECT units.ctid
                        FROM {self.schema}.processing_submission_units units
                        JOIN {self.schema}.processing_submissions submissions ON submissions.id = units.submission_id
                        WHERE units.released_at IS NULL
                          AND submissions.status IN ('succeeded','failed','cancelled')
                          {submission_filter}
                        ORDER BY units.created_at, units.id LIMIT %s
                        FOR UPDATE OF units SKIP LOCKED
                    )
                    UPDATE {self.schema}.processing_submission_units units
                    SET released_at = NOW() FROM releasable
                    WHERE units.ctid = releasable.ctid""",
                    parameters,
                )
                count = int(cursor.rowcount or 0)
            connection.commit()
        return count

    def cancel_processing_submission(
        self, submission_id: str, *, project_id: str, reason: str | None = None,
    ) -> dict[str, Any] | None:
        """Stop future pages and cancel already committed jobs in one set-based transaction."""
        resolved_project_id = self._required_project_id(project_id, "cancel_processing_submission")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_submissions
                    SET status = 'cancelled', cancellation_reason = %s, claim_token = NULL,
                        claim_expires_at = NULL, finished_at = NOW(),
                        progress = progress || '{{"phase":"cancelled","more_jobs_being_prepared":false,"cancellation_pending":true,"waiting_for_submission_id":null}}'::jsonb
                    WHERE id = %s AND project_id = %s
                      AND status IN ('accepted','planning','processing') RETURNING *""",
                    (reason, submission_id, resolved_project_id),
                )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.processing_submissions WHERE id = %s AND project_id = %s",
                        (submission_id, resolved_project_id),
                    )
                    return cursor.fetchone()
                # Stop not-yet-materialized preparation successors and attach
                # already-materialized children before cancelling jobs. This
                # keeps cancellation scoped to the population's owned chains.
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_submission_jobs (submission_id, job_id)
                    SELECT population.submission_id, dispatch.child_job_id
                    FROM {self.schema}.processing_population_assets population
                    JOIN {self.schema}.processing_job_dispatches dispatch
                      ON dispatch.parent_job_id = population.child_job_id
                    WHERE population.submission_id = %s AND dispatch.child_job_id IS NOT NULL
                    ON CONFLICT (submission_id, job_id) DO NOTHING""",
                    (submission_id,),
                )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_job_dispatches dispatch
                    SET status = 'cancelled', error_message = %s, updated_at = NOW()
                    FROM {self.schema}.processing_population_assets population
                    WHERE population.submission_id = %s
                      AND dispatch.parent_job_id = population.child_job_id
                      AND dispatch.status = 'pending'""",
                    (reason or "processing_population_cancelled", submission_id),
                )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_jobs jobs
                    SET status = 'cancelled', control_reason = %s, finished_at = NOW(), updated_at = NOW(),
                        lease_token = NULL, lease_expires_at = NULL
                    FROM {self.schema}.processing_submission_jobs submission_jobs
                    WHERE submission_jobs.submission_id = %s AND submission_jobs.job_id = jobs.id
                      AND jobs.status IN ('queued','leased','working','paused')
                    RETURNING jobs.id""",
                    (reason or "processing_submission_cancelled", submission_id),
                )
                cancelled_requests = [str(value["id"]) for value in cursor.fetchall()]
                if cancelled_requests:
                    from .preset_ml_handoffs import PresetMlHandoffRepository

                    PresetMlHandoffRepository(self).cancel_for_requests_in_transaction(
                        cursor, project_id=resolved_project_id,
                        request_job_ids=cancelled_requests,
                        reason=reason or "processing_submission_cancelled",
                    )
                cursor.execute(
                    f"""UPDATE {self.schema}.frame_processing_status status
                    SET preprocessing_status = CASE WHEN preprocessing_job_id IN (
                            SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                        ) THEN 'cancelled' ELSE preprocessing_status END,
                        candidate_detection_status = CASE WHEN candidate_detection_job_id IN (
                            SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                        ) THEN 'cancelled' ELSE candidate_detection_status END,
                        roi_refinement_status = CASE WHEN roi_refinement_job_id IN (
                            SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                        ) THEN 'cancelled' ELSE roi_refinement_status END,
                        updated_at = NOW()
                    WHERE project_id = %s AND (
                        preprocessing_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                        OR candidate_detection_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                        OR roi_refinement_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                    )""",
                    (submission_id, submission_id, submission_id, resolved_project_id,
                     submission_id, submission_id, submission_id),
                )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_series SET status = 'cancelled',
                        control_reason = %s, finished_at = NOW(), updated_at = NOW()
                    WHERE submission_id = %s AND status IN ('queued','active','paused')""",
                    (reason or "processing_submission_cancelled", submission_id),
                )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_series_steps steps
                    SET status = 'cancelled', finished_at = NOW(), updated_at = NOW()
                    FROM {self.schema}.processing_series series
                    WHERE series.submission_id = %s AND steps.series_id = series.id
                      AND steps.status IN ('queued','planning','active')""",
                    (submission_id,),
                )
            connection.commit()
        self.release_terminal_processing_submission_reservations(submission_id=submission_id)
        return self.get_processing_submission(submission_id, project_id=resolved_project_id)

    def fail_processing_submission(self, submission_id: str, *, claim_token: str, error: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_submissions
                    SET status = 'failed', error = %s, claim_token = NULL,
                        claim_expires_at = NULL, finished_at = NOW(),
                        progress = progress || '{{"phase":"failed","more_jobs_being_prepared":false,"waiting_for_submission_id":null}}'::jsonb
                    WHERE id = %s AND status = 'planning' AND claim_token = %s RETURNING *""",
                    (error[:4000], submission_id, claim_token),
                )
                row = cursor.fetchone()
                if row is not None:
                    cursor.execute(
                        f"""UPDATE {self.schema}.processing_jobs jobs
                        SET status = 'cancelled', control_reason = 'submission_planning_failed',
                            finished_at = NOW(), updated_at = NOW(), lease_token = NULL, lease_expires_at = NULL
                        FROM {self.schema}.processing_submission_jobs submission_jobs
                        WHERE submission_jobs.submission_id = %s AND submission_jobs.job_id = jobs.id
                          AND jobs.status IN ('queued','leased','working','paused')
                        RETURNING jobs.id""",
                        (submission_id,),
                    )
                    cancelled_requests = [str(value["id"]) for value in cursor.fetchall()]
                    if cancelled_requests:
                        from .preset_ml_handoffs import PresetMlHandoffRepository

                        PresetMlHandoffRepository(self).cancel_for_requests_in_transaction(
                            cursor, project_id=str(row["project_id"]),
                            request_job_ids=cancelled_requests,
                            reason="submission_planning_failed",
                        )
                    cursor.execute(
                        f"""UPDATE {self.schema}.frame_processing_status status
                        SET preprocessing_status = CASE WHEN preprocessing_job_id IN (
                                SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                            ) THEN 'cancelled' ELSE preprocessing_status END,
                            candidate_detection_status = CASE WHEN candidate_detection_job_id IN (
                                SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                            ) THEN 'cancelled' ELSE candidate_detection_status END,
                            roi_refinement_status = CASE WHEN roi_refinement_job_id IN (
                                SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s
                            ) THEN 'cancelled' ELSE roi_refinement_status END,
                            updated_at = NOW()
                        WHERE project_id = %s AND (
                            preprocessing_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                            OR candidate_detection_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                            OR roi_refinement_job_id IN (SELECT job_id FROM {self.schema}.processing_submission_jobs WHERE submission_id = %s)
                        )""",
                        (submission_id, submission_id, submission_id, row["project_id"],
                         submission_id, submission_id, submission_id),
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.processing_series SET status = 'failed',
                            control_reason = 'submission_planning_failed', finished_at = NOW(), updated_at = NOW()
                        WHERE submission_id = %s AND status IN ('queued','active','paused')""",
                        (submission_id,),
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.processing_series_steps steps
                        SET status = 'cancelled', finished_at = NOW(), updated_at = NOW()
                        FROM {self.schema}.processing_series series
                        WHERE series.submission_id = %s AND steps.series_id = series.id
                          AND steps.status IN ('queued','planning','active')""",
                        (submission_id,),
                    )
            connection.commit()
        if row is not None:
            self.release_terminal_processing_submission_reservations(submission_id=submission_id)
        return row

    def create_processing_series(
        self,
        *,
        project_id: str,
        steps: Sequence[dict[str, Any]],
        selection: dict[str, Any] | None = None,
        preset_snapshot: dict[str, Any] | None = None,
        failure_policy: str = "fail_fast",
        priority: int | None = None,
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
        submission_id: str | None = None,
        _connection=None,
    ) -> dict[str, Any]:
        if failure_policy not in {"fail_fast", "continue"}:
            raise ValueError("failure_policy must be one of: fail_fast, continue.")
        if not steps:
            raise ValueError("A processing series requires at least one step.")
        resolved_project_id = self._required_project_id(project_id, "create_processing_series")
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_series
                    (project_id, failure_policy, priority, submitted_by_user_id, submitted_by_username, selection, preset_snapshot, submission_id)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s) RETURNING *""",
                    (resolved_project_id, failure_policy, priority if priority is not None else self.config.queue.default_priority,
                     submitted_by_user_id, submitted_by_username,
                     json.dumps(json_ready(selection or {})), json.dumps(json_ready(preset_snapshot or {})), submission_id),
                )
                series = cursor.fetchone()
                for index, step in enumerate(steps):
                    stage = str(step["stage"])
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.processing_series_steps
                        (series_id, step_index, stage, filters, options, failure_policy)
                        VALUES (%s, %s, %s::{self.schema}.stage_name, %s::jsonb, %s::jsonb, %s)
                        RETURNING *""",
                        (series["id"], index, stage, json.dumps(json_ready(step.get("filters") or {})),
                         json.dumps(json_ready(step.get("options") or {})), step.get("failure_policy")),
                    )
        if _connection is not None:
            return series
        return self.get_processing_series(str(series["id"]), project_id=resolved_project_id) or series

    def get_processing_series(self, series_id: str, *, project_id: str | None = None, _connection=None) -> dict[str, Any] | None:
        clauses, params = ["id = %s"], [series_id]
        if project_id is not None:
            clauses.append("project_id = %s")
            params.append(project_id)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT * FROM {self.schema}.processing_series WHERE {' AND '.join(clauses)}", tuple(params))
                series = cursor.fetchone()
        if series is None:
            return None
        steps = self.list_processing_series_steps(series_id, project_id=project_id, _connection=_connection)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT
                        COUNT(units.id)::bigint AS total_jobs,
                        COUNT(units.id) FILTER (WHERE jobs.status = 'succeeded')::bigint AS succeeded_jobs,
                        COUNT(units.id) FILTER (WHERE jobs.status IN ('failed', 'dead_lettered'))::bigint AS failed_jobs,
                        COUNT(units.id) FILTER (WHERE jobs.status = 'cancelled')::bigint AS cancelled_jobs,
                        COUNT(*) FILTER (WHERE steps.status = 'skipped')::bigint AS skipped_steps
                    FROM {self.schema}.processing_series_steps steps
                    LEFT JOIN {self.schema}.processing_work_units units ON units.step_id = steps.id
                    LEFT JOIN {self.schema}.processing_jobs jobs ON jobs.id = units.job_id
                    WHERE steps.series_id = %s""",
                    (series_id,),
                )
                counts = cursor.fetchone() or {}
        total = int(counts.get("total_jobs") or 0) + int(counts.get("skipped_steps") or 0)
        completed = int(counts.get("succeeded_jobs") or 0) + int(counts.get("skipped_steps") or 0)
        failed = int(counts.get("failed_jobs") or 0)
        return {
            **series,
            "targets": series.get("selection") or {},
            "steps": steps,
            "progress": {
                "unit": "jobs",
                "total": total,
                "completed": completed,
                "failed": failed,
                "skipped": int(counts.get("skipped_steps") or 0) + int(counts.get("cancelled_jobs") or 0),
                "percent": (completed / total * 100) if total else None,
            },
        }

    def list_processing_series(
        self,
        *,
        project_id: str,
        status: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        resolved_project_id = self._required_project_id(project_id, "list_processing_series")
        bounded_limit = min(max(1, int(limit)), 1000)
        clauses = ["project_id = %s"]
        params: list[Any] = [resolved_project_id]
        statuses = [str(value) for value in (status or []) if value]
        if statuses:
            clauses.append("status = ANY(%s::text[])")
            params.append(statuses)
        params.extend([bounded_limit, max(0, int(offset))])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id FROM {self.schema}.processing_series
                    WHERE {' AND '.join(clauses)}
                    ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
                    tuple(params),
                )
                ids = [str(row["id"]) for row in cursor.fetchall()]
        return [self.get_processing_series(series_id, project_id=resolved_project_id) for series_id in ids]

    def list_processing_series_steps(self, series_id: str, *, project_id: str | None = None, _connection=None) -> list[dict[str, Any]]:
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT steps.*, series.priority AS series_priority,
                               series.submitted_by_user_id, series.submitted_by_username
                    FROM {self.schema}.processing_series_steps steps
                    JOIN {self.schema}.processing_series series ON series.id = steps.series_id
                    WHERE steps.series_id = %s AND (%s::uuid IS NULL OR series.project_id = %s::uuid)
                    ORDER BY steps.step_index""", (series_id, project_id, project_id))
                return cursor.fetchall()

    def list_processing_work_units(self, series_id: str, *, project_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT units.*, jobs.status AS job_status, jobs.stage, jobs.error_message, jobs.result
                    FROM {self.schema}.processing_work_units units
                    JOIN {self.schema}.processing_series series ON series.id = units.series_id
                    JOIN {self.schema}.processing_jobs jobs ON jobs.id = units.job_id
                    WHERE units.series_id = %s AND (%s::uuid IS NULL OR series.project_id = %s::uuid)
                    ORDER BY units.created_at, units.id""", (series_id, project_id, project_id))
                return cursor.fetchall()

    def claim_processing_series_step(self, series_id: str, *, project_id: str, _connection=None) -> dict[str, Any] | None:
        """Atomically grant one director the next step; callers may safely retry."""
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""WITH candidate AS (
                        SELECT steps.id FROM {self.schema}.processing_series_steps steps
                        JOIN {self.schema}.processing_series series ON series.id = steps.series_id
                        WHERE steps.series_id = %s AND series.project_id = %s
                          AND series.status IN ('queued', 'active') AND steps.status = 'queued'
                          AND NOT EXISTS (
                              SELECT 1 FROM {self.schema}.processing_series_steps earlier
                              WHERE earlier.series_id = steps.series_id
                                AND earlier.step_index < steps.step_index
                                AND earlier.status IN ('queued', 'planning', 'active')
                          )
                        ORDER BY steps.step_index FOR UPDATE SKIP LOCKED LIMIT 1
                    ) UPDATE {self.schema}.processing_series_steps steps
                    SET status = 'planning', started_at = COALESCE(started_at, NOW())
                    FROM candidate WHERE steps.id = candidate.id
                    RETURNING steps.*, (SELECT priority FROM {self.schema}.processing_series WHERE id = steps.series_id) AS series_priority,
                    (SELECT submitted_by_user_id FROM {self.schema}.processing_series WHERE id = steps.series_id) AS submitted_by_user_id,
                    (SELECT submitted_by_username FROM {self.schema}.processing_series WHERE id = steps.series_id) AS submitted_by_username""", (series_id, project_id))
                step = cursor.fetchone()
                if step is not None:
                    cursor.execute(f"UPDATE {self.schema}.processing_series SET status = 'active', updated_at = NOW() WHERE id = %s", (series_id,))
        return step

    def reclaim_stale_processing_series_planning_steps(
        self,
        project_id: str | None = None,
        older_than_seconds: float | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return abandoned empty planning steps to the director queue.

        Planning currently spans job creation and work-unit attachment.  This
        conservative recovery only touches old planning steps that never gained
        a work unit, so it cannot duplicate a dispatched job.
        """
        timeout = float(older_than_seconds if older_than_seconds is not None else self.config.queue.lease_seconds)
        bounded_limit = min(max(1, int(limit)), 1000)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""WITH candidate AS (
                        SELECT steps.id
                        FROM {self.schema}.processing_series_steps steps
                        JOIN {self.schema}.processing_series series ON series.id = steps.series_id
                        WHERE steps.status = 'planning'
                          AND (%s::uuid IS NULL OR series.project_id = %s::uuid)
                          AND COALESCE(steps.updated_at, steps.started_at)
                              < NOW() - (%s * INTERVAL '1 second')
                          AND NOT EXISTS (
                              SELECT 1 FROM {self.schema}.processing_work_units units
                              WHERE units.step_id = steps.id
                          )
                        ORDER BY COALESCE(steps.updated_at, steps.started_at)
                        FOR UPDATE SKIP LOCKED
                        LIMIT %s
                    )
                    UPDATE {self.schema}.processing_series_steps steps
                    SET status = 'queued', started_at = NULL, updated_at = NOW()
                    FROM candidate
                    WHERE steps.id = candidate.id
                    RETURNING steps.*, (SELECT project_id FROM {self.schema}.processing_series series WHERE series.id = steps.series_id) AS project_id;
                    """,
                    (project_id, project_id, timeout, bounded_limit),
                )
                rows = cursor.fetchall()
                for row in rows:
                    self._append_job_event(
                        cursor,
                        None,
                        "processing_series.step_reclaimed",
                        {"series_id": str(row["series_id"]), "step_id": str(row["id"]), "project_id": str(row["project_id"])},
                    )
            connection.commit()
        return rows

    def attach_processing_work_units(self, *, series_id: str, step_id: str, job_ids: Sequence[str], matched_count: int, _connection=None) -> None:
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if job_ids:
                    cursor.executemany(
                        f"INSERT INTO {self.schema}.processing_work_units (series_id, step_id, job_id) VALUES (%s, %s, %s) ON CONFLICT (job_id) DO NOTHING",
                        [(series_id, step_id, job_id) for job_id in job_ids],
                    )
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_series_steps SET status = %s, planning_complete = true,
                        matched_count = %s, job_count = %s,
                        skip_reason = CASE WHEN %s = 'skipped' THEN 'no_eligible_units' ELSE NULL END,
                        finished_at = CASE WHEN %s = 'skipped' THEN NOW() ELSE NULL END WHERE id = %s""",
                    ('active' if job_ids else 'skipped', matched_count, len(job_ids),
                     'active' if job_ids else 'skipped', 'active' if job_ids else 'skipped', step_id))
                if not job_ids:
                    cursor.execute(f"""SELECT 1 FROM {self.schema}.processing_series_steps
                        WHERE series_id = %s AND status IN ('queued', 'planning', 'active') LIMIT 1""", (series_id,))
                    if cursor.fetchone() is None:
                        cursor.execute(f"UPDATE {self.schema}.processing_series SET status = 'succeeded', finished_at = NOW(), updated_at = NOW() WHERE id = %s", (series_id,))

    def finish_processing_series_step(self, step_id: str, *, failed: bool, failure_policy: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT steps.*, series.project_id, series.failure_policy AS series_failure_policy
                    FROM {self.schema}.processing_series_steps steps JOIN {self.schema}.processing_series series ON series.id = steps.series_id
                    WHERE steps.id = %s FOR UPDATE""", (step_id,))
                step = cursor.fetchone()
                if step is None or step['status'] != 'active':
                    return step
                policy = step.get('failure_policy') or failure_policy or step['series_failure_policy']
                terminal_status = 'failed' if failed and policy == 'fail_fast' else 'succeeded'
                cursor.execute(f"UPDATE {self.schema}.processing_series_steps SET status = %s, finished_at = NOW() WHERE id = %s", (terminal_status, step_id))
                if terminal_status == 'failed':
                    cursor.execute(f"UPDATE {self.schema}.processing_series SET status = 'failed', finished_at = NOW(), updated_at = NOW() WHERE id = %s", (step['series_id'],))
                    cursor.execute(f"""UPDATE {self.schema}.processing_jobs jobs SET status = 'cancelled', finished_at = NOW(),
                        control_reason = 'series_fail_fast', updated_at = NOW()
                        FROM {self.schema}.processing_work_units units
                        WHERE units.job_id = jobs.id AND units.series_id = %s AND jobs.status IN ('queued', 'leased', 'working', 'paused')""", (step['series_id'],))
                    cursor.execute(f"UPDATE {self.schema}.processing_series_steps SET status = 'cancelled', finished_at = NOW() WHERE series_id = %s AND status IN ('queued', 'planning', 'active')", (step['series_id'],))
                else:
                    cursor.execute(f"SELECT 1 FROM {self.schema}.processing_series_steps WHERE series_id = %s AND status IN ('queued', 'planning', 'active') LIMIT 1", (step['series_id'],))
                    if cursor.fetchone() is None:
                        cursor.execute(f"UPDATE {self.schema}.processing_series SET status = 'succeeded', finished_at = NOW(), updated_at = NOW() WHERE id = %s", (step['series_id'],))
            connection.commit()
        return step

    def advance_processing_series_for_job(self, job_id: str) -> dict[str, Any] | None:
        """Mark a series step terminal only after every attached job is terminal.

        The conditional step update makes duplicate worker completion notifications harmless.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT step_id, series_id FROM {self.schema}.processing_work_units WHERE job_id = %s", (job_id,))
                unit = cursor.fetchone()
                if unit is None:
                    return None
                cursor.execute(
                    f"SELECT status, planning_complete FROM {self.schema}.processing_series_steps WHERE id = %s",
                    (unit["step_id"],),
                )
                step_state = cursor.fetchone()
                if step_state is None or not bool(step_state.get("planning_complete")):
                    return {**unit, "ready": False, "planning": True}
                cursor.execute(f"""SELECT COUNT(*) FILTER (WHERE jobs.status IN ('queued','leased','working','paused')) AS active,
                    COUNT(*) FILTER (WHERE jobs.status IN ('failed','dead_lettered','cancelled')) AS failed
                    FROM {self.schema}.processing_work_units units JOIN {self.schema}.processing_jobs jobs ON jobs.id = units.job_id
                    WHERE units.step_id = %s""", (unit['step_id'],))
                counts = cursor.fetchone()
                if int(counts['active']) > 0:
                    return {**unit, 'ready': False}
                cursor.execute(f"SELECT failure_policy FROM {self.schema}.processing_series WHERE id = %s", (unit['series_id'],))
                series = cursor.fetchone()
        if series is None:
            return None
        self.finish_processing_series_step(unit['step_id'], failed=bool(counts['failed']), failure_policy=series['failure_policy'])
        return {**unit, 'ready': True, 'failed': bool(counts['failed'])}

    def _set_processing_series_status(self, series_id: str, *, project_id: str, status: str, reason: str | None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"UPDATE {self.schema}.processing_series SET status = %s, control_reason = %s, updated_at = NOW(), finished_at = CASE WHEN %s = 'cancelled' THEN NOW() ELSE finished_at END WHERE id = %s AND project_id = %s RETURNING *", (status, reason, status, series_id, project_id))
                row = cursor.fetchone()
            connection.commit()
        return row

    def pause_processing_series(self, series_id: str, *, project_id: str, reason: str | None = None) -> dict[str, Any] | None:
        row = self._set_processing_series_status(series_id, project_id=project_id, status='paused', reason=reason)
        if row is not None:
            self.pause_jobs(project_id=project_id, job_ids=[str(unit['job_id']) for unit in self.list_processing_work_units(series_id, project_id=project_id)], reason=reason)
        return row

    def resume_processing_series(self, series_id: str, *, project_id: str, reason: str | None = None) -> dict[str, Any] | None:
        row = self._set_processing_series_status(series_id, project_id=project_id, status='active', reason=reason)
        if row is not None:
            self.resume_jobs(project_id=project_id, job_ids=[str(unit['job_id']) for unit in self.list_processing_work_units(series_id, project_id=project_id)], reason=reason)
        return row

    def cancel_processing_series(self, series_id: str, *, project_id: str, reason: str | None = None) -> dict[str, Any] | None:
        row = self._set_processing_series_status(series_id, project_id=project_id, status='cancelled', reason=reason)
        if row is not None:
            self.cancel_jobs(project_id=project_id, job_ids=[str(unit['job_id']) for unit in self.list_processing_work_units(series_id, project_id=project_id)], reason=reason)
        return row

    def retry_processing_series(self, series_id: str, *, project_id: str, reason: str | None = None) -> dict[str, Any] | None:
        """Requeue failed/cancelled units without changing the recorded plan."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT * FROM {self.schema}.processing_series WHERE id = %s AND project_id = %s FOR UPDATE", (series_id, project_id))
                series = cursor.fetchone()
                if series is None:
                    return None
                cursor.execute(f"""SELECT jobs.id, jobs.archived_at
                    FROM {self.schema}.processing_jobs jobs
                    JOIN {self.schema}.processing_work_units units ON units.job_id = jobs.id
                    WHERE units.series_id = %s
                      AND jobs.status IN ('failed', 'dead_lettered', 'cancelled')
                    FOR UPDATE OF jobs""", (series_id,))
                retryable_jobs = cursor.fetchall()
                archived_job_ids = [str(job["id"]) for job in retryable_jobs if job["archived_at"] is not None]
                if archived_job_ids:
                    raise ValueError(
                        "Archived processing jobs must be restored before retrying this series: "
                        + ", ".join(archived_job_ids[:10])
                    )
                cursor.execute(f"""UPDATE {self.schema}.processing_jobs jobs SET status = 'queued', lease_expires_at = NULL,
                    worker_id = NULL, lease_token = NULL, error_message = NULL, failure_category = NULL,
                    available_at = NOW(), finished_at = NULL, control_reason = %s, updated_at = NOW()
                    FROM {self.schema}.processing_work_units units WHERE units.job_id = jobs.id AND units.series_id = %s
                    AND jobs.status IN ('failed', 'dead_lettered', 'cancelled')
                    AND jobs.archived_at IS NULL""", (reason, series_id))
                cursor.execute(f"""UPDATE {self.schema}.processing_series_steps steps SET status = 'active', finished_at = NULL
                    WHERE steps.series_id = %s AND steps.status IN ('failed', 'cancelled')
                      AND EXISTS (
                          SELECT 1 FROM {self.schema}.processing_work_units units
                          WHERE units.step_id = steps.id
                      )""", (series_id,))
                cursor.execute(f"UPDATE {self.schema}.processing_series SET status = 'active', finished_at = NULL, control_reason = %s, updated_at = NOW() WHERE id = %s RETURNING *", (reason, series_id))
                row = cursor.fetchone()
            connection.commit()
        return row

    def plan_processing_submission_page(
        self, *, submission_id: str, project_id: str, stage: str, filters: Mapping[str, Any],
        payload_kind: str = "original", boundary: Mapping[str, Any] | None = None,
        planning_cursor: Mapping[str, Any] | None = None, limit: int = 1000, _connection=None,
    ) -> dict[str, Any]:
        """Resolve one stable seek page without counting the complete selection."""
        resolved_project_id = self._required_project_id(project_id, "plan_processing_submission_page")
        bounded_limit = min(max(1, int(limit)), 10_000)
        saved_boundary, saved_cursor = dict(boundary or {}), dict(planning_cursor or {})
        if stage in {"preprocess_frames", "segment"}:
            preprocess_statuses = filters.get("preprocessing_status")
            candidate_statuses = filters.get("candidate_detection_status")
            active_statuses = ["queued", "leased", "working"]
            if stage == "preprocess_frames" and preprocess_statuses:
                preprocess_statuses = list(dict.fromkeys([*preprocess_statuses, *active_statuses]))
            if stage == "segment" and candidate_statuses:
                candidate_statuses = list(dict.fromkeys([*candidate_statuses, *active_statuses]))
            clauses, params = self._frame_status_filters(
                project_id=resolved_project_id, run_id=filters.get("run_id"), asset_id=filters.get("asset_id"),
                asset_ids=filters.get("asset_ids"), frame_ids=filters.get("frame_ids"), collection=None,
                preprocessing_status=preprocess_statuses,
                candidate_detection_status=candidate_statuses,
                start_frame=filters.get("start_frame"), end_frame=filters.get("end_frame"),
            )
            collections = [str(value) for value in filters.get("collection") or [] if value]
            if collections:
                clauses.append("status.collections && %s::text[]")
                params.append(collections)
            base_where = " AND ".join(clauses)
            with self._operation_connection(_connection) as connection:
                with connection.cursor() as cursor:
                    if not saved_boundary.get("created_before"):
                        cursor.execute("SELECT NOW() AS value")
                        saved_boundary = {"created_before": cursor.fetchone()["value"]}
                        saved_boundary["frame_order"] = "asset_frame_v1"
                    asset_frame_order = saved_boundary.get("frame_order") == "asset_frame_v1"
                    if asset_frame_order:
                        seek_clause = "(status.asset_id, status.frame_index, status.frame_id) > (%s::uuid, %s::integer, %s::uuid)"
                        order_clause = "status.asset_id, status.frame_index, status.frame_id"
                        seek_params = [saved_cursor.get("asset_id") or "00000000-0000-0000-0000-000000000000", saved_cursor.get("frame_index", -1), saved_cursor.get("frame_id") or "00000000-0000-0000-0000-000000000000"]
                    else:
                        seek_clause = "(frames.created_at, status.frame_id) > (%s::timestamptz, %s::uuid)"
                        order_clause = "frames.created_at, status.frame_id"
                        seek_params = [saved_cursor.get("created_at") or "-infinity", saved_cursor.get("frame_id") or "00000000-0000-0000-0000-000000000000"]
                    page_clauses = [base_where, "frames.created_at <= %s::timestamptz", seek_clause]
                    page_params = [*params, saved_boundary["created_before"], *seek_params]
                    page_params.append(bounded_limit + 1)
                    payload_ref = (
                        "COALESCE(frames.preprocessed_payload_ref, frames.preprocessed_kvstore_hash)"
                        if stage == "segment" and payload_kind in {"preprocessed", "processed", "corrected"}
                        else "COALESCE(frames.payload_ref, frames.kvstore_hash)"
                    )
                    payload_shape = (
                        "frames.preprocessed_payload_shape"
                        if stage == "segment" and payload_kind in {"preprocessed", "processed", "corrected"}
                        else "frames.payload_shape"
                    )
                    payload_dtype = (
                        "frames.preprocessed_payload_dtype"
                        if stage == "segment" and payload_kind in {"preprocessed", "processed", "corrected"}
                        else "frames.payload_dtype"
                    )
                    cursor.execute(
                        f"""SELECT status.frame_id, status.asset_id, status.run_id, status.frame_index,
                                   {payload_ref} AS payload_ref, {payload_shape} AS payload_shape,
                                   {payload_dtype} AS payload_dtype, frames.created_at AS unit_created_at,
                                   (SELECT reserved.submission_id
                                    FROM {self.schema}.processing_submission_units reserved
                                    WHERE reserved.project_id = status.project_id AND reserved.stage = '{stage}'
                                      AND reserved.unit_id = status.frame_id AND reserved.released_at IS NULL
                                    LIMIT 1) AS reserved_by_submission_id
                        FROM {self.schema}.frame_processing_status status
                        JOIN {self.schema}.frames frames ON frames.id = status.frame_id
                        WHERE {' AND '.join(page_clauses)}
                        ORDER BY {order_clause} LIMIT %s""",
                        tuple(page_params),
                    )
                    rows = cursor.fetchall()
            blocking = next((str(row["reserved_by_submission_id"]) for row in rows
                             if row.get("reserved_by_submission_id") is not None
                             and str(row["reserved_by_submission_id"]) != submission_id), None)
            if blocking is not None:
                rows = rows[:next(index for index, row in enumerate(rows)
                                  if str(row.get("reserved_by_submission_id") or "") == blocking)]
                has_more = True
            else:
                has_more = len(rows) > bounded_limit
                rows = rows[:bounded_limit]
            next_cursor = saved_cursor if not rows else {
                "created_at": rows[-1]["unit_created_at"], "frame_id": str(rows[-1]["frame_id"]),
            }
            if rows and saved_boundary.get("frame_order") == "asset_frame_v1":
                next_cursor.update({"asset_id": str(rows[-1]["asset_id"]), "frame_index": rows[-1]["frame_index"]})
            return {"rows": rows, "boundary": saved_boundary, "cursor": next_cursor,
                    "has_more": has_more, "waiting_for_submission_id": blocking}

        if stage != "roi_refinement":
            raise ValueError(f"Unsupported processing stage: {stage}.")
        roi_statuses = filters.get("roi_refinement_status")
        if roi_statuses:
            roi_statuses = list(dict.fromkeys([*roi_statuses, "queued", "leased", "working"]))
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id, run_id=filters.get("run_id"), asset_id=filters.get("asset_id"),
            asset_ids=filters.get("asset_ids"), frame_ids=filters.get("frame_ids"), collection=None,
            roi_refinement_status=roi_statuses,
            candidate_detection_status=filters.get("candidate_detection_status"),
            preprocessing_status=filters.get("preprocessing_status"),
            start_frame=filters.get("start_frame"), end_frame=filters.get("end_frame"),
        )
        collections = [str(value) for value in filters.get("collection") or [] if value]
        if collections:
            clauses.append("status.collections && %s::text[]")
            params.append(collections)
        clauses.append("detections.roi_payload_ref IS NOT NULL")
        area_clauses, area_params = self._candidate_bbox_area_clauses(
            min_area=filters.get("min_area"), max_area=filters.get("max_area"),
        )
        clauses.extend(area_clauses)
        params.extend(area_params)
        refinement_clause = self._candidate_refinement_state_clause(
            schema=self.schema, refinement_states=filters.get("refinement_state"),
        )
        if refinement_clause:
            clauses.append(refinement_clause)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if not saved_boundary.get("created_before"):
                    cursor.execute("SELECT NOW() AS value")
                    saved_boundary = {"created_before": cursor.fetchone()["value"], "roi_order": "generation_v1"}
                generation_order = saved_boundary.get("roi_order") == "generation_v1"
                if generation_order:
                    seek_clause = "(detections.created_at, status.asset_id, status.frame_index, detections.frame_id, detections.roi_index, detections.id) > (%s::timestamptz, %s::uuid, %s::integer, %s::uuid, %s::integer, %s::uuid)"
                    order_clause = "detections.created_at, status.asset_id, status.frame_index, detections.frame_id, detections.roi_index, detections.id"
                    seek_params = [saved_cursor.get("created_at") or "-infinity", saved_cursor.get("asset_id") or "00000000-0000-0000-0000-000000000000", saved_cursor.get("frame_index", -1), saved_cursor.get("frame_id") or "00000000-0000-0000-0000-000000000000", saved_cursor.get("roi_index", -1), saved_cursor.get("detection_id") or "00000000-0000-0000-0000-000000000000"]
                else:
                    seek_clause = "(detections.created_at, detections.id) > (%s::timestamptz, %s::uuid)"
                    order_clause = "detections.created_at, detections.id"
                    seek_params = [saved_cursor.get("created_at") or "-infinity", saved_cursor.get("detection_id") or "00000000-0000-0000-0000-000000000000"]
                cursor.execute(
                    f"""SELECT detections.id AS detection_id, detections.frame_id, status.asset_id,
                               status.run_id, status.frame_index, detections.roi_index, detections.bbox_w, detections.bbox_h,
                               detections.crop_bbox_w, detections.crop_bbox_h,
                               detections.roi_payload_ref IS NOT NULL AS has_roi_payload,
                               detections.roi_shape, detections.roi_dtype,
                               detections.mask_payload_ref IS NOT NULL AS has_mask_payload,
                               detections.mask_shape, detections.mask_dtype,
                               {"frames.preprocessed_payload_shape" if payload_kind in {"preprocessed", "processed", "corrected"} else "frames.payload_shape"} AS frame_payload_shape,
                               {"frames.preprocessed_payload_dtype" if payload_kind in {"preprocessed", "processed", "corrected"} else "frames.payload_dtype"} AS frame_payload_dtype,
                               detections.created_at AS unit_created_at,
                               (SELECT reserved.submission_id
                                FROM {self.schema}.processing_submission_units reserved
                                WHERE reserved.project_id = status.project_id AND reserved.stage = 'roi_refinement'
                                  AND reserved.unit_id = detections.id AND reserved.released_at IS NULL
                                LIMIT 1) AS reserved_by_submission_id
                    FROM {self.schema}.detection_candidate detections
                    JOIN {self.schema}.frame_processing_status status ON status.frame_id = detections.frame_id
                    JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                    WHERE {' AND '.join(clauses)}
                      AND detections.created_at <= %s::timestamptz
                      AND {seek_clause}
                    ORDER BY {order_clause} LIMIT %s""",
                    tuple([*params, saved_boundary["created_before"], *seek_params, bounded_limit + 1]),
                )
                rows = cursor.fetchall()
        blocking = next((str(row["reserved_by_submission_id"]) for row in rows
                         if row.get("reserved_by_submission_id") is not None
                         and str(row["reserved_by_submission_id"]) != submission_id), None)
        if blocking is not None:
            rows = rows[:next(index for index, row in enumerate(rows)
                              if str(row.get("reserved_by_submission_id") or "") == blocking)]
            has_more = True
        else:
            has_more = len(rows) > bounded_limit
            rows = rows[:bounded_limit]
        next_cursor = saved_cursor if not rows else {
            "created_at": rows[-1]["unit_created_at"], "detection_id": str(rows[-1]["detection_id"]),
        }
        if rows and saved_boundary.get("roi_order") == "generation_v1":
            next_cursor.update({"asset_id": str(rows[-1]["asset_id"]), "frame_index": rows[-1]["frame_index"],
                                "frame_id": str(rows[-1]["frame_id"]), "roi_index": rows[-1]["roi_index"]})
        return {"rows": rows, "boundary": saved_boundary, "cursor": next_cursor,
                "has_more": has_more, "waiting_for_submission_id": blocking}

    def lock_processing_submission_page(
        self, *, project_id: str, stage: str, unit_ids: Sequence[str],
        filters: Mapping[str, Any], _connection=None,
    ) -> list[str]:
        """Revalidate a selected page under row locks immediately before job creation."""
        if not unit_ids:
            return []
        resolved_project_id = self._required_project_id(project_id, "lock_processing_submission_page")
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                if stage == "roi_refinement":
                    area_clauses, area_params = self._candidate_bbox_area_clauses(
                        min_area=filters.get("min_area"), max_area=filters.get("max_area"),
                    )
                    area_where = "".join(f" AND {clause}" for clause in area_clauses)
                    cursor.execute(
                        f"""SELECT detections.id FROM {self.schema}.detection_candidate detections
                        JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                        JOIN {self.schema}.raw_assets assets ON assets.id = frames.asset_id
                        WHERE assets.project_id = %s AND detections.id = ANY(%s::uuid[])
                          AND detections.roi_payload_ref IS NOT NULL
                          {area_where}
                        FOR UPDATE OF detections""",
                        tuple([resolved_project_id, list(unit_ids), *area_params]),
                    )
                    locked = {str(row["id"]) for row in cursor.fetchall()}
                    refinement_states = {str(value) for value in filters.get("refinement_state") or ["unrefined"]}
                    if refinement_states == {"unrefined"}:
                        cursor.execute(
                            f"""SELECT DISTINCT candidate_detection_id AS id FROM {self.schema}.detections_refined
                            WHERE candidate_detection_id = ANY(%s::uuid[])""",
                            (list(locked),),
                        )
                        locked.difference_update(str(row["id"]) for row in cursor.fetchall())
                    return [unit_id for unit_id in unit_ids if unit_id in locked]
                status_column = "preprocessing_status" if stage == "preprocess_frames" else "candidate_detection_status"
                filter_key = "preprocessing_status" if stage == "preprocess_frames" else "candidate_detection_status"
                eligible = [self._normalize_frame_processing_status(value) for value in filters.get(filter_key) or []]
                cursor.execute(
                    f"""SELECT frame_id, {status_column} AS stage_status
                    FROM {self.schema}.frame_processing_status
                    WHERE project_id = %s AND frame_id = ANY(%s::uuid[]) FOR UPDATE""",
                    (resolved_project_id, list(unit_ids)),
                )
                rows = cursor.fetchall()
                eligible_ids = {
                    str(row["frame_id"]) for row in rows
                    if not eligible or row["stage_status"] in eligible
                }
                return [unit_id for unit_id in unit_ids if unit_id in eligible_ids]

    def plan_preprocess_frames(
        self,
        *,
        project_id: str,
        filters: dict[str, Any],
        _connection=None,
    ) -> list[dict[str, Any]]:
        """Resolve project frames for backend-owned preprocessing queue planning."""
        resolved_project_id = self._required_project_id(project_id, "plan_preprocess_frames")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id,
            run_id=filters.get("run_id"),
            asset_id=filters.get("asset_id"),
            asset_ids=filters.get("asset_ids"),
            frame_ids=filters.get("frame_ids"),
            collection=None,
            preprocessing_status=filters.get("preprocessing_status"),
            start_frame=filters.get("start_frame"),
            end_frame=filters.get("end_frame"),
        )
        collections = [str(value) for value in filters.get("collection") or [] if value]
        if collections:
            clauses.append("status.collections && %s::text[]")
            params.append(collections)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT status.frame_id, status.asset_id, status.run_id, status.frame_index,
                           COALESCE(frames.payload_ref, frames.kvstore_hash) AS payload_ref,
                           frames.payload_shape, frames.payload_dtype
                    FROM {self.schema}.frame_processing_status status
                    JOIN {self.schema}.frames frames ON frames.id = status.frame_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY status.asset_id, status.frame_index, status.frame_id
                    """,
                    tuple(params),
                )
                return cursor.fetchall()

    def plan_segment_frames(self, *, project_id: str, filters: dict[str, Any], payload_kind: str, _connection=None) -> list[dict[str, Any]]:
        resolved_project_id = self._required_project_id(project_id, "plan_segment_frames")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id, run_id=filters.get("run_id"), asset_id=filters.get("asset_id"),
            asset_ids=filters.get("asset_ids"), frame_ids=filters.get("frame_ids"),
            collection=None, candidate_detection_status=filters.get("candidate_detection_status"),
            preprocessing_status=filters.get("preprocessing_status"), start_frame=filters.get("start_frame"), end_frame=filters.get("end_frame"),
        )
        collections = [str(value) for value in filters.get("collection") or [] if value]
        if collections:
            clauses.append("status.collections && %s::text[]")
            params.append(collections)
        payload_ref = "COALESCE(frames.preprocessed_payload_ref, frames.preprocessed_kvstore_hash)" if payload_kind in {"preprocessed", "processed", "corrected"} else "COALESCE(frames.payload_ref, frames.kvstore_hash)"
        payload_shape = "frames.preprocessed_payload_shape" if payload_kind in {"preprocessed", "processed", "corrected"} else "frames.payload_shape"
        payload_dtype = "frames.preprocessed_payload_dtype" if payload_kind in {"preprocessed", "processed", "corrected"} else "frames.payload_dtype"
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                cursor.execute(f"""SELECT status.frame_id, status.asset_id, status.run_id, status.frame_index,
                    {payload_ref} AS payload_ref, {payload_shape} AS payload_shape, {payload_dtype} AS payload_dtype
                    FROM {self.schema}.frame_processing_status status JOIN {self.schema}.frames frames ON frames.id = status.frame_id
                    WHERE {' AND '.join(clauses)} ORDER BY status.asset_id, status.frame_index, status.frame_id""", tuple(params))
                return cursor.fetchall()

    def plan_roi_refinement_detections(
        self, *, project_id: str, filters: dict[str, Any],
        frame_payload_kind: str = "preprocessed", _connection=None,
    ) -> list[dict[str, Any]]:
        resolved_project_id = self._required_project_id(project_id, "plan_roi_refinement_detections")
        clauses, params = self._frame_status_filters(
            project_id=resolved_project_id, run_id=filters.get("run_id"), asset_id=filters.get("asset_id"),
            asset_ids=filters.get("asset_ids"), frame_ids=filters.get("frame_ids"), collection=None,
            roi_refinement_status=filters.get("roi_refinement_status"),
            candidate_detection_status=filters.get("candidate_detection_status"),
            preprocessing_status=filters.get("preprocessing_status"),
            start_frame=filters.get("start_frame"), end_frame=filters.get("end_frame"),
        )
        collections = [str(value) for value in filters.get("collection") or [] if value]
        if collections:
            clauses.append("status.collections && %s::text[]")
            params.append(collections)
        clauses.append("detections.roi_payload_ref IS NOT NULL")
        area_clauses, area_params = self._candidate_bbox_area_clauses(
            min_area=filters.get("min_area"), max_area=filters.get("max_area"),
        )
        clauses.extend(area_clauses)
        params.extend(area_params)
        refinement_clause = self._candidate_refinement_state_clause(
            schema=self.schema,
            refinement_states=filters.get("refinement_state"),
        )
        if refinement_clause:
            clauses.append(refinement_clause)
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                frame_payload_shape = (
                    "frames.preprocessed_payload_shape"
                    if frame_payload_kind in {"preprocessed", "processed", "corrected"}
                    else "frames.payload_shape"
                )
                frame_payload_dtype = (
                    "frames.preprocessed_payload_dtype"
                    if frame_payload_kind in {"preprocessed", "processed", "corrected"}
                    else "frames.payload_dtype"
                )
                cursor.execute(f"""SELECT detections.id AS detection_id, detections.frame_id, status.asset_id, status.run_id,
                    detections.roi_index, detections.created_at AS unit_created_at, status.frame_index, detections.bbox_w, detections.bbox_h,
                    detections.crop_bbox_w, detections.crop_bbox_h,
                    detections.roi_payload_ref IS NOT NULL AS has_roi_payload,
                    detections.roi_shape, detections.roi_dtype,
                    detections.mask_payload_ref IS NOT NULL AS has_mask_payload,
                    detections.mask_shape, detections.mask_dtype,
                    {frame_payload_shape} AS frame_payload_shape,
                    {frame_payload_dtype} AS frame_payload_dtype
                    FROM {self.schema}.detection_candidate detections
                    JOIN {self.schema}.frame_processing_status status ON status.frame_id = detections.frame_id
                    JOIN {self.schema}.frames frames ON frames.id = detections.frame_id
                    WHERE {' AND '.join(clauses)} ORDER BY detections.created_at, status.asset_id, status.frame_index, detections.frame_id, detections.roi_index, detections.id""", tuple(params))
                return cursor.fetchall()

    @staticmethod
    def _candidate_refinement_state_clause(*, schema: str, refinement_states: Sequence[str] | None) -> str | None:
        states = {str(state).strip().lower() for state in (refinement_states or ["unrefined"]) if str(state).strip()}
        if not states or states == {"refined", "unrefined"}:
            return None
        exists_clause = (
            f"EXISTS (SELECT 1 FROM {schema}.detections_refined refined "
            "WHERE refined.candidate_detection_id = detections.id)"
        )
        if states == {"refined"}:
            return exists_clause
        if states == {"unrefined"}:
            return f"NOT {exists_clause}"
        return None

    def create_preprocess_jobs(
        self,
        *,
        project_id: str,
        jobs: Sequence[dict[str, Any]],
        eligible_statuses: Sequence[str],
        priority: int | None = None,
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
        _connection=None,
    ) -> list[dict[str, Any]]:
        """Create planned preprocessing jobs and queue their frames atomically."""
        if not jobs:
            return []
        resolved_project_id = self._required_project_id(project_id, "create_preprocess_jobs")
        created: list[dict[str, Any]] = []
        with self._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                all_frame_ids = [frame_id for job in jobs for frame_id in job["frame_ids"]]
                self._ensure_project_scope(cursor, resolved_project_id, frame_ids=all_frame_ids)
                normalized_statuses = [self._normalize_frame_processing_status(status) for status in eligible_statuses]
                cursor.execute(
                    f"""
                    SELECT frame_id
                    FROM {self.schema}.frame_processing_status
                    WHERE project_id = %s
                      AND frame_id = ANY(%s::uuid[])
                      AND preprocessing_status = ANY(%s)
                    FOR UPDATE
                    """,
                    (resolved_project_id, all_frame_ids, normalized_statuses),
                )
                eligible_frame_ids = {str(row["frame_id"]) for row in cursor.fetchall()}
                missing = [frame_id for frame_id in all_frame_ids if frame_id not in eligible_frame_ids]
                if missing:
                    raise ValueError(
                        "Some frames are no longer eligible for preprocessing: " + ", ".join(missing[:10])
                    )
                for job in jobs:
                    progress = job.get("progress") or _initial_job_progress(
                        PipelineStage.PREPROCESS_FRAMES.value,
                        JobStatus.QUEUED.value,
                        dict(job.get("payload") or {}),
                    )
                    cursor.execute(
                        f"""
                        INSERT INTO {self.schema}.processing_jobs
                            (project_id, run_id, asset_id, stage, status, priority, attempt_count, max_attempts, payload, progress, summary,
                             submitted_by_user_id, submitted_by_username)
                        VALUES (%s, %s, %s, 'preprocess_frames'::{self.schema}.stage_name,
                                'queued'::{self.schema}.job_status, %s, 0, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                        RETURNING *
                        """,
                        (
                            resolved_project_id,
                            job.get("run_id"),
                            job.get("asset_id"),
                            priority if priority is not None else self.config.queue.default_priority,
                            self.config.queue.max_attempts,
                            json.dumps(json_ready(job["payload"])),
                            json.dumps(json_ready(progress)),
                            job["summary"],
                            submitted_by_user_id,
                            submitted_by_username,
                        ),
                    )
                    row = cursor.fetchone()
                    self._append_job_event(cursor, row["id"], "job.created", {"stage": "preprocess_frames", "status": "queued", "project_id": resolved_project_id})
                    self._upsert_frame_stage_status_in_cursor(
                        cursor,
                        project_id=resolved_project_id,
                        frame_ids=job["frame_ids"],
                        stage=PipelineStage.PREPROCESS_FRAMES.value,
                        status=JobStatus.QUEUED.value,
                        job_id=str(row["id"]),
                    )
                    created.append(row)
                self._touch_processing_status_snapshot_in_cursor(cursor, project_id=resolved_project_id)
        return created

    def update_job_payload(self, job_id: str, payload: dict[str, Any], summary: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET payload = %s::jsonb,
                        summary = COALESCE(%s, summary),
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (json.dumps(json_ready(payload)), summary, job_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(
                        cursor,
                        job_id,
                        "job.payload_updated",
                        {"summary": summary, "payload": payload},
                    )
            connection.commit()
        return row

    def update_job_progress(
        self,
        job_id: str,
        progress: dict[str, Any],
        *,
        summary: str | None = None,
        log_message: str | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET progress = jsonb_set(%s::jsonb, '{{recorded_at}}', to_jsonb(NOW()), true),
                        summary = COALESCE(%s, summary),
                        updated_at = NOW()
                    WHERE id = %s
                      AND (%s::text IS NULL OR (worker_id = %s AND lease_token = %s::uuid AND status IN ('leased', 'working')))
                    RETURNING *;
                    """,
                    (
                        json.dumps(json_ready(progress)),
                        summary,
                        job_id,
                        worker_id,
                        worker_id,
                        lease_token,
                    ),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(
                        cursor,
                        job_id,
                        "job.progress_updated",
                        {
                            "progress": progress,
                            "summary": summary,
                            "log_message": log_message,
                            "project_id": row.get("project_id"),
                            "run_id": row.get("run_id"),
                            "asset_id": row.get("asset_id"),
                        },
                    )
            connection.commit()
        return row

    def append_job_event(self, job_id: str | None, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                row = self._append_job_event(cursor, job_id, event_type, payload)
            connection.commit()
        return row

    def append_log(
        self,
        *,
        event_type: str,
        message: str | None = None,
        level: str = "info",
        logger: str = "pelagia",
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_id: str | None = None,
        worker_id: str | None = None,
        request_id: str | None = None,
        duration_ms: float | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if project_id is not None:
            return self._write_output(
                self._log_record(
                    context={
                        "project_id": str(project_id),
                        "run_id": None if run_id is None else str(run_id),
                        "asset_id": None if asset_id is None else str(asset_id),
                        "job_id": None if job_id is None else str(job_id),
                    },
                    event_type=event_type,
                    message=message,
                    level=level,
                    logger=logger,
                    worker_id=worker_id,
                    request_id=request_id,
                    duration_ms=duration_ms,
                    payload=payload,
                ),
                stream="logs",
            )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                row = self._append_log(
                    cursor,
                    event_type=event_type,
                    message=message,
                    level=level,
                    logger=logger,
                    project_id=project_id,
                    run_id=run_id,
                    asset_id=asset_id,
                    job_id=job_id,
                    worker_id=worker_id,
                    request_id=request_id,
                    duration_ms=duration_ms,
                    payload=payload,
                )
            connection.commit()
        return row

    @staticmethod
    def _log_record(
        *,
        context: Mapping[str, str | None],
        event_type: str,
        message: str | None,
        level: str,
        logger: str,
        worker_id: str | None,
        request_id: str | None,
        duration_ms: float | None,
        payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            **context,
            "level": str(level).lower(),
            "logger": str(logger),
            "event_type": str(event_type),
            "message": message,
            "worker_id": None if worker_id is None else str(worker_id),
            "request_id": request_id,
            "duration_ms": duration_ms,
            "payload": json_ready(payload or {}),
        }

    def _output_context(
        self,
        cursor,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_id: str | None = None,
    ) -> dict[str, str | None]:
        """Resolve output ownership inside the caller's transaction."""

        resolved = {
            "project_id": None if project_id is None else str(project_id),
            "run_id": None if run_id is None else str(run_id),
            "asset_id": None if asset_id is None else str(asset_id),
            "job_id": None if job_id is None else str(job_id),
        }
        if job_id is not None and resolved["project_id"] is None:
            cursor.execute(
                f"SELECT project_id, run_id, asset_id FROM {self.schema}.processing_jobs WHERE id = %s",
                (job_id,),
            )
            row = cursor.fetchone()
            if row is not None:
                for key in ("project_id", "run_id", "asset_id"):
                    if resolved[key] is None and row.get(key) is not None:
                        resolved[key] = str(row[key])
        if resolved["project_id"] is None and run_id is not None:
            cursor.execute(f"SELECT project_id FROM {self.schema}.runs WHERE id = %s", (run_id,))
            row = cursor.fetchone()
            if row is not None and row.get("project_id") is not None:
                resolved["project_id"] = str(row["project_id"])
        if resolved["project_id"] is None and asset_id is not None:
            cursor.execute(f"SELECT project_id FROM {self.schema}.raw_assets WHERE id = %s", (asset_id,))
            row = cursor.fetchone()
            if row is not None and row.get("project_id") is not None:
                resolved["project_id"] = str(row["project_id"])
        return resolved

    def _queue_output(self, cursor, record: dict[str, Any], *, stream: str) -> dict[str, Any]:
        connection = getattr(cursor, "_output_connection", None)
        if connection is None:
            # Repository-owned cursors always carry a transaction queue. This
            # compatibility path supports narrowly injected cursor doubles.
            return self._write_output(record, stream=stream)
        return connection.queue_output(record, stream=stream)

    def _append_log(
        self,
        cursor,
        *,
        event_type: str,
        message: str | None = None,
        level: str = "info",
        logger: str = "pelagia",
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_id: str | None = None,
        worker_id: str | None = None,
        request_id: str | None = None,
        duration_ms: float | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context = self._output_context(
            cursor,
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            job_id=job_id,
        )
        if context["project_id"] is None:
            raise ValueError("project_id is required when it cannot be derived from an existing resource.")
        record = self._log_record(
            context=context,
            event_type=event_type,
            message=message,
            level=level,
            logger=logger,
            worker_id=worker_id,
            request_id=request_id,
            duration_ms=duration_ms,
            payload=payload,
        )
        return self._queue_output(cursor, record, stream="logs")

    def _append_job_event(
        self,
        cursor,
        job_id: str | None,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        log_payload = dict(payload or {})
        context = self._output_context(
            cursor,
            project_id=log_payload.get("project_id"),
            run_id=log_payload.get("run_id"),
            asset_id=log_payload.get("asset_id"),
            job_id=job_id,
        )
        record = {
            **context,
            "level": _event_level(event_type),
            "logger": "pelagia.jobs",
            "event_type": str(event_type),
            "message": _event_message(event_type, log_payload),
            "worker_id": None if log_payload.get("worker_id") is None else str(log_payload["worker_id"]),
            "request_id": None,
            "duration_ms": None,
            "payload": json_ready(log_payload),
        }
        return self._queue_output(cursor, record, stream="events")

    def _append_worker_event(
        self,
        cursor,
        event_type: str,
        worker_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_payload = {"worker_id": worker_id}
        resolved_payload.update(payload or {})
        return self._append_job_event(cursor, None, event_type, resolved_payload)

    def list_job_events(
        self,
        *,
        project_id: str | None = None,
        after_id: int | None = None,
        run_id: str | None = None,
        job_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
        ascending: bool = False,
    ) -> list[dict[str, Any]]:
        return self.output_store.list_job_events(
            project_id=project_id,
            after_id=after_id,
            run_id=run_id,
            job_id=job_id,
            limit=limit,
            offset=max(0, int(offset)),
            ascending=ascending,
        )

    def list_logs(
        self,
        *,
        project_id: str | None = None,
        after_id: int | None = None,
        before_id: int | None = None,
        level: str | None = None,
        event_type: str | None = None,
        logger: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        job_id: str | None = None,
        worker_id: str | None = None,
        request_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        rows = self.output_store.list_logs(
            project_id=project_id,
            after_id=after_id,
            before_id=before_id,
            level=level,
            event_type=event_type,
            logger=logger,
            run_id=run_id,
            asset_id=asset_id,
            job_id=job_id,
            worker_id=worker_id,
            request_id=request_id,
            limit=limit,
            offset=max(0, int(offset)),
        )
        # Projectless worker lifecycle output remains available through the
        # event journal but was never part of the structured log surface.
        return [row for row in rows if row.get("stream") != "events" or row.get("project_id") is not None]

    def prune_operational_logs(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Compress rotated output and remove expired file segments."""

        return self.output_store.prune(dry_run=dry_run)

    def set_job_priority(
        self,
        job_id: str,
        priority: int,
        reason: str | None = None,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        clauses = ["id = %s"]
        params: list[Any] = [job_id]
        if project_id:
            clauses.append("project_id = %s")
            params.append(project_id)
        params = [priority, reason, *params]
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET priority = %s,
                        control_reason = COALESCE(%s, control_reason),
                        updated_at = NOW()
                    WHERE {' AND '.join(clauses)}
                    RETURNING *;
                    """,
                    tuple(params),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(
                        cursor,
                        job_id,
                        "job.priority_updated",
                        {"priority": priority, "reason": reason},
                    )
            connection.commit()
        return row

    def pause_job(
        self,
        job_id: str,
        reason: str | None = None,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        current = self.get_job(job_id, project_id=project_id)
        if current is None:
            return None
        with self.connect() as connection:
            with connection.cursor() as cursor:
                if current["status"] == JobStatus.QUEUED.value:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.processing_jobs
                        SET status = 'paused',
                            control_reason = %s,
                            updated_at = NOW()
                        WHERE id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                        RETURNING *;
                        """,
                        (reason, job_id, project_id, project_id),
                    )
                elif current["status"] == JobStatus.LEASED.value:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.processing_jobs
                        SET control_reason = %s,
                            updated_at = NOW()
                        WHERE id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                        RETURNING *;
                        """,
                        (f"pause_requested:{reason or 'user_requested'}", job_id, project_id, project_id),
                    )
                else:
                    cursor.execute(
                        f"""
                        SELECT *
                        FROM {self.schema}.processing_jobs
                        WHERE id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                        """,
                        (job_id, project_id, project_id),
                    )
                row = cursor.fetchone()
                if row is not None:
                    if current["status"] == JobStatus.QUEUED.value:
                        self._append_job_event(
                            cursor,
                            job_id,
                            "job.paused",
                            {"reason": reason, "previous_status": current["status"]},
                        )
                    elif current["status"] == JobStatus.LEASED.value:
                        self._append_job_event(
                            cursor,
                            job_id,
                            "job.pause_requested",
                            {"reason": reason, "previous_status": current["status"]},
                        )
            connection.commit()
        return row

    def pause_jobs(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Pause matching queued work and cooperatively request pauses for running work."""
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        clauses.append("status IN ('queued', 'leased', 'working')")
        where = f"WHERE {' AND '.join(clauses)}"
        requested_reason = f"pause_requested:{reason or 'user_requested'}"
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH matched AS (
                        SELECT id, status AS previous_status
                        FROM {self.schema}.processing_jobs
                        {where}
                    )
                    UPDATE {self.schema}.processing_jobs jobs
                    SET status = CASE WHEN matched.previous_status = 'queued'
                                      THEN 'paused'::{self.schema}.job_status
                                      ELSE jobs.status END,
                        control_reason = CASE WHEN matched.previous_status = 'queued' THEN %s ELSE %s END,
                        updated_at = NOW()
                    FROM matched
                    WHERE jobs.id = matched.id
                    RETURNING jobs.*, matched.previous_status;
                    """,
                    tuple([*params, reason, requested_reason]),
                )
                rows = cursor.fetchall()
                for row in rows:
                    was_queued = row["previous_status"] == JobStatus.QUEUED.value
                    self._append_job_event(
                        cursor,
                        row["id"],
                        "job.paused" if was_queued else "job.pause_requested",
                        {"reason": reason, "previous_status": row["previous_status"]},
                    )
            connection.commit()
        paused_count = sum(row["previous_status"] == JobStatus.QUEUED.value for row in rows)
        return {
            "matched_count": len(rows),
            "paused_count": paused_count,
            "pause_requested_count": len(rows) - paused_count,
            "jobs": rows,
        }

    def resume_jobs(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Resume matching paused work as queued work."""
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        clauses.append("status = 'paused'")
        where = f"WHERE {' AND '.join(clauses)}"
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET status = 'queued',
                        control_reason = %s,
                        lease_expires_at = NULL,
                        lease_token = NULL,
                        worker_id = NULL,
                        available_at = NOW(),
                        finished_at = NULL,
                        updated_at = NOW()
                    {where}
                    RETURNING *;
                    """,
                    tuple([reason, *params]),
                )
                rows = cursor.fetchall()
                for row in rows:
                    self._append_job_event(cursor, row["id"], "job.resumed", {"reason": reason})
            connection.commit()
        return {"matched_count": len(rows), "resumed_count": len(rows), "jobs": rows}

    def finalize_cancelled_job(
        self, job_id: str, *, worker_id: str, lease_token: str,
    ) -> dict[str, Any] | None:
        """Acknowledge a cooperative child cancellation under its current lease."""
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {self.schema}.processing_jobs
                    SET status='cancelled', worker_id=NULL, lease_token=NULL,
                        lease_expires_at=NULL, finished_at=NOW(), updated_at=NOW()
                    WHERE id=%s AND worker_id=%s AND lease_token=%s::uuid
                        AND status IN ('leased','working')
                        AND starts_with(COALESCE(control_reason,''),'cancel_requested:')
                    RETURNING *""", (job_id, worker_id, lease_token),
            )
            row = cursor.fetchone()
            if row is not None:
                self._append_job_event(cursor, job_id, 'job.cancelled', {'finalized': True, 'worker_id': worker_id})
            connection.commit()
        return row

    def finalize_paused_job(
        self,
        job_id: str,
        *,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET status = 'paused',
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        lease_token = NULL,
                        updated_at = NOW()
                    WHERE id = %s
                      AND (%s::text IS NULL OR (worker_id = %s AND lease_token = %s::uuid AND status IN ('leased', 'working')))
                    RETURNING *;
                    """,
                    (job_id, worker_id, worker_id, lease_token),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(cursor, job_id, "job.paused", {"finalized": True, "worker_id": worker_id})
            connection.commit()
        return row

    def resume_job(
        self,
        job_id: str,
        reason: str | None = None,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET status = 'queued',
                        control_reason = %s,
                        lease_expires_at = NULL,
                        lease_token = NULL,
                        worker_id = NULL,
                        available_at = NOW(),
                        finished_at = NULL,
                        updated_at = NOW()
                    WHERE id = %s AND status = 'paused'
                      AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    RETURNING *;
                    """,
                    (reason, job_id, project_id, project_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(cursor, job_id, "job.resumed", {"reason": reason})
            connection.commit()
        return row

    def get_status_summary(self, *, project_id: str | None = None) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                job_clauses: list[str] = []
                job_params: list[Any] = []
                if project_id:
                    job_clauses.append("project_id = %s")
                    job_params.append(project_id)
                job_where = f"WHERE {' AND '.join(job_clauses)}" if job_clauses else ""
                cursor.execute(
                    f"""
                    SELECT status, COUNT(*) AS count
                    FROM {self.schema}.processing_jobs
                    {job_where}
                    GROUP BY status
                    """,
                    tuple(job_params),
                )
                job_counts = {row["status"]: row["count"] for row in cursor.fetchall()}
                cursor.execute(f"SELECT COUNT(*) AS count FROM {self.schema}.worker_sessions")
                total_workers = cursor.fetchone()["count"]
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS count
                    FROM {self.schema}.worker_sessions
                    WHERE last_heartbeat >= NOW() - (%s * INTERVAL '1 second')
                    """,
                    (self.config.queue.heartbeat_interval_seconds * 2,),
                )
                online_workers = cursor.fetchone()["count"]
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS count
                    FROM {self.schema}.worker_sessions
                    WHERE status = 'working'
                      AND last_heartbeat >= NOW() - (%s * INTERVAL '1 second')
                    """,
                    (self.config.queue.heartbeat_interval_seconds * 2,),
                )
                busy_workers = cursor.fetchone()["count"]
        return {
            "queue": job_counts,
            "workers": {
                "total": total_workers,
                "online": online_workers,
                "busy": busy_workers,
            },
        }

    def touch_worker(
        self,
        worker_id: str,
        status: str,
        leased_job_id: str | None = None,
        capabilities: Sequence[str] | None = None,
        metadata: dict[str, Any] | None = None,
        pid: int | None = None,
        shutdown_requested: bool | None = None,
    ) -> dict[str, Any]:
        # Heartbeats must not clear an operator's concurrent shutdown request.
        # Only callers that explicitly pass a boolean may change this flag.
        shutdown_sql = (
            "worker_sessions.shutdown_requested"
            if shutdown_requested is None
            else "EXCLUDED.shutdown_requested"
        )
        metadata_sql = (
            "worker_sessions.metadata || EXCLUDED.metadata"
            if shutdown_requested is None
            else "(worker_sessions.metadata - 'shutdown_reason' - 'shutdown_actor_id') || EXCLUDED.metadata"
        )
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.schema}.worker_sessions
                    (worker_id, pid, status, leased_job_id, capabilities, metadata, shutdown_requested, last_heartbeat)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, COALESCE(%s, false), NOW())
                    ON CONFLICT (worker_id) DO UPDATE SET
                        pid = COALESCE(EXCLUDED.pid, worker_sessions.pid),
                        status = CASE
                            WHEN worker_sessions.shutdown_requested
                                 AND EXCLUDED.status IN ('idle', 'working')
                                THEN 'draining'
                            ELSE EXCLUDED.status
                        END,
                        leased_job_id = EXCLUDED.leased_job_id,
                        capabilities = EXCLUDED.capabilities,
                        metadata = {metadata_sql},
                        shutdown_requested = {shutdown_sql},
                        last_heartbeat = NOW()
                    RETURNING *;
                    """,
                    (
                        worker_id,
                        pid,
                        status,
                        leased_job_id,
                        json.dumps(list(capabilities or [])),
                        json.dumps(json_ready(metadata or {})),
                        shutdown_requested,
                    ),
                )
                row = cursor.fetchone()
            connection.commit()
        return row

    def get_worker_session(self, worker_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.worker_sessions WHERE worker_id = %s",
                    (worker_id,),
                )
                return cursor.fetchone()

    def request_worker_shutdown(
        self,
        worker_id: str,
        reason: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any] | None:
        metadata: dict[str, Any] = {}
        if reason:
            metadata["shutdown_reason"] = reason
        if actor_id:
            metadata["shutdown_actor_id"] = actor_id
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {self.schema}.worker_sessions WHERE worker_id = %s FOR UPDATE",
                    (worker_id,),
                )
                current = cursor.fetchone()
                if current is None:
                    connection.commit()
                    return None
                if current.get("shutdown_requested"):
                    # Preserve the actor and reason of the first durable stop
                    # request. Replays are idempotent and must not rewrite the
                    # audit attribution without emitting a corresponding event.
                    connection.commit()
                    return current
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.worker_sessions
                    SET shutdown_requested = true,
                        status = CASE WHEN status = 'stopped' THEN status ELSE 'draining' END,
                        metadata = metadata || %s::jsonb,
                        updated_at = NOW()
                    WHERE worker_id = %s
                    RETURNING *;
                    """,
                    (json.dumps(json_ready(metadata)), worker_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_worker_event(
                        cursor,
                        "worker.shutdown_requested",
                        worker_id,
                        {
                            "reason": reason,
                            "actor_id": actor_id,
                            "pid": row.get("pid"),
                            "status": row.get("status"),
                        },
                    )
            connection.commit()
        return row

    def heartbeat(self, worker_id: str, job_id: str, *, lease_token: str | None = None) -> dict[str, Any] | None:
        """Extend a lease only when this worker still owns its claim.

        ``lease_token`` is optional only for compatibility with pre-fencing
        callers. Worker runtimes should always pass the token returned by
        :meth:`claim_jobs`.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET lease_expires_at = NOW() + (%s * INTERVAL '1 second'),
                        updated_at = NOW()
                    WHERE id = %s AND worker_id = %s AND status = 'leased'
                      AND (%s::uuid IS NULL OR lease_token = %s::uuid)
                    RETURNING *;
                    """,
                    (self.config.queue.lease_seconds, job_id, worker_id, lease_token, lease_token),
                )
                job_row = cursor.fetchone()
                if job_row is not None:
                    cursor.execute(
                        f"""
                        UPDATE {self.schema}.worker_sessions
                        SET status = 'working',
                            leased_job_id = %s,
                            last_heartbeat = NOW()
                        WHERE worker_id = %s
                        RETURNING *;
                        """,
                        (job_id, worker_id),
                    )
            connection.commit()
        return job_row

    def get_job_control(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_token: str,
    ) -> dict[str, Any] | None:
        """Return an in-flight job's controls only to the current lease owner.

        ``None`` means the lease was lost. Handlers must then abandon any output
        publication. A ``pause_requested:`` reason may be acknowledged at a
        safe checkpoint with :meth:`finalize_paused_job`.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id, status, control_reason, lease_expires_at
                    FROM {self.schema}.processing_jobs
                    WHERE id = %s AND worker_id = %s AND lease_token = %s::uuid
                      AND status IN ('leased', 'working')""",
                    (job_id, worker_id, lease_token),
                )
                return cursor.fetchone()

    def requeue_expired_jobs(self) -> dict[str, int]:
        queue = self.config.queue
        base_delay = max(0, int(queue.retry_backoff_base_seconds))
        max_delay = max(0, int(queue.retry_backoff_max_seconds))
        jitter = max(0, int(queue.retry_backoff_jitter_seconds))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH expired AS (
                        SELECT id, attempt_count, max_attempts
                        FROM {self.schema}.processing_jobs
                        WHERE status = 'leased' AND lease_expires_at < NOW()
                    )
                    UPDATE {self.schema}.processing_jobs jobs
                    SET
                        status = CASE WHEN expired.attempt_count >= expired.max_attempts THEN 'dead_lettered'::{self.schema}.job_status
                                      ELSE 'queued'::{self.schema}.job_status END,
                        worker_id = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        control_reason = NULL,
                        available_at = CASE WHEN expired.attempt_count >= expired.max_attempts THEN jobs.available_at
                            ELSE NOW() + ((LEAST({max_delay}, {base_delay} * POWER(2, GREATEST(expired.attempt_count - 1, 0)))
                                + LEAST({jitter}, {base_delay} / 4)) * INTERVAL '1 second') END,
                        failure_category = 'lease_expired',
                        error_message = CASE WHEN expired.attempt_count >= expired.max_attempts
                                             THEN COALESCE(jobs.error_message, 'Lease expired and job reached max attempts')
                                             ELSE jobs.error_message END,
                        finished_at = CASE WHEN expired.attempt_count >= expired.max_attempts THEN NOW() ELSE NULL END,
                        updated_at = NOW()
                    FROM expired
                    WHERE jobs.id = expired.id
                    RETURNING jobs.id, jobs.status, jobs.attempt_count, jobs.max_attempts;
                    """
                )
                rows = cursor.fetchall()
                for row in rows:
                    event_type = (
                        "job.dead_lettered"
                        if row["status"] == JobStatus.DEAD_LETTERED.value
                        else "job.requeued"
                    )
                    self._append_job_event(
                        cursor,
                        row["id"],
                        event_type,
                        {
                            "reason": "lease_expired",
                            "attempt_count": row.get("attempt_count"),
                            "max_attempts": row.get("max_attempts"),
                        },
                    )
            connection.commit()
        queued = sum(1 for row in rows if row["status"] == "queued")
        dead_lettered = sum(1 for row in rows if row["status"] == "dead_lettered")
        return {"queued": queued, "dead_lettered": dead_lettered}

    def claim_jobs(
        self,
        worker_id: str,
        stages: Sequence[PipelineStage] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Lease eligible jobs in priority order, rotating projects and their submitters."""
        limit = limit or self.config.queue.max_claim_count
        round_robin = self.config.queue.scheduling_policy == "round_robin"
        params: list[Any] = [json.dumps({project: store.endpoint for project, store in self._configured_project_stores.items()})]
        stage_clause = ""
        high_watermark = max(0, int(self.config.oracle.max_pending_observations))
        low_watermark = (high_watermark * 80 + 99) // 100
        capacity_clause = ""
        if high_watermark:
            capacity_clause = f"""AND (
                jobs.control_reason IS DISTINCT FROM 'capacity_wait:preset_ml'
                OR (SELECT COALESCE(SUM(GREATEST(
                    backlog.observation_count - backlog.completed_observation_count, 0)), 0)
                    FROM {self.schema}.preset_ml_handoffs backlog
                    WHERE backlog.project_id=jobs.project_id
                      AND backlog.status IN ('open','closed')) < %s)"""
            params.append(low_watermark)

        if stages:
            placeholders = ", ".join(["%s"] * len(stages))
            stage_clause = f"AND jobs.stage IN ({placeholders})"
            params.extend(stage.value for stage in stages)

        turns_join = ""
        turn_order = ""
        record_turn = ""
        if round_robin:
            # Dedicated classification claims have independent rotation state.
            # Mixed-stage and unfiltered workers retain their existing rotation.
            ml_only = stages is not None and set(stages) == {PipelineStage.CLASSIFY}
            rotation = "job_claim_ml" if ml_only else "job_claim"
            # UUIDs survive username changes. Older username-only jobs get
            # their own lanes, and unattributed work shares one lane per project.
            submitter = """COALESCE('user:' || NULLIF(jobs.submitted_by_user_id, ''),
                                      'name:' || NULLIF(jobs.submitted_by_username, ''), 'system')"""
            turns_join = f"""
                LEFT JOIN {self.schema}.{rotation}_project_turns project_turn
                  ON project_turn.project_id = jobs.project_id AND project_turn.priority = jobs.priority
                LEFT JOIN {self.schema}.{rotation}_user_turns user_turn
                  ON user_turn.project_id = jobs.project_id AND user_turn.priority = jobs.priority
                 AND user_turn.submitter_key = {submitter}
            """
            turn_order = "COALESCE(project_turn.last_turn, 0), COALESCE(user_turn.last_turn, 0),"
            record_turn = f""",
            turn AS MATERIALIZED (
                SELECT jobs.project_id, jobs.priority, {submitter} AS submitter_key,
                       nextval('{self.schema}.job_claim_turn_seq') AS last_turn
                FROM claimed jobs
            ), recorded_project AS (
                INSERT INTO {self.schema}.{rotation}_project_turns (project_id, priority, last_turn)
                SELECT project_id, priority, last_turn FROM turn
                ON CONFLICT (project_id, priority) DO UPDATE SET last_turn = EXCLUDED.last_turn
                RETURNING project_id, priority
            ), recorded_user AS (
                INSERT INTO {self.schema}.{rotation}_user_turns
                    (project_id, priority, submitter_key, last_turn)
                SELECT turn.project_id, turn.priority, turn.submitter_key, turn.last_turn
                FROM turn JOIN recorded_project USING (project_id, priority)
                ON CONFLICT (project_id, priority, submitter_key)
                DO UPDATE SET last_turn = EXCLUDED.last_turn
            )"""

        params.extend([1 if round_robin else limit, worker_id, self.config.queue.lease_seconds])

        # Share-lock the project until the lease commits so an is_active update
        # and a new claim cannot pass one another.
        query = f"""
            WITH candidate AS (
                SELECT jobs.id
                FROM {self.schema}.processing_jobs jobs
                JOIN {self.schema}.projects project ON project.id = jobs.project_id
                LEFT JOIN {self.schema}.project_payload_stores payload_store ON payload_store.project_id = project.id
                LEFT JOIN {self.schema}.project_payload_migration payload_migration ON payload_migration.singleton
                {turns_join}
                WHERE jobs.status = 'queued'
                  AND project.is_active
                  AND (
                      (payload_store.ready AND payload_store.endpoint = (%s::jsonb ->> jobs.project_id::text))
                      OR (payload_store.project_id IS NULL AND payload_migration.singleton IS NULL)
                  )
                  AND jobs.available_at <= statement_timestamp()
                  AND jobs.control_reason IS DISTINCT FROM 'dependency_wait:oracle_builder'
                  {capacity_clause}
                  AND (jobs.payload->>'kind' IS DISTINCT FROM 'preset_ml_evidence' OR EXISTS (
                      SELECT 1 FROM {self.schema}.preset_ml_handoffs handoff
                      WHERE handoff.project_id=jobs.project_id AND handoff.consumer_job_id=jobs.id
                        AND (EXISTS (
                            SELECT 1 FROM {self.schema}.preset_ml_handoff_units unit
                            WHERE unit.project_id=handoff.project_id AND unit.handoff_id=handoff.id
                              AND (unit.status='working' OR (
                                  unit.status='pending'
                                  AND unit.error_detail IS DISTINCT FROM
                                      'awaiting_nonempty_or_closed_producer'
                              )))
                          OR (handoff.producer_closed_at IS NOT NULL
                              AND handoff.status IN ('closed','complete')))
                  ))
                  {stage_clause}
                  AND NOT EXISTS (
                      SELECT 1
                      FROM {self.schema}.processing_job_dependencies deps
                      JOIN {self.schema}.processing_jobs upstream ON upstream.id = deps.depends_on_job_id
                      WHERE deps.job_id = jobs.id
                        AND upstream.status <> 'succeeded'
                  )
                ORDER BY jobs.priority, {turn_order} jobs.created_at, jobs.id
                LIMIT %s
                FOR UPDATE OF jobs SKIP LOCKED
                FOR SHARE OF project SKIP LOCKED
            ), claimed AS (
                UPDATE {self.schema}.processing_jobs AS jobs
                SET
                    status = 'leased',
                    worker_id = %s,
                    lease_token = gen_random_uuid(),
                    lease_expires_at = statement_timestamp() + (%s * INTERVAL '1 second'),
                    control_reason = NULL,
                    attempt_count = attempt_count + 1,
                    started_at = COALESCE(started_at, statement_timestamp()),
                    updated_at = statement_timestamp()
                FROM candidate
                WHERE jobs.id = candidate.id
                RETURNING jobs.*
            ){record_turn}
            SELECT * FROM claimed ORDER BY priority, created_at, id
        """

        with self.connect() as connection:
            with connection.cursor() as cursor:
                if round_robin:
                    # Advance both turns in the same short transaction as the
                    # lease. Concurrent workers must see the previous committed
                    # turn before selecting another job from the same queue.
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    cursor.execute("SET LOCAL jit = off")
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"{self.schema}:{rotation}_rotation",),
                    )
                rows = []
                for _ in range(limit if round_robin else 1):
                    cursor.execute(query, params)
                    claimed = cursor.fetchall()
                    if not claimed:
                        break
                    rows.extend(claimed)
                for row in rows:
                    self._append_job_event(
                        cursor,
                        row["id"],
                        "job.leased",
                        {
                            "worker_id": worker_id,
                            "lease_token": row.get("lease_token"),
                            "stage": row.get("stage"),
                            "attempt_count": row.get("attempt_count"),
                            "lease_expires_at": row.get("lease_expires_at"),
                        },
                    )
            connection.commit()

        return rows

    def defer_unstarted_job(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_token: str,
        reason: str = "memory_pressure",
    ) -> dict[str, Any] | None:
        """Return a claim to the queue when local resources block handler entry.

        The claim is fenced, and no handler has run, so this is not a failed
        attempt. A short delay avoids immediate reclaims during rapid swings.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET status = 'queued',
                        worker_id = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        available_at = NOW() + INTERVAL '5 seconds',
                        attempt_count = GREATEST(0, attempt_count - 1),
                        started_at = CASE WHEN attempt_count <= 1 THEN NULL ELSE started_at END,
                        updated_at = NOW()
                    WHERE id = %s AND worker_id = %s AND lease_token = %s::uuid
                      AND status = 'leased' AND control_reason IS NULL
                    RETURNING *;
                    """,
                    (job_id, worker_id, lease_token),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(
                        cursor, job_id, "job.deferred",
                        {"reason": reason, "worker_id": worker_id},
                    )
            connection.commit()
        return row

    def has_oracle_dependency_waits(self) -> bool:
        from .oracle_job_recovery import OracleJobRecoveryRepository

        return OracleJobRecoveryRepository(self).has_waiting_jobs()

    def hold_job_for_oracle_dependency(
        self, job_id: str, *, worker_id: str, lease_token: str, error_message: str,
    ) -> dict[str, Any] | None:
        from .oracle_job_recovery import OracleJobRecoveryRepository

        return OracleJobRecoveryRepository(self).hold_claim(
            job_id, worker_id=worker_id, lease_token=lease_token,
            error_message=error_message,
        )

    def complete_job(
        self,
        job_id: str,
        result: dict[str, Any] | None = None,
        *,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET
                        status = 'succeeded',
                        result = %s::jsonb,
                        error_message = NULL,
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        lease_token = NULL,
                        control_reason = NULL,
                        finished_at = NOW(),
                        updated_at = NOW()
                    WHERE id = %s
                      AND (
                          (%s::text IS NULL AND status IN ('queued', 'leased', 'working'))
                          OR (worker_id = %s AND lease_token = %s::uuid AND status IN ('leased', 'working'))
                      )
                    RETURNING *;
                    """,
                    (json.dumps(json_ready(result or {})), job_id, worker_id, worker_id, lease_token),
                )
                row = cursor.fetchone()
                if row is not None:
                    if (row.get("payload") or {}).get("registered_preset_recipe"):
                        cursor.execute(
                            "SELECT to_regclass(%s) IS NOT NULL AS ready",
                            (f"{self.schema}.recipe_observation_projection_checkpoints",),
                        )
                        if cursor.fetchone()["ready"]:
                            from .recipe_observation_projection import RecipeObservationProjectionRepository

                            RecipeObservationProjectionRepository(self).finalize_in_transaction(cursor, row)
                    self._append_job_event(
                        cursor,
                        job_id,
                        "job.completed",
                        {"result": result or {}, "worker_id": worker_id, "lease_token": lease_token},
                    )
            connection.commit()
        return row

    def record_failure(
        self,
        job_id: str,
        error_message: str,
        result: dict[str, Any] | None = None,
        retryable: bool = True,
        failure_category: str | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        current = self.get_job(job_id)
        if current is None:
            return None

        if retryable and current["attempt_count"] < current["max_attempts"]:
            next_status = JobStatus.QUEUED.value
            finished_at_sql = "NULL"
            retry_delay_seconds = self._retry_delay_seconds(int(current["attempt_count"] or 0))
            available_at_sql = "NOW() + (%s * INTERVAL '1 second')"
        else:
            next_status = JobStatus.DEAD_LETTERED.value if retryable else JobStatus.FAILED.value
            finished_at_sql = "NOW()"
            retry_delay_seconds = None
            available_at_sql = "NOW()"

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET
                        status = %s::{self.schema}.job_status,
                        result = %s::jsonb,
                        error_message = %s,
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        lease_token = NULL,
                        control_reason = NULL,
                        available_at = {available_at_sql},
                        failure_category = %s,
                        finished_at = {finished_at_sql},
                        updated_at = NOW()
                    WHERE id = %s
                      AND (
                          (%s::text IS NULL AND status IN ('queued', 'leased', 'working'))
                          OR (worker_id = %s AND lease_token = %s::uuid AND status IN ('leased', 'working'))
                      )
                    RETURNING *;
                    """,
                    (
                        next_status,
                        json.dumps(json_ready(result or {})),
                        error_message,
                        *(([retry_delay_seconds] if retry_delay_seconds is not None else [])),
                        failure_category or ("retryable_error" if retryable else "permanent_error"),
                        job_id,
                        worker_id,
                        worker_id,
                        lease_token,
                    ),
                )
                row = cursor.fetchone()
                if row is not None:
                    if next_status == JobStatus.QUEUED.value:
                        event_type = "job.failed_retryable"
                    elif next_status == JobStatus.DEAD_LETTERED.value:
                        event_type = "job.dead_lettered"
                    else:
                        event_type = "job.failed"
                    self._append_job_event(
                        cursor,
                        job_id,
                        event_type,
                        {
                            "error_message": error_message,
                            "retryable": retryable,
                            "failure_category": failure_category or ("retryable_error" if retryable else "permanent_error"),
                            "retry_delay_seconds": retry_delay_seconds,
                            "next_status": next_status,
                            "result": result or {},
                            "worker_id": worker_id,
                            "lease_token": lease_token,
                        },
                    )
            connection.commit()
        return row

    def fail_job(
        self,
        job_id: str,
        error_message: str,
        result: dict[str, Any] | None = None,
        *,
        failure_category: str | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        return self.record_failure(
            job_id=job_id,
            error_message=error_message,
            result=result,
            retryable=False,
            failure_category=failure_category,
            worker_id=worker_id,
            lease_token=lease_token,
        )

    def retry_job(
        self,
        job_id: str,
        *,
        project_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET
                        status = 'queued',
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        lease_token = NULL,
                        control_reason = %s,
                        available_at = NOW(),
                        failure_category = NULL,
                        error_message = NULL,
                        finished_at = NULL,
                        updated_at = NOW()
                    WHERE id = %s AND status IN ('failed', 'dead_lettered', 'cancelled')
                      AND archived_at IS NULL
                      AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    RETURNING *;
                    """,
                    (reason, job_id, project_id, project_id),
                )
                row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(cursor, job_id, "job.retried", {"reason": reason})
            connection.commit()
        return row

    def enqueue_successor_dispatch(
        self,
        *,
        parent_job_id: str,
        worker_id: str,
        lease_token: str,
        stage: PipelineStage | str,
        idempotency_key: str,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        priority: int | None = None,
        max_attempts: int | None = None,
        payload: dict[str, Any] | None = None,
        depends_on: Sequence[str] | None = None,
        summary: str | None = None,
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> dict[str, Any] | None:
        """Durably record a successor before completing the fenced parent.

        The record is materialized only after ``parent_job_id`` succeeds.  Its
        project/idempotency key is unique, so worker retries cannot make two
        child jobs even if dispatch materialization is repeated.
        """
        if not idempotency_key:
            raise ValueError("idempotency_key is required for successor dispatch")
        stage_value = stage.value if isinstance(stage, PipelineStage) else str(stage)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT project_id FROM {self.schema}.processing_jobs
                    WHERE id = %s AND worker_id = %s AND lease_token = %s::uuid
                      AND status IN ('leased', 'working')""",
                    (parent_job_id, worker_id, lease_token),
                )
                parent = cursor.fetchone()
                if parent is None:
                    return None
                resolved_project_id = self._required_project_id(project_id or str(parent["project_id"]), "enqueue_successor_dispatch")
                if str(parent["project_id"]) != str(resolved_project_id):
                    raise ValueError("Successor dispatch project must match its parent job")
                spec = {
                    "stage": stage_value, "project_id": resolved_project_id,
                    "run_id": run_id, "asset_id": asset_id, "priority": priority,
                    "max_attempts": max_attempts, "payload": payload or {},
                    "depends_on": [str(value) for value in depends_on or []],
                    "summary": summary, "submitted_by_user_id": submitted_by_user_id,
                    "submitted_by_username": submitted_by_username,
                }
                cursor.execute(
                    f"""INSERT INTO {self.schema}.processing_job_dispatches
                    (project_id, parent_job_id, idempotency_key, job_spec)
                    VALUES (%s, %s, %s, %s::jsonb)
                    ON CONFLICT (project_id, idempotency_key) DO NOTHING
                    RETURNING *""",
                    (resolved_project_id, parent_job_id, idempotency_key, json.dumps(json_ready(spec))),
                )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.processing_job_dispatches WHERE project_id = %s AND idempotency_key = %s",
                        (resolved_project_id, idempotency_key),
                    )
                    row = cursor.fetchone()
                if row is not None:
                    self._append_job_event(cursor, parent_job_id, "job.successor_dispatch_enqueued", {
                        "dispatch_id": str(row["id"]), "idempotency_key": idempotency_key, "stage": stage_value,
                    })
            connection.commit()
        return row

    def materialize_pending_dispatches(
        self,
        *,
        parent_job_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, int]:
        """Materialize ready durable dispatch records; safe to call repeatedly."""
        clauses = ["dispatches.status = 'pending'", "dispatches.available_at <= NOW()", "parents.status = 'succeeded'"]
        params: list[Any] = []
        if parent_job_id is not None:
            clauses.append("dispatches.parent_job_id = %s::uuid")
            params.append(parent_job_id)
        params.append(max(1, limit))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT dispatches.* FROM {self.schema}.processing_job_dispatches dispatches
                    JOIN {self.schema}.processing_jobs parents ON parents.id = dispatches.parent_job_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY dispatches.created_at ASC LIMIT %s FOR UPDATE OF dispatches SKIP LOCKED""",
                    tuple(params),
                )
                dispatches = cursor.fetchall()
            connection.commit()
        materialized = failed = 0
        for dispatch in dispatches:
            spec = dispatch["job_spec"] or {}
            try:
                job = self.create_job(
                    spec["stage"], project_id=str(dispatch["project_id"]), run_id=spec.get("run_id"),
                    asset_id=spec.get("asset_id"), priority=spec.get("priority"),
                    max_attempts=spec.get("max_attempts"), payload=spec.get("payload") or {},
                    depends_on=spec.get("depends_on") or [], summary=spec.get("summary"),
                    submitted_by_user_id=spec.get("submitted_by_user_id"),
                    submitted_by_username=spec.get("submitted_by_username"),
                    idempotency_key=str(dispatch["idempotency_key"]),
                )
                with self.connect() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"""UPDATE {self.schema}.processing_job_dispatches
                            SET status = 'materialized', child_job_id = %s, materialized_at = NOW(),
                                error_message = NULL, updated_at = NOW()
                            WHERE id = %s AND status = 'pending'""",
                            (job["id"], dispatch["id"]),
                        )
                        self._append_job_event(cursor, dispatch["parent_job_id"], "job.successor_dispatch_materialized", {
                            "dispatch_id": str(dispatch["id"]), "child_job_id": str(job["id"]),
                        })
                    connection.commit()
                materialized += 1
            except Exception as exc:
                with self.connect() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE {self.schema}.processing_job_dispatches SET error_message = %s, updated_at = NOW() WHERE id = %s",
                            (str(exc)[:2000], dispatch["id"]),
                        )
                    connection.commit()
                failed += 1
        return {"materialized": materialized, "failed": failed, "pending": len(dispatches) - materialized - failed}

    @contextmanager
    def import_io_slot(self, *, wait_seconds: float | None = None):
        """Share import I/O permits across API and worker processes.

        The permit intentionally spans all configured roots: different hosts
        or paths can refer to the same network volume. A dedicated connection
        avoids holding a repository pool connection during media inspection.
        """
        deadline = None if wait_seconds is None else monotonic() + wait_seconds
        workers = self.config.file_browser.import_io_workers
        with psycopg.connect(
            self.config.database.dsn,
            connect_timeout=self.config.database.connect_timeout_s,
            autocommit=True,
        ) as connection:
            while True:
                for index in range(workers):
                    key = f"{self.schema}:raw-import-io:{index}"
                    acquired, = connection.execute(
                        "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (key,),
                    ).fetchone()
                    if acquired:
                        # Closing the dedicated session releases the permit even
                        # when an import throws or a worker process terminates.
                        yield True
                        return
                if deadline is not None and monotonic() >= deadline:
                    yield False
                    return
                sleep(0.1)

    @contextmanager
    def job_supervisor_lock(self, name: str = "job-supervisor"):
        """Yield whether this process owns the singleton supervisor lock."""
        lock_key = f"{self.schema}:{name}"
        # Use a dedicated connection: holding a session-level advisory lock on
        # the normal repository pool would deadlock a deployment configured
        # with a one-connection pool while the supervisor does its work.
        with psycopg.connect(
            self.config.database.dsn,
            connect_timeout=self.config.database.connect_timeout_s,
            row_factory=dict_row,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired", (lock_key,))
                row = cursor.fetchone() or {}
                acquired = bool(row.get("acquired"))
            try:
                yield acquired
            finally:
                if acquired:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (lock_key,))
                    connection.commit()

    def get_job_supervisor_signals(self) -> dict[str, int]:
        """Return low-cost counters appropriate for supervisor health alerts."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT
                        COUNT(*) FILTER (WHERE status = 'queued' AND available_at > NOW())::bigint AS retry_scheduled,
                        COUNT(*) FILTER (WHERE status = 'dead_lettered')::bigint AS dead_lettered,
                        COUNT(*) FILTER (WHERE status = 'leased' AND lease_expires_at < NOW())::bigint AS expired_leases
                    FROM {self.schema}.processing_jobs"""
                )
                signals = cursor.fetchone() or {}
                cursor.execute(
                    f"""SELECT COUNT(*)::bigint AS pending_dispatches,
                        COUNT(*) FILTER (WHERE error_message IS NOT NULL)::bigint AS failed_dispatches
                    FROM {self.schema}.processing_job_dispatches WHERE status = 'pending'"""
                )
                signals.update(cursor.fetchone() or {})
        return {key: int(value or 0) for key, value in signals.items()}

    def cancel_jobs(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        reason: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            statuses=statuses,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        active_status_sql = "status IN ('queued', 'leased', 'working', 'paused')"
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        COUNT(*)::bigint AS matched_count,
                        COUNT(*) FILTER (WHERE {active_status_sql})::bigint AS cancellable_count
                    FROM {self.schema}.processing_jobs
                    {where};
                    """,
                    tuple(params),
                )
                counts = cursor.fetchone() or {"matched_count": 0, "cancellable_count": 0}
                matched_count = int(counts["matched_count"] or 0)
                cancellable_count = int(counts["cancellable_count"] or 0)
                if dry_run or cancellable_count == 0:
                    connection.commit()
                    return {
                        "matched_count": matched_count,
                        "cancellable_count": cancellable_count,
                        "cancelled_count": 0,
                        "jobs": [],
                        "dry_run": bool(dry_run),
                    }

                update_clauses = [*clauses, active_status_sql]
                update_where = f"WHERE {' AND '.join(update_clauses)}"
                cursor.execute(
                    f"""
                    WITH matched AS (
                        SELECT id, status AS previous_status
                        FROM {self.schema}.processing_jobs
                        {update_where}
                    )
                    UPDATE {self.schema}.processing_jobs jobs
                    SET status = 'cancelled',
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        control_reason = %s,
                        finished_at = NOW(),
                        updated_at = NOW()
                    FROM matched
                    WHERE jobs.id = matched.id
                    RETURNING jobs.*, matched.previous_status;
                    """,
                    tuple([*params, reason]),
                )
                rows = cursor.fetchall()
                from .preset_ml_handoffs import PresetMlHandoffRepository
                by_project: dict[str, list[str]] = {}
                for row in rows:
                    by_project.setdefault(str(row["project_id"]), []).append(str(row["id"]))
                for cancelled_project, identifiers in by_project.items():
                    PresetMlHandoffRepository(self).cancel_for_requests_in_transaction(
                        cursor, project_id=cancelled_project, request_job_ids=identifiers,
                        reason=reason or "parent recipe cancelled",
                    )
                filters = {
                    "project_id": project_id,
                    "run_id": run_id,
                    "asset_id": asset_id,
                    "statuses": list(statuses or []),
                    "stages": list(stages or []),
                    "job_ids": list(job_ids or []),
                    "worker_id": worker_id,
                }
                for row in rows:
                    self._append_job_event(
                        cursor,
                        row["id"],
                        "job.cancelled",
                        {
                            "reason": reason,
                            "bulk": True,
                            "previous_status": row.get("previous_status"),
                            "filters": json_ready(filters),
                        },
                    )
            connection.commit()
        return {
            "matched_count": matched_count,
            "cancellable_count": cancellable_count,
            "cancelled_count": len(rows),
            "jobs": rows,
            "dry_run": False,
        }

    def delete_jobs(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        asset_id: str | None = None,
        statuses: Sequence[str] | None = None,
        stages: Sequence[str] | None = None,
        job_ids: Sequence[str] | None = None,
        worker_id: str | None = None,
        reason: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        clauses, params = self._job_filter_clauses(
            project_id=project_id,
            run_id=run_id,
            asset_id=asset_id,
            statuses=statuses,
            stages=stages,
            job_ids=job_ids,
            worker_id=worker_id,
        )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT COUNT(*)::bigint AS matched_count
                    FROM {self.schema}.processing_jobs
                    {where};
                    """,
                    tuple(params),
                )
                counts = cursor.fetchone() or {"matched_count": 0}
                matched_count = int(counts["matched_count"] or 0)
                if dry_run or matched_count == 0:
                    connection.commit()
                    return {
                        "matched_count": matched_count,
                        "cancellable_count": 0,
                        "cancelled_count": 0,
                        "deleted_count": 0,
                        "jobs": [],
                        "dry_run": bool(dry_run),
                    }
                try:
                    cursor.execute(f"DELETE FROM {self.schema}.processing_jobs {where} RETURNING *", tuple(params))
                except psycopg.IntegrityError as exc:
                    if exc.diag.constraint_name == "processing_recipe_checkpoints_job_id_project_id_fkey":
                        raise ValueError("A selected job is part of retained processing recipe history.") from exc
                    if exc.diag.constraint_name != "refinement_generations_job_fkey":
                        raise
                    raise ValueError("A selected job is part of retained refinement history.") from exc
                rows = cursor.fetchall()
                self._append_log(
                    cursor,
                    event_type="jobs.deleted",
                    message=f"Deleted {len(rows)} job records.",
                    logger="pelagia.jobs",
                    project_id=project_id,
                    payload={
                        "reason": reason,
                        "bulk": True,
                        "deleted_count": len(rows),
                        "filters": {
                            "project_id": project_id,
                            "run_id": run_id,
                            "asset_id": asset_id,
                            "statuses": list(statuses or []),
                            "stages": list(stages or []),
                            "job_ids": list(job_ids or []),
                            "worker_id": worker_id,
                        },
                    },
                )
            connection.commit()
        return {
            "matched_count": matched_count,
            "cancellable_count": 0,
            "cancelled_count": 0,
            "deleted_count": len(rows),
            "jobs": rows,
            "dry_run": False,
        }

    def cancel_run(self, run_id: str, *, project_id: str | None = None) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.processing_jobs
                    SET status = 'cancelled',
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        control_reason = NULL,
                        finished_at = NOW(),
                        updated_at = NOW()
                    WHERE run_id = %s AND status IN ('queued', 'leased', 'working', 'paused')
                      AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    RETURNING id, status
                    """,
                    (run_id, project_id, project_id),
                )
                job_rows = cursor.fetchall()
                for job_row in job_rows:
                    self._append_job_event(
                        cursor,
                        job_row["id"],
                        "job.cancelled",
                        {"run_id": run_id},
                    )
                cursor.execute(
                    f"""
                    UPDATE {self.schema}.runs
                    SET status = 'cancelled', updated_at = NOW()
                    WHERE id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    RETURNING *;
                    """,
                    (run_id, project_id, project_id),
                )
                run_row = cursor.fetchone()
            connection.commit()
        return run_row

    def reconcile_run(self, run_id: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT status, COUNT(*) AS count
                    FROM {self.schema}.processing_jobs
                    WHERE run_id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    GROUP BY status
                    """,
                    (run_id, project_id, project_id),
                )
                counts = {row["status"]: row["count"] for row in cursor.fetchall()}

                if counts.get("dead_lettered") or counts.get("failed"):
                    run_status = "failed"
                elif counts.get("cancelled"):
                    run_status = "cancelled"
                elif counts.get("leased"):
                    run_status = "running"
                elif counts.get("paused"):
                    run_status = "paused"
                elif counts.get("queued"):
                    run_status = "queued"
                elif counts and all(status == "succeeded" for status in counts):
                    run_status = "completed"
                else:
                    run_status = "registered"

                cursor.execute(
                    f"""
                    UPDATE {self.schema}.runs
                    SET status = %s, updated_at = NOW()
                    WHERE id = %s AND (%s::uuid IS NULL OR project_id = %s::uuid)
                    RETURNING *;
                    """,
                    (run_status, run_id, project_id, project_id),
                )
                run_row = cursor.fetchone()
            connection.commit()
        return run_row

    def ingest_telemetry(
        self,
        *,
        project_id: str,
        run_id: str,
        asset: Mapping[str, Any],
        source: Mapping[str, Any],
        parameters: Sequence[Mapping[str, Any]],
        sensors: Sequence[Mapping[str, Any]],
        streams: Sequence[Mapping[str, Any]],
        observations: Iterable[tuple[str, datetime, float, int | None]] | None = None,
    ) -> dict[str, Any]:
        """Atomically publish one standardized telemetry source and its observations."""
        resolved_project_id = self._required_project_id(project_id, "ingest_telemetry")
        import_key = str(source.get("import_key") or "").strip()
        source_payload_key = str(source.get("source_payload_key") or "").strip()
        if not import_key:
            raise ValueError("Telemetry source import key must not be blank.")
        if not source_payload_key:
            raise ValueError("Telemetry source payload key must not be blank.")
        schema = self.schema
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT id FROM {schema}.runs WHERE id = %s AND project_id = %s",
                    (run_id, resolved_project_id),
                )
                if cursor.fetchone() is None:
                    raise ValueError(f"Run {run_id!r} was not found in the selected project.")

                # Serialize exact retries before creating any catalog rows. The
                # content-addressed source snapshot is safe to write before this
                # database transaction and is reused by every contender.
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"telemetry:{resolved_project_id}:{run_id}:{import_key}",),
                )
                cursor.execute(
                    f"""SELECT * FROM {schema}.telemetry_sources
                        WHERE project_id = %s AND run_id = %s AND import_key = %s""",
                    (resolved_project_id, run_id, import_key),
                )
                existing_source = cursor.fetchone()
                if existing_source is not None:
                    cursor.execute(
                        f"SELECT * FROM {schema}.raw_assets WHERE id = %s AND project_id = %s",
                        (existing_source["raw_asset_id"], resolved_project_id),
                    )
                    existing_asset = cursor.fetchone()
                    cursor.execute(
                        f"SELECT * FROM {schema}.telemetry_streams WHERE source_id = %s ORDER BY id",
                        (existing_source["id"],),
                    )
                    return {
                        "asset": existing_asset,
                        "source": existing_source,
                        "streams": cursor.fetchall(),
                    }

                cursor.execute(
                    f"""
                    INSERT INTO {schema}.raw_assets
                    (id, project_id, run_id, filename, path, kind, checksum, size_bytes,
                     collections, media_count, metadata)
                    VALUES (%s, %s, %s, %s, %s, 'telemetry'::{schema}.asset_kind, %s, %s,
                            %s, 1, %s::jsonb)
                    RETURNING *
                    """,
                    (
                        asset["id"], resolved_project_id, run_id, asset["filename"], asset["path"],
                        asset["checksum"], int(asset["size_bytes"]),
                        normalize_collections(asset.get("collections")),
                        json.dumps(json_ready(asset.get("metadata") or {})),
                    ),
                )
                asset_row = cursor.fetchone()

                parameter_ids: dict[str, str] = {}
                for item in sorted(parameters, key=lambda value: str(value["parameter_key"])):
                    key = str(item["parameter_key"])
                    cursor.execute(
                        f"""
                        INSERT INTO {schema}.telemetry_parameters
                        (project_id, parameter_key, display_name, definition, standard_name,
                         canonical_unit, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (project_id, parameter_key) DO NOTHING
                        RETURNING id, canonical_unit
                        """,
                        (
                            resolved_project_id, key, item.get("display_name"), item.get("definition"),
                            item.get("standard_name"), item["canonical_unit"],
                            json.dumps(json_ready(item.get("metadata") or {})),
                        ),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        cursor.execute(
                            f"""SELECT id, canonical_unit, definition, standard_name
                                FROM {schema}.telemetry_parameters
                                WHERE project_id = %s AND parameter_key = %s""",
                            (resolved_project_id, key),
                        )
                        row = cursor.fetchone()
                    if row["canonical_unit"] != item["canonical_unit"]:
                        raise ValueError(
                            f"Parameter {key!r} already uses canonical unit {row['canonical_unit']!r}."
                        )
                    for field in ("definition", "standard_name"):
                        if row.get(field) and item.get(field) and row[field] != item[field]:
                            raise ValueError(
                                f"Parameter {key!r} already has a different {field.replace('_', ' ')}."
                            )
                    parameter_ids[key] = str(row["id"])

                sensor_ids: dict[str, str] = {}
                for item in sorted(sensors, key=lambda value: str(value["sensor_key"])):
                    key = str(item["sensor_key"])
                    cursor.execute(
                        f"""
                        INSERT INTO {schema}.telemetry_sensors
                        (project_id, sensor_key, display_name, manufacturer, model, serial_number, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (project_id, sensor_key) DO NOTHING
                        RETURNING id
                        """,
                        (
                            resolved_project_id, key, item.get("display_name"), item.get("manufacturer"),
                            item.get("model"), item.get("serial_number"),
                            json.dumps(json_ready(item.get("metadata") or {})),
                        ),
                    )
                    sensor_row = cursor.fetchone()
                    if sensor_row is None:
                        cursor.execute(
                            f"""SELECT id, manufacturer, model, serial_number
                                FROM {schema}.telemetry_sensors
                                WHERE project_id = %s AND sensor_key = %s
                                FOR UPDATE""",
                            (resolved_project_id, key),
                        )
                        sensor_row = cursor.fetchone()
                    if sensor_row is None:
                        raise ValueError(f"Sensor {key!r} could not be created.")
                    for field in ("manufacturer", "model", "serial_number"):
                        if (
                            sensor_row.get(field) and item.get(field)
                            and sensor_row[field] != item[field]
                        ):
                            raise ValueError(
                                f"Sensor {key!r} already has a different {field.replace('_', ' ')}."
                            )
                    sensor_ids[key] = str(sensor_row["id"])

                default_streams: dict[str, list[str]] = {}
                for item in streams:
                    parameter_key = str(item["parameter_key"])
                    if parameter_key not in parameter_ids:
                        raise ValueError(
                            f"Telemetry stream {item['stream_key']!r} references unknown "
                            f"parameter {parameter_key!r}."
                        )
                    if bool(item.get("is_default", False)):
                        default_streams.setdefault(parameter_key, []).append(str(item["stream_key"]))

                for parameter_key in sorted(default_streams):
                    requested = default_streams[parameter_key]
                    if len(requested) > 1:
                        raise ValueError(
                            f"Parameter {parameter_key!r} cannot define more than one default "
                            "telemetry stream for this run."
                        )
                    # A partial unique index is the final integrity boundary, but
                    # serializing selection here turns a concurrent contender into
                    # a stable domain conflict instead of a driver-level unique
                    # violation. Lock keys are acquired in sorted order above.
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (
                            f"telemetry-default:{resolved_project_id}:{run_id}:"
                            f"{parameter_key}",
                        ),
                    )
                    cursor.execute(
                        f"""SELECT stream_key FROM {schema}.telemetry_streams
                            WHERE project_id = %s AND run_id = %s AND parameter_id = %s
                              AND is_default
                            LIMIT 1""",
                        (resolved_project_id, run_id, parameter_ids[parameter_key]),
                    )
                    existing_default = cursor.fetchone()
                    if existing_default is not None:
                        raise ValueError(
                            f"Parameter {parameter_key!r} already has default telemetry stream "
                            f"{existing_default['stream_key']!r} for this run."
                        )

                cursor.execute(
                    f"""
                    INSERT INTO {schema}.telemetry_sources
                    (project_id, run_id, raw_asset_id, format, parser_name, parser_version,
                     import_key, source_payload_key, import_status, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'importing', %s::jsonb)
                    RETURNING *
                    """,
                    (
                        resolved_project_id, run_id, asset["id"], source["format"],
                        source["parser_name"], source["parser_version"],
                        import_key, source_payload_key,
                        json.dumps(json_ready(source.get("metadata") or {})),
                    ),
                )
                source_row = cursor.fetchone()

                stream_rows = []
                stream_ids: dict[str, int] = {}
                for item in streams:
                    cursor.execute(
                        f"""
                        INSERT INTO {schema}.telemetry_streams
                        (project_id, run_id, source_id, sensor_id, parameter_id, stream_key,
                         native_unit, sampling_rate_hz, interpolation, max_gap, priority,
                         is_default, qc_scheme, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s * interval '1 second', %s, %s, %s, %s::jsonb)
                        RETURNING *
                        """,
                        (
                            resolved_project_id, run_id, source_row["id"],
                            sensor_ids[str(item["sensor_key"])],
                            parameter_ids[str(item["parameter_key"])], item["stream_key"],
                            item["native_unit"], item.get("sampling_rate_hz"),
                            item.get("interpolation", "none"), item.get("max_gap_seconds"),
                            int(item.get("priority", 100)), bool(item.get("is_default", False)),
                            item.get("qc_scheme"), json.dumps(json_ready(item.get("metadata") or {})),
                        ),
                    )
                    stream_row = cursor.fetchone()
                    stream_rows.append(stream_row)
                    stream_ids[str(item["stream_key"])] = int(stream_row["id"])

                source_observations = observations
                if source_observations is None:
                    source_observations = (
                        (str(item["stream_key"]), observed_at, float(value), qc_flag)
                        for item in streams
                        for observed_at, value, qc_flag in item.get("observations", ())
                    )
                observation_count = 0
                observed_start_at: datetime | None = None
                observed_end_at: datetime | None = None
                if streams:
                    copy_sql = f"COPY {schema}.telemetry_observations (stream_id, observed_at, value, qc_flag) FROM STDIN"
                    with cursor.copy(copy_sql) as copy:
                        for stream_key, observed_at, value, qc_flag in source_observations:
                            if stream_key not in stream_ids:
                                raise ValueError(f"Unknown stream key {stream_key!r} in observations.")
                            copy.write_row((stream_ids[stream_key], observed_at, float(value), qc_flag))
                            observation_count += 1
                            observed_start_at = (
                                observed_at if observed_start_at is None else min(observed_start_at, observed_at)
                            )
                            observed_end_at = (
                                observed_at if observed_end_at is None else max(observed_end_at, observed_at)
                            )

                cursor.execute(
                    f"""
                    UPDATE {schema}.telemetry_sources
                    SET import_status = 'ready', observed_start_at = %s, observed_end_at = %s,
                        observation_count = %s, imported_at = NOW()
                    WHERE id = %s
                    RETURNING *
                    """,
                    (observed_start_at, observed_end_at, observation_count, source_row["id"]),
                )
                source_row = cursor.fetchone()
            connection.commit()
        return {"asset": asset_row, "source": source_row, "streams": stream_rows}

    def get_telemetry_import(
        self, *, project_id: str, run_id: str, import_key: str,
    ) -> dict[str, Any] | None:
        """Return a ready import scoped to one project and run."""
        resolved_project_id = self._required_project_id(project_id, "get_telemetry_import")
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.telemetry_sources
                    WHERE project_id = %s AND run_id = %s AND import_key = %s
                      AND import_status = 'ready'""",
                (resolved_project_id, run_id, import_key),
            )
            source_row = cursor.fetchone()
            if source_row is None:
                return None
            cursor.execute(
                f"SELECT * FROM {self.schema}.raw_assets WHERE id = %s AND project_id = %s",
                (source_row["raw_asset_id"], resolved_project_id),
            )
            asset_row = cursor.fetchone()
            cursor.execute(
                f"SELECT * FROM {self.schema}.telemetry_streams WHERE source_id = %s ORDER BY id",
                (source_row["id"],),
            )
            return {"asset": asset_row, "source": source_row, "streams": cursor.fetchall()}

    def list_telemetry_sources(self, *, project_id: str, run_id: str | None = None) -> list[dict[str, Any]]:
        clauses = ["sources.project_id = %s"]
        params: list[Any] = [project_id]
        if run_id is not None:
            clauses.append("sources.run_id = %s")
            params.append(run_id)
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT sources.*, assets.filename, assets.path, assets.checksum, assets.size_bytes
                    FROM {self.schema}.telemetry_sources sources
                    JOIN {self.schema}.raw_assets assets ON assets.id = sources.raw_asset_id
                    WHERE {' AND '.join(clauses)} ORDER BY sources.created_at DESC""",
                tuple(params),
            )
            return cursor.fetchall()

    def list_telemetry_parameters(self, *, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.telemetry_parameters WHERE project_id = %s ORDER BY parameter_key",
                (project_id,),
            )
            return cursor.fetchall()

    def list_telemetry_sensors(self, *, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.telemetry_sensors WHERE project_id = %s ORDER BY sensor_key",
                (project_id,),
            )
            return cursor.fetchall()

    def list_telemetry_streams(
        self, *, project_id: str, run_id: str | None = None, parameter_keys: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["streams.project_id = %s"]
        params: list[Any] = [project_id]
        if run_id is not None:
            clauses.append("streams.run_id = %s")
            params.append(run_id)
        if parameter_keys:
            clauses.append("parameters.parameter_key = ANY(%s)")
            params.append(list(parameter_keys))
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT streams.*, parameters.parameter_key, parameters.canonical_unit,
                           sensors.sensor_key, sensors.display_name AS sensor_display_name
                    FROM {self.schema}.telemetry_streams streams
                    JOIN {self.schema}.telemetry_parameters parameters ON parameters.id = streams.parameter_id
                    JOIN {self.schema}.telemetry_sensors sensors ON sensors.id = streams.sensor_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY streams.priority, parameters.parameter_key, streams.stream_key""",
                tuple(params),
            )
            return cursor.fetchall()

    def get_telemetry_stream(
        self, stream_id: str | int, *, project_id: str, run_id: str | None = None,
    ) -> dict[str, Any] | None:
        identifier = str(stream_id)
        if identifier.isdecimal():
            identifier_clause = "streams.id = %s"
            identifier_value: Any = int(identifier)
        else:
            try:
                import uuid

                identifier_value = uuid.UUID(identifier)
            except ValueError:
                return None
            identifier_clause = "streams.public_id = %s"
        with self.connect() as connection, connection.cursor() as cursor:
            run_clause = " AND streams.run_id = %s" if run_id is not None else ""
            cursor.execute(
                f"""SELECT streams.*, parameters.parameter_key, parameters.canonical_unit,
                           sensors.sensor_key
                    FROM {self.schema}.telemetry_streams streams
                    JOIN {self.schema}.telemetry_parameters parameters ON parameters.id = streams.parameter_id
                    JOIN {self.schema}.telemetry_sensors sensors ON sensors.id = streams.sensor_id
                    WHERE streams.project_id = %s AND {identifier_clause}{run_clause}""",
                (project_id, identifier_value, run_id) if run_id is not None else (project_id, identifier_value),
            )
            return cursor.fetchone()

    def telemetry_observations_around(
        self, *, project_id: str, stream_id: int, observed_at: datetime,
        excluded_qc_flags: Sequence[int] | None = None,
    ) -> dict[str, dict[str, Any] | None]:
        stream = self.get_telemetry_stream(stream_id, project_id=project_id)
        if stream is None:
            return {"previous": None, "next": None}
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""(SELECT * FROM {self.schema}.telemetry_observations
                       WHERE stream_id = %s AND observed_at <= %s ORDER BY observed_at DESC LIMIT 1)
                    UNION ALL
                    (SELECT * FROM {self.schema}.telemetry_observations
                     WHERE stream_id = %s AND observed_at > %s ORDER BY observed_at ASC LIMIT 1)""",
                (stream["id"], observed_at, stream["id"], observed_at),
            )
            rows = cursor.fetchall()
        previous = next((row for row in rows if row["observed_at"] <= observed_at), None)
        following = next((row for row in rows if row["observed_at"] > observed_at), None)
        # Fetching the valid brackets separately keeps QC filtering out of the
        # raw bracket query: an exact excluded observation must remain visible
        # to callers, while previous/nearest interpolation can skip over it.
        excluded_qc_flags = tuple(excluded_qc_flags or ())
        valid = {"previous": previous, "next": following}
        if excluded_qc_flags:
            with self.connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    f"""(SELECT * FROM {self.schema}.telemetry_observations
                           WHERE stream_id = %s AND observed_at <= %s
                             AND (qc_flag IS NULL OR NOT (qc_flag = ANY(%s)))
                           ORDER BY observed_at DESC LIMIT 1)
                        UNION ALL
                        (SELECT * FROM {self.schema}.telemetry_observations
                         WHERE stream_id = %s AND observed_at > %s
                           AND (qc_flag IS NULL OR NOT (qc_flag = ANY(%s)))
                         ORDER BY observed_at ASC LIMIT 1)""",
                    (stream["id"], observed_at, list(excluded_qc_flags),
                     stream["id"], observed_at, list(excluded_qc_flags)),
                )
                valid_rows = cursor.fetchall()
            valid["previous_valid"] = next(
                (row for row in valid_rows if row["observed_at"] <= observed_at), None
            )
            valid["next_valid"] = next(
                (row for row in valid_rows if row["observed_at"] > observed_at), None
            )
        return {"previous": previous, "next": following, **valid}

    def list_telemetry_observations(
        self, *, project_id: str, stream_id: int, start_at: datetime | None = None,
        end_at: datetime | None = None, run_id: str | None = None,
        limit: int | None = None, offset: int = 0,
    ) -> list[dict[str, Any]]:
        if limit is not None and limit < 1:
            raise ValueError("Telemetry observation limit must be positive.")
        if offset < 0:
            raise ValueError("Telemetry observation offset must not be negative.")
        stream = self.get_telemetry_stream(stream_id, project_id=project_id, run_id=run_id)
        if stream is None:
            return []
        clauses = ["stream_id = %s"]
        params: list[Any] = [stream["id"]]
        if start_at is not None:
            clauses.append("observed_at >= %s")
            params.append(start_at)
        if end_at is not None:
            clauses.append("observed_at <= %s")
            params.append(end_at)
        with self.connect() as connection, connection.cursor() as cursor:
            pagination = ""
            if limit is not None:
                pagination = " LIMIT %s OFFSET %s"
                params.extend([limit, offset])
            cursor.execute(
                f"SELECT * FROM {self.schema}.telemetry_observations WHERE {' AND '.join(clauses)} ORDER BY observed_at{pagination}",
                tuple(params),
            )
            return cursor.fetchall()

    def create_timeline_event_type(
        self, *, project_id: str, event_type_key: str, display_name: str | None = None,
        description: str | None = None, metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""INSERT INTO {self.schema}.timeline_event_types
                    (project_id, event_type_key, display_name, description, metadata)
                    VALUES (%s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (project_id, event_type_key) DO NOTHING
                    RETURNING *""",
                (project_id, event_type_key, display_name, description, json.dumps(json_ready(metadata or {}))),
            )
            row = cursor.fetchone()
            if row is None:
                cursor.execute(
                    f"""SELECT * FROM {self.schema}.timeline_event_types
                        WHERE project_id = %s AND event_type_key = %s""",
                    (project_id, event_type_key),
                )
                row = cursor.fetchone()
                if row is None:
                    raise ValueError("Timeline event type could not be created.")
                for field_name in ("display_name", "description"):
                    supplied = locals()[field_name]
                    if supplied is not None and row.get(field_name) not in (None, supplied):
                        raise ValueError(
                            f"Timeline event type {event_type_key!r} already has a different {field_name}."
                        )
                if metadata and dict(row.get("metadata") or {}) != dict(metadata):
                    raise ValueError(
                        f"Timeline event type {event_type_key!r} already has different metadata."
                    )
            connection.commit()
            return row

    def list_timeline_event_types(self, *, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.timeline_event_types WHERE project_id = %s ORDER BY event_type_key",
                (project_id,),
            )
            return cursor.fetchall()

    def create_timeline_event(
        self, *, project_id: str, run_id: str, event_type_id: str, start_at: datetime,
        end_at: datetime | None = None, source_id: str | None = None,
        value: str | None = None, created_by: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if start_at.tzinfo is None or start_at.utcoffset() is None:
            raise ValueError("Timeline event start_at must include a timezone.")
        if end_at is not None and (end_at.tzinfo is None or end_at.utcoffset() is None):
            raise ValueError("Timeline event end_at must include a timezone.")
        start_at = start_at.astimezone(timezone.utc)
        end_at = None if end_at is None else end_at.astimezone(timezone.utc)
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""INSERT INTO {self.schema}.timeline_events
                    (project_id, run_id, event_type_id, start_at, end_at, source_id, value, created_by, metadata)
                    SELECT %s, runs.id, types.id, %s, %s, %s, %s, %s, %s::jsonb
                    FROM {self.schema}.runs runs
                    JOIN {self.schema}.timeline_event_types types ON types.id = %s AND types.project_id = runs.project_id
                    LEFT JOIN {self.schema}.telemetry_sources sources
                        ON sources.id = %s AND sources.project_id = runs.project_id AND sources.run_id = runs.id
                    WHERE runs.id = %s AND runs.project_id = %s
                      AND (%s::uuid IS NULL OR sources.id IS NOT NULL)
                    RETURNING *""",
                (
                    project_id, start_at, end_at, source_id, value, created_by,
                    json.dumps(json_ready(metadata or {})), event_type_id, source_id, run_id, project_id,
                    source_id,
                ),
            )
            row = cursor.fetchone()
            if row is None:
                raise ValueError("Run or event type was not found in the selected project.")
            connection.commit()
            return row

    def get_timeline_event(
        self, *, project_id: str, run_id: str, event_id: str,
    ) -> dict[str, Any] | None:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT events.*, types.event_type_key, types.display_name
                    FROM {self.schema}.timeline_events events
                    JOIN {self.schema}.timeline_event_types types ON types.id = events.event_type_id
                    WHERE events.id = %s AND events.project_id = %s AND events.run_id = %s""",
                (event_id, project_id, run_id),
            )
            return cursor.fetchone()

    def list_timeline_events(
        self, *, project_id: str, run_id: str, start_at: datetime | None = None,
        end_at: datetime | None = None, event_type_id: str | None = None,
        source_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["events.project_id = %s", "events.run_id = %s"]
        params: list[Any] = [project_id, run_id]
        if start_at is not None and end_at is not None:
            clauses.append(
                "tstzrange(events.start_at, COALESCE(events.end_at, events.start_at), '[]') "
                "&& tstzrange(%s::timestamptz, %s::timestamptz, '[]')"
            )
            params.extend((start_at, end_at))
        elif start_at is not None:
            clauses.append(
                "tstzrange(events.start_at, COALESCE(events.end_at, events.start_at), '[]') "
                "&& tstzrange(%s::timestamptz, NULL, '[)')"
            )
            params.append(start_at)
        elif end_at is not None:
            clauses.append(
                "tstzrange(events.start_at, COALESCE(events.end_at, events.start_at), '[]') "
                "&& tstzrange(NULL, %s::timestamptz, '(]')"
            )
            params.append(end_at)
        if event_type_id is not None:
            clauses.append("events.event_type_id = %s")
            params.append(event_type_id)
        if source_id is not None:
            clauses.append("events.source_id = %s")
            params.append(source_id)
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT events.*, types.event_type_key, types.display_name
                    FROM {self.schema}.timeline_events events
                    JOIN {self.schema}.timeline_event_types types ON types.id = events.event_type_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY events.start_at, types.event_type_key, events.id""",
                tuple(params),
            )
            return cursor.fetchall()

    def update_timeline_event(
        self, *, project_id: str, run_id: str, event_id: str,
        updates: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        allowed = {"event_type_id", "source_id", "start_at", "end_at", "value", "metadata"}
        unknown = set(updates) - allowed
        if unknown:
            raise ValueError(f"Unsupported timeline event fields: {', '.join(sorted(unknown))}.")
        if not updates:
            raise ValueError("Provide at least one timeline event field to update.")

        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.timeline_events
                    WHERE id = %s AND project_id = %s AND run_id = %s FOR UPDATE""",
                (event_id, project_id, run_id),
            )
            current = cursor.fetchone()
            if current is None:
                return None

            resolved = dict(updates)
            start_at = resolved.get("start_at", current["start_at"])
            end_at = resolved.get("end_at", current["end_at"])
            if start_at.tzinfo is None or start_at.utcoffset() is None:
                raise ValueError("Timeline event start_at must include a timezone.")
            if end_at is not None and (end_at.tzinfo is None or end_at.utcoffset() is None):
                raise ValueError("Timeline event end_at must include a timezone.")
            if end_at is not None and end_at < start_at:
                raise ValueError("Timeline event end_at must not precede start_at.")
            if "event_type_id" in resolved:
                cursor.execute(
                    f"""SELECT 1 FROM {self.schema}.timeline_event_types
                        WHERE id = %s AND project_id = %s""",
                    (resolved["event_type_id"], project_id),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Timeline event type was not found in the selected project.")
            if resolved.get("source_id") is not None:
                cursor.execute(
                    f"""SELECT 1 FROM {self.schema}.telemetry_sources
                        WHERE id = %s AND project_id = %s AND run_id = %s""",
                    (resolved["source_id"], project_id, run_id),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Telemetry source was not found for the selected run and project.")

            assignments: list[str] = []
            params: list[Any] = []
            for field_name in ("event_type_id", "source_id", "start_at", "end_at", "value", "metadata"):
                if field_name not in resolved:
                    continue
                if field_name == "metadata":
                    assignments.append("metadata = %s::jsonb")
                    params.append(json.dumps(json_ready(resolved[field_name] or {})))
                else:
                    assignments.append(f"{field_name} = %s")
                    params.append(resolved[field_name])
            assignments.append("updated_at = NOW()")
            params.extend([event_id, project_id, run_id])
            cursor.execute(
                f"""UPDATE {self.schema}.timeline_events
                    SET {', '.join(assignments)}
                    WHERE id = %s AND project_id = %s AND run_id = %s
                    RETURNING *""",
                tuple(params),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def delete_timeline_event(
        self, *, project_id: str, run_id: str, event_id: str,
    ) -> dict[str, Any] | None:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""DELETE FROM {self.schema}.timeline_events
                    WHERE id = %s AND project_id = %s AND run_id = %s
                    RETURNING *""",
                (event_id, project_id, run_id),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def list_timeline_events_at(
        self, *, project_id: str, run_id: str, observed_at: datetime,
    ) -> list[dict[str, Any]]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT events.*, types.event_type_key, types.display_name
                    FROM {self.schema}.timeline_events events
                    JOIN {self.schema}.timeline_event_types types ON types.id = events.event_type_id
                    WHERE events.project_id = %s AND events.run_id = %s
                      AND tstzrange(
                            events.start_at, COALESCE(events.end_at, events.start_at), '[]'
                          ) @> %s::timestamptz
                    ORDER BY events.start_at, types.event_type_key""",
                (project_id, run_id, observed_at),
            )
            return cursor.fetchall()

    # Export artifacts are intentionally separate from processing_jobs: a job is
    # transient execution state, while an artifact is a durable, downloadable
    # scientific release record.
    def create_export_artifact(
        self,
        *,
        project_id: str,
        request: dict[str, Any],
        requested_by_user_id: str | None = None,
        requested_by_username: str | None = None,
        expires_at: datetime | None = None,
        input_snapshot: dict[str, Any] | None = None,
        estimate: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_project_id = self._required_project_id(project_id, "create_export_artifact")
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT 1 FROM {self.schema}.projects WHERE id = %s", (resolved_project_id,)
            )
            if cursor.fetchone() is None:
                raise ValueError("Project was not found.")
            if requested_by_user_id is not None:
                cursor.execute(
                    f"SELECT 1 FROM {self.schema}.project_memberships WHERE project_id = %s AND user_id = %s",
                    (resolved_project_id, requested_by_user_id),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Export requester is not a member of the selected project.")
            cursor.execute(
                f"""INSERT INTO {self.schema}.export_artifacts
                    (project_id, requested_by_user_id, requested_by_username, request, expires_at, input_snapshot, estimate)
                    VALUES (%s, %s, %s, %s::jsonb, %s, %s::jsonb, %s::jsonb) RETURNING *""",
                (resolved_project_id, requested_by_user_id, requested_by_username,
                 json.dumps(json_ready(request)), expires_at,
                 json.dumps(json_ready(input_snapshot)) if input_snapshot is not None else None,
                 json.dumps(json_ready(estimate)) if estimate is not None else None),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def attach_export_artifact_job(
        self, export_id: str, job_id: str, *, project_id: str,
    ) -> dict[str, Any] | None:
        resolved_project_id = self._required_project_id(project_id, "attach_export_artifact_job")
        with self.connect() as connection, connection.cursor() as cursor:
            self._ensure_project_scope(cursor, resolved_project_id, job_ids=[job_id])
            cursor.execute(
                f"""UPDATE {self.schema}.export_artifacts SET job_id = %s
                    WHERE id = %s AND project_id = %s RETURNING *""",
                (job_id, export_id, resolved_project_id),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def get_export_artifact(
        self, export_id: str, *, project_id: str | None = None,
    ) -> dict[str, Any] | None:
        resolved_project_id = self._required_project_id(project_id, "get_export_artifact")
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.export_artifacts WHERE id = %s AND project_id = %s",
                (export_id, resolved_project_id),
            )
            return cursor.fetchone()

    def list_export_artifacts(
        self, *, project_id: str, limit: int = 100, offset: int = 0,
        sort: str = "created_at", direction: str = "desc",
    ) -> list[dict[str, Any]]:
        resolved_project_id = self._required_project_id(project_id, "list_export_artifacts")
        sort_columns = {"id": "id", "status": "status", "created_at": "created_at", "byte_size": "size_bytes"}
        if sort not in sort_columns or direction not in {"asc", "desc"}:
            raise ValueError("Unsupported export sort or direction")
        order_column = sort_columns[sort]
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                # Export manifests and frozen input snapshots can be very large.
                # History only needs enough metadata to render status and obtain
                # the associated job progress; the full immutable record remains
                # available from get_export_artifact().
                f"""SELECT id, project_id, job_id, requested_by_user_id,
                           requested_by_username, status, request, snapshot_at,
                           artifact_sha256, size_bytes, failure_message,
                           expires_at, created_at, started_at, completed_at, updated_at
                    FROM {self.schema}.export_artifacts
                    WHERE project_id = %s ORDER BY {order_column} {direction.upper()}, id {direction.upper()} LIMIT %s OFFSET %s""",
                (resolved_project_id, max(1, min(int(limit), 500)), max(0, int(offset))),
            )
            return cursor.fetchall()

    def update_export_artifact(
        self,
        export_id: str,
        *,
        project_id: str,
        status: str | None = None,
        manifest: dict[str, Any] | None = None,
        snapshot_at: datetime | None = None,
        artifact_path: str | None = None,
        artifact_sha256: str | None = None,
        size_bytes: int | None = None,
        failure_message: str | None = None,
        progress: dict[str, Any] | None = None,
        attempts: list[dict[str, Any]] | None = None,
        input_snapshot: dict[str, Any] | None = None,
        estimate: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        resolved_project_id = self._required_project_id(project_id, "update_export_artifact")
        allowed_statuses = {"queued", "working", "succeeded", "failed", "cancelled", "expired"}
        if status is not None and status not in allowed_statuses:
            raise ValueError(f"Unsupported export artifact status {status!r}.")
        if size_bytes is not None and size_bytes < 0:
            raise ValueError("Export artifact size_bytes must not be negative.")
        fields: list[str] = []
        params: list[Any] = []
        for column, value, is_json in (
            ("status", status, False), ("manifest", manifest, True), ("snapshot_at", snapshot_at, False),
            ("artifact_path", artifact_path, False), ("artifact_sha256", artifact_sha256, False),
            ("size_bytes", size_bytes, False), ("failure_message", failure_message, False),
            ("progress", progress, True), ("attempts", attempts, True),
            ("input_snapshot", input_snapshot, True), ("estimate", estimate, True),
        ):
            if value is None:
                continue
            fields.append(f"{column} = %s" + ("::jsonb" if is_json else ""))
            params.append(json.dumps(json_ready(value)) if is_json else value)
        if status == "working":
            fields.append("started_at = COALESCE(started_at, NOW())")
        elif status in {"succeeded", "failed", "cancelled", "expired"}:
            fields.append("completed_at = COALESCE(completed_at, NOW())")
        if not fields:
            return self.get_export_artifact(export_id, project_id=resolved_project_id)
        params.extend([export_id, resolved_project_id])
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {self.schema}.export_artifacts SET {', '.join(fields)} "
                "WHERE id = %s AND project_id = %s RETURNING *", tuple(params),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def begin_export_attempt(self, export_id: str, *, project_id: str, job_id: str, attempt_number: int) -> dict[str, Any] | None:
        artifact = self.get_export_artifact(export_id, project_id=project_id)
        if artifact is None:
            return None
        attempts = list(artifact.get("attempts") or ())
        attempts = [item for item in attempts if int(item.get("attempt_number", -1)) != int(attempt_number)]
        attempts.append({"attempt_number": int(attempt_number), "job_id": str(job_id), "status": "working",
                         "started_at": datetime.now(timezone.utc).isoformat(), "products": {}})
        return self.update_export_artifact(export_id, project_id=project_id, status="working", failure_message="", progress={}, attempts=attempts)

    def update_export_attempt_product(self, export_id: str, *, project_id: str, attempt_number: int, product: str, status: str, detail: dict[str, Any] | None = None) -> dict[str, Any] | None:
        artifact = self.get_export_artifact(export_id, project_id=project_id)
        if artifact is None:
            return None
        attempts = list(artifact.get("attempts") or ())
        now = datetime.now(timezone.utc).isoformat()
        for attempt in attempts:
            if int(attempt.get("attempt_number", -1)) == int(attempt_number):
                products = dict(attempt.get("products") or {})
                prior = dict(products.get(product) or {})
                products[product] = {**prior, "status": status, "updated_at": now, **(detail or {})}
                attempt["products"] = products
                break
        return self.update_export_artifact(export_id, project_id=project_id, progress={"attempt_number": attempt_number, "product": product, "status": status, **(detail or {})}, attempts=attempts)

    def finish_export_attempt(self, export_id: str, *, project_id: str, attempt_number: int, status: str, error: str | None = None, retry_pending: bool = False) -> dict[str, Any] | None:
        artifact = self.get_export_artifact(export_id, project_id=project_id)
        if artifact is None:
            return None
        attempts = list(artifact.get("attempts") or ())
        now = datetime.now(timezone.utc).isoformat()
        for attempt in attempts:
            if int(attempt.get("attempt_number", -1)) == int(attempt_number):
                attempt.update({"status": status, "completed_at": now, "retry_pending": retry_pending})
                if error:
                    attempt["error"] = error[:4000]
                break
        artifact_status = "queued" if retry_pending else ("succeeded" if status == "succeeded" else "failed")
        return self.update_export_artifact(export_id, project_id=project_id, status=artifact_status,
                                           failure_message="" if retry_pending else error,
                                           progress={"attempt_number": attempt_number, "status": status, "retry_pending": retry_pending}, attempts=attempts)
