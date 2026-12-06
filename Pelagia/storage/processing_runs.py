"""Persistence for immutable processing-run submission intent.

The existing processing queue remains responsible for durable execution.  This
module freezes an authorized asset set and its registered source identity so a
later processing-run lifecycle can use it without re-evaluating mutable input.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from .postgres import PostgresRepository, ProjectAssetsFinalized


class ProcessingRunConflict(ValueError):
    """A processing-run request ID was reused with different frozen intent."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _canonical_json(value: Any) -> Any:
    """Validate JSON-compatible values without coercing keys or numbers."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("resolved_config must contain only finite JSON numbers.")
        return value
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("resolved_config object keys must be strings.")
            normalized[key] = _canonical_json(item)
        return normalized
    if isinstance(value, (list, tuple)):
        return [_canonical_json(item) for item in value]
    raise ValueError("resolved_config must contain only JSON values.")


def _canonical_config(config: Mapping[str, Any]) -> tuple[str, str]:
    if not isinstance(config, Mapping):
        raise ValueError("resolved_config must be a JSON object.")
    normalized = _canonical_json(config)
    serialized = json.dumps(normalized, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(b"pelagia-processing-config:v1\0" + serialized.encode("utf-8")).hexdigest()
    return serialized, digest


class ProcessingRunRepository:
    """Freeze processing-run intent using the operational PostgreSQL authority."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def freeze(
        self,
        *,
        project_id: UUID | str,
        request_id: UUID | str,
        pipeline_version: str,
        resolved_config: Mapping[str, Any],
        asset_ids: Sequence[UUID | str],
        _connection=None,
        _return_created: bool = False,
    ) -> UUID | tuple[UUID, bool]:
        """Persist resolved intent and registered asset metadata in one transaction."""
        project = _uuid(project_id, name="project_id")
        request = _uuid(request_id, name="request_id")
        if not isinstance(pipeline_version, str):
            raise ValueError("pipeline_version must be a string.")
        pipeline = pipeline_version.strip()
        if not pipeline:
            raise ValueError("pipeline_version must not be blank.")
        config_json, config_hash = _canonical_config(resolved_config)
        assets = sorted({_uuid(asset_id, name="asset_ids item") for asset_id in asset_ids})
        if not assets:
            raise ValueError("asset_ids must contain at least one asset.")

        with self.repository._operation_connection(_connection) as connection:
            with connection.cursor() as cursor:
                try:
                    self.repository._assert_project_assets_open_in_cursor(
                        cursor, str(project), operation="submit a processing run",
                    )
                except ProjectAssetsFinalized as exc:
                    raise ProcessingRunConflict(str(exc)) from exc
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.processing_runs
                    (project_id, request_id, pipeline_version, resolved_config, config_hash)
                    VALUES (%s, %s, %s, %s::json, %s)
                    ON CONFLICT (project_id, request_id) DO NOTHING
                    RETURNING id""",
                    (project, request, pipeline, config_json, config_hash),
                )
                inserted = cursor.fetchone()
                if inserted is None:
                    cursor.execute(
                        f"""SELECT id, pipeline_version, config_hash
                        FROM {self.repository.schema}.processing_runs
                        WHERE project_id = %s AND request_id = %s
                        FOR UPDATE""",
                        (project, request),
                    )
                    existing = cursor.fetchone()
                    if existing is None:
                        raise RuntimeError("Processing-run idempotency lookup failed.")
                    cursor.execute(
                        f"""SELECT asset_id FROM {self.repository.schema}.processing_run_targets
                        WHERE processing_run_id = %s AND project_id = %s ORDER BY asset_id""",
                        (existing["id"], project),
                    )
                    existing_assets = [row["asset_id"] for row in cursor.fetchall()]
                    if (
                        existing["pipeline_version"] != pipeline
                        or existing["config_hash"] != config_hash
                        or existing_assets != assets
                    ):
                        raise ProcessingRunConflict(
                            "request_id was already used with different processing-run intent."
                        )
                    if _return_created:
                        return existing["id"], False
                    return existing["id"]

                run_id = inserted["id"]
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.processing_run_targets
                    (processing_run_id, project_id, asset_id, acquisition_run_id,
                     source_checksum, source_size_bytes)
                    SELECT %s, assets.project_id, assets.id, assets.run_id, assets.checksum, assets.size_bytes
                    FROM {self.repository.schema}.raw_assets assets
                    JOIN {self.repository.schema}.runs acquisition_runs
                      ON acquisition_runs.id = assets.run_id
                     AND acquisition_runs.project_id = assets.project_id
                    WHERE assets.project_id = %s AND assets.id = ANY(%s::uuid[])
                    FOR KEY SHARE OF assets, acquisition_runs""",
                    (run_id, project, assets),
                )
                if cursor.rowcount != len(assets):
                    raise ValueError("One or more selected assets are unavailable in this project.")
        if _return_created:
            return run_id, True
        return run_id

    def get(self, run_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        run = _uuid(run_id, name="run_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id, project_id, request_id, pipeline_version, resolved_config,
                               config_hash, created_at
                    FROM {self.repository.schema}.processing_runs
                    WHERE id = %s AND project_id = %s""",
                    (run, project),
                )
                return cursor.fetchone()

    def list_targets(
        self,
        run_id: UUID | str,
        *,
        project_id: UUID | str,
        after_asset_id: UUID | str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        run = _uuid(run_id, name="run_id")
        project = _uuid(project_id, name="project_id")
        after = None if after_asset_id is None else _uuid(after_asset_id, name="after_asset_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250.")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT processing_run_id, project_id, asset_id, acquisition_run_id,
                               source_checksum, source_size_bytes, created_at
                    FROM {self.repository.schema}.processing_run_targets
                    WHERE processing_run_id = %s AND project_id = %s
                      AND (%s::uuid IS NULL OR asset_id > %s::uuid)
                    ORDER BY asset_id
                    LIMIT %s""",
                    (run, project, after, after, limit),
                )
                return cursor.fetchall()
