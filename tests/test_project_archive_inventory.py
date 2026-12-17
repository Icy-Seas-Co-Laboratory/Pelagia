"""Project archive previews remain scoped, declarative, and fail visibly on gaps."""

from __future__ import annotations

import re
from contextlib import contextmanager
from uuid import uuid4

import pytest

from Pelagia.storage.project_archive_inventory import (
    INVENTORY_FORMAT,
    _EXCLUDED_TABLES,
    _TABLE_RULES,
    build_project_archive_inventory,
)
from test_postgres import postgres_repo  # noqa: F401


class _Cursor:
    def __init__(self, *, project: dict | None = None):
        self.project = project
        self.rows: list[dict] = []
        self.queries: list[tuple[str, tuple]] = []
        self.columns = {
            "projects": {"id", "project_key", "project_name", "is_active"},
            "raw_assets": {"id", "project_id", "path", "size_bytes", "checksum"},
            "frames": {
                "id", "asset_id", "payload_ref", "kvstore_hash",
                "preprocessed_payload_ref", "preprocessed_kvstore_hash",
                "background_payload_ref", "background_kvstore_hash",
                "preview_thumbhash", "preprocessed_preview_thumbhash",
            },
            "processing_jobs": {"id", "project_id"},
            "registry_workspaces": {
                "id", "project_id", "source_path", "source_size_bytes", "source_sha256",
                "last_export_path", "last_export_sha256",
            },
            "registry_assets": {
                "workspace_id", "asset_id", "payload_ref", "payload_bytes", "payload",
                "external_uri", "content_sha256",
            },
            "models": {"id", "project_id", "artifact_uri"},
            "export_artifacts": {
                "id", "project_id", "artifact_path", "size_bytes", "artifact_sha256",
            },
            "user_sessions": {"id", "token_hash"},
            "unmapped_scientific_rows": {"id", "project_id"},
        }

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query: str, params=()):
        params = tuple(params)
        self.queries.append((query, params))
        compact = " ".join(query.split())
        if compact.startswith("SET TRANSACTION"):
            self.rows = []
        elif "SELECT id, project_key, project_name, is_active" in compact:
            self.rows = [] if self.project is None else [self.project]
        elif "FROM information_schema.columns columns" in compact:
            self.rows = [
                {"table_name": table, "column_name": column}
                for table, columns in sorted(self.columns.items())
                for column in sorted(columns)
            ]
        elif "AS table_name, count(*)::bigint AS row_count" in compact:
            counts = {
                "projects": 1,
                "raw_assets": 2,
                "frames": 3,
                "processing_jobs": 4,
                "registry_workspaces": 1,
                "registry_assets": 5,
                "models": 1,
                "export_artifacts": 2,
            }
            names = re.findall(r"SELECT '([^']+)'::text AS table_name", query)
            self.rows = [
                {"table_name": name, "row_count": counts.get(name, 0)} for name in names
            ]
        elif compact.startswith("WITH refs AS"):
            self.rows = [
                {
                    "source": "__all__", "reference_count": 8,
                    "distinct_object_count": 6, "references_with_recorded_bytes": 2,
                    "recorded_reference_bytes": 48,
                },
                {
                    "source": "frames", "reference_count": 6,
                    "distinct_object_count": 5, "references_with_recorded_bytes": 0,
                    "recorded_reference_bytes": 0,
                },
                {
                    "source": "registry_assets", "reference_count": 2,
                    "distinct_object_count": 1, "references_with_recorded_bytes": 2,
                    "recorded_reference_bytes": 48,
                },
            ]
        elif compact.startswith("WITH inline_values AS"):
            self.rows = [
                {"source": "frames.preview_thumbhash", "value_count": 3, "logical_bytes": 30},
                {"source": "registry_assets.payload", "value_count": 1, "logical_bytes": 12},
            ]
        elif compact.startswith("WITH dependencies AS"):
            self.rows = [
                {
                    "kind": "raw_asset", "role": "source_input", "reference_count": 2,
                    "distinct_locator_count": 2, "declared_bytes": 200,
                    "samples": [{"record_id": "asset-1", "locator": "/data/source.avi"}],
                },
                {
                    "kind": "model_artifact", "role": "scientific_dependency",
                    "reference_count": 1, "distinct_locator_count": 1,
                    "declared_bytes": 0,
                    "samples": [{"record_id": "model-1", "locator": "oracle://model/1"}],
                },
            ]
        else:  # pragma: no cover - makes additions to the query contract fail loudly
            raise AssertionError(f"Unexpected inventory query: {compact}")
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class _Connection:
    def __init__(self, cursor: _Cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return self._cursor


class _Repository:
    schema = "pelagia_preview"

    def __init__(self, cursor: _Cursor):
        self.cursor = cursor

    @contextmanager
    def connect(self):
        yield _Connection(self.cursor)


def _project(project_id: str) -> dict:
    return {
        "id": project_id,
        "project_key": "preview",
        "project_name": "Preview",
        "is_active": False,
    }


def test_inventory_is_scoped_bounded_and_reports_unknown_ownership() -> None:
    project_id = str(uuid4())
    cursor = _Cursor(project=_project(project_id))
    result = build_project_archive_inventory(
        _Repository(cursor), project_id, dependency_sample_limit=2,
    )

    assert result["format"] == INVENTORY_FORMAT
    assert result["coverage"]["complete"] is False
    assert result["coverage"]["archive_ready"] is False
    assert result["coverage"]["known_ownership_complete"] is False
    assert result["project"] == _project(project_id)

    rows = {row["table"]: row for row in result["tables"]["known"]}
    assert rows["frames"] == {
        "table": "frames", "ownership": "via_raw_asset", "row_count": 3,
    }
    assert rows["registry_assets"]["row_count"] == 5
    assert result["tables"]["unknown_ownership"] == [{
        "table": "unmapped_scientific_rows",
        "reason": "no declared project ownership rule",
    }]
    assert {row["table"] for row in result["tables"]["excluded"]} == {"user_sessions"}

    assert result["payloads"]["reference_count"] == 8
    assert result["payloads"]["distinct_object_count"] == 6
    assert result["payloads"]["references_without_recorded_bytes"] == 6
    assert result["inline_binary"] == {
        "value_count": 4,
        "logical_bytes": 42,
        "sources": [
            {"source": "frames.preview_thumbhash", "value_count": 3, "logical_bytes": 30},
            {"source": "registry_assets.payload", "value_count": 1, "logical_bytes": 12},
        ],
    }
    assert result["external_dependencies"]["reference_count"] == 3
    dependency_query = next(
        params for query, params in cursor.queries if "WITH dependencies AS" in query
    )
    assert dependency_query[-1] == 2
    assert all(
        "FROM pelagia_preview.user_sessions item" not in query
        for query, _params in cursor.queries
    )


def test_inventory_rejects_bad_bounds_and_missing_projects() -> None:
    project_id = str(uuid4())
    repository = _Repository(_Cursor(project=_project(project_id)))
    with pytest.raises(ValueError, match="between 0 and 100"):
        build_project_archive_inventory(repository, project_id, dependency_sample_limit=101)

    with pytest.raises(KeyError, match="was not found"):
        build_project_archive_inventory(_Repository(_Cursor()), project_id)


def test_table_rules_are_unique_and_never_include_secret_or_ephemeral_tables() -> None:
    names = [rule.table for rule in _TABLE_RULES]
    assert len(names) == len(set(names))
    assert not set(names) & set(_EXCLUDED_TABLES)
    assert {"users", "user_sessions", "worker_sessions", "project_payload_stores"} <= set(
        _EXCLUDED_TABLES
    )
    assert all(rule.predicate.count("%s") == 1 for rule in _TABLE_RULES)


def test_postgres_inventory_counts_indirect_rows_and_project_payloads(postgres_repo) -> None:
    project_id = str(postgres_repo.create_project(f"archive-preview-{uuid4().hex}")["id"])
    other_id = str(postgres_repo.create_project(f"archive-preview-other-{uuid4().hex}")["id"])
    run_id, asset_id, frame_id = str(uuid4()), str(uuid4()), str(uuid4())
    other_run, other_asset, other_frame = str(uuid4()), str(uuid4()), str(uuid4())
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.executemany(
            f"""INSERT INTO {postgres_repo.schema}.runs
                (id,project_id,run_key,instrument,source_path,source_type)
                VALUES (%s,%s,%s,'fixture',%s,'video')""",
            [
                (run_id, project_id, run_id, "/archive/source.avi"),
                (other_run, other_id, other_run, "/other/source.avi"),
            ],
        )
        cursor.executemany(
            f"""INSERT INTO {postgres_repo.schema}.raw_assets
                (id,project_id,run_id,filename,path,kind,checksum,size_bytes)
                VALUES (%s,%s,%s,%s,%s,'video',%s,%s)""",
            [
                (asset_id, project_id, run_id, "source.avi", "/archive/source.avi", "a" * 64, 123),
                (other_asset, other_id, other_run, "source.avi", "/other/source.avi", "b" * 64, 456),
            ],
        )
        cursor.executemany(
            f"""INSERT INTO {postgres_repo.schema}.frames
                (id,run_id,asset_id,frame_index,width,height,kvstore_hash,preview_thumbhash,payload_ref)
                VALUES (%s,%s,%s,0,4,3,%s,%s,%s)""",
            [
                (frame_id, run_id, asset_id, "1" * 64, b"preview", "1" * 64),
                (other_frame, other_run, other_asset, "2" * 64, b"other", "2" * 64),
            ],
        )
        connection.commit()

    result = build_project_archive_inventory(postgres_repo, project_id, dependency_sample_limit=5)
    rows = {row["table"]: row["row_count"] for row in result["tables"]["known"]}
    assert rows["projects"] == rows["runs"] == rows["raw_assets"] == rows["frames"] == 1
    assert result["payloads"]["distinct_object_count"] == 1
    assert result["inline_binary"]["logical_bytes"] == len(b"preview")
    raw_assets = next(
        source for source in result["external_dependencies"]["sources"]
        if source["kind"] == "raw_asset"
    )
    assert raw_assets["reference_count"] == 1
    assert raw_assets["declared_bytes"] == 123
    assert raw_assets["samples"][0]["locator"] == "/archive/source.avi"
    assert result["tables"]["unknown_ownership"] == []
