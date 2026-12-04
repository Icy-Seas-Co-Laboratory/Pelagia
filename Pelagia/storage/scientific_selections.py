"""Durable, project-scoped frozen observation membership."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from .postgres import PostgresRepository
from .refinement_generations import RefinementGenerationRepository


class ScientificSelectionConflict(ValueError):
    """A request identifier was reused with a different frozen intent."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _canonical(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("selection scope must contain finite JSON values.")
        return value
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("selection scope object keys must be strings.")
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    raise ValueError("selection scope must contain JSON values.")


def _intent(scope: Mapping[str, Any], mode: str, ids: Sequence[UUID], excluded: Sequence[UUID]) -> tuple[str, str]:
    canonical = _canonical(scope)
    payload = {"scope": canonical, "mode": mode, "observation_ids": [str(item) for item in ids], "exclude_ids": [str(item) for item in excluded]}
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return serialized, hashlib.sha256(b"pelagia-scientific-selection:v1\0" + serialized.encode()).hexdigest()


class ScientificSelectionRepository:
    """Materialize query membership in PostgreSQL instead of browser memory."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def freeze_observations(
        self, *, project_id: UUID | str, owner_user_id: UUID | str | None, request_id: UUID | str,
        scope: Mapping[str, Any], observation_ids: Sequence[UUID | str] | None = None,
        exclude_ids: Sequence[UUID | str] | None = None,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        owner = None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id")
        request = _uuid(request_id, name="request_id")
        ids = sorted({_uuid(item, name="observation_ids item") for item in observation_ids or []}, key=str)
        excluded = sorted({_uuid(item, name="exclude_ids item") for item in exclude_ids or []}, key=str)
        if set(ids) & set(excluded):
            raise ValueError("observation_ids and exclude_ids must not overlap.")
        mode = "explicit" if observation_ids is not None else "matching"
        if mode == "explicit" and not ids:
            raise ValueError("observation_ids must contain at least one observation.")
        serialized, digest = _intent(scope, mode, ids, excluded)
        scope_json = json.dumps(_canonical(scope), sort_keys=True, separators=(",", ":"), allow_nan=False)
        excluded_json = json.dumps([str(item) for item in excluded], separators=(",", ":"))
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                # Interactive selection freezes must fail clearly rather than
                # monopolize a request worker while a future job path is built.
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.scientific_selections
                    (project_id, owner_user_id, request_id, entity_type, scope, requested_excluded_observation_ids,
                     requested_exclusion_count, scope_digest, selection_mode)
                    VALUES (%s, %s, %s, 'observation', %s::jsonb, %s::jsonb, %s, %s, %s)
                    ON CONFLICT (project_id, owner_user_id, request_id) DO NOTHING RETURNING id""",
                    (project, owner, request, scope_json, excluded_json, len(excluded), digest, mode),
                )
                created = cursor.fetchone()
                if created is None:
                    cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                        WHERE project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND request_id = %s FOR UPDATE""", (project, owner, request))
                    existing = cursor.fetchone()
                    if existing is None or existing["scope_digest"] != digest:
                        raise ScientificSelectionConflict("request_id was already used with different selection intent.")
                    return existing
                selection_id = created["id"]
                generations = RefinementGenerationRepository(self.repository)
                if excluded:
                    cursor.execute(
                        f"SELECT count(*) AS count FROM {self.repository.schema}.versioned_refined_rois "
                        "WHERE project_id = %s AND id = ANY(%s::uuid[])", (project, excluded),
                    )
                    if cursor.fetchone()["count"] != len(excluded):
                        raise ValueError("One or more excluded observations are unavailable in this project.")
                if mode == "explicit":
                    cursor.execute(
                        f"""WITH boundary AS (
                          UPDATE {self.repository.schema}.scientific_selections
                          SET created_at = statement_timestamp() WHERE id = %s RETURNING id
                        )
                        INSERT INTO {self.repository.schema}.scientific_selection_observations
                        (selection_id, project_id, position, observation_id, generation_id, annotation_id, annotation_snapshot)
                        SELECT boundary.id, rois.project_id, row_number() OVER (ORDER BY rois.id) - 1, rois.id, rois.generation_id,
                               annotation.id, CASE WHEN annotation.id IS NOT NULL THEN jsonb_build_object(
                                 'id', annotation.id, 'label_id', annotation.label_id,
                                 'label_name', coalesce(label.display_name, label.name), 'status', annotation.status,
                                 'actor_user_id', annotation.actor_user_id, 'actor_username', annotation.actor_username,
                                 'method', annotation.method, 'parent_annotation_id', annotation.parent_annotation_id,
                                 'notes', annotation.notes, 'created_at', annotation.created_at) END
                        FROM {self.repository.schema}.versioned_refined_rois rois CROSS JOIN boundary
                        JOIN {self.repository.schema}.raw_assets asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        LEFT JOIN {self.repository.schema}.roi_label_annotations annotation
                          ON annotation.project_id = rois.project_id AND annotation.versioned_observation_id = rois.id AND annotation.is_current
                        LEFT JOIN {self.repository.schema}.classification_labels label
                          ON label.project_id = annotation.project_id AND label.id = annotation.label_id
                        WHERE rois.project_id = %s AND rois.id = ANY(%s::uuid[]) AND NOT rois.id = ANY(%s::uuid[])""",
                        (selection_id, project, ids, excluded),
                    )
                    if cursor.rowcount != len(ids):
                        raise ValueError("One or more observations are unavailable in this project.")
                else:
                    source, conditions, params = generations._observation_scope(
                        project, scope.get("generation_id"), scope.get("run_id"), scope.get("asset_id"), scope.get("search"),
                        label_id=scope.get("label_id"), annotation_state=scope.get("annotation_state", "any"),
                    )
                    method = scope.get("method")
                    if method:
                        conditions.append("rois.refinement_method = %s")
                        params.append(method)
                    cursor.execute(
                        f"""WITH boundary AS (
                          UPDATE {self.repository.schema}.scientific_selections
                          SET created_at = statement_timestamp() WHERE id = %s RETURNING id
                        )
                        INSERT INTO {self.repository.schema}.scientific_selection_observations
                        (selection_id, project_id, position, observation_id, generation_id, annotation_id, annotation_snapshot)
                        SELECT boundary.id, rois.project_id, row_number() OVER (ORDER BY rois.created_at, rois.id) - 1,
                               rois.id, rois.generation_id, annotation.id, CASE WHEN annotation.id IS NOT NULL THEN jsonb_build_object(
                                 'id', annotation.id, 'label_id', annotation.label_id,
                                 'label_name', coalesce(label.display_name, label.name), 'status', annotation.status,
                                 'actor_user_id', annotation.actor_user_id, 'actor_username', annotation.actor_username,
                                 'method', annotation.method, 'parent_annotation_id', annotation.parent_annotation_id,
                                 'notes', annotation.notes, 'created_at', annotation.created_at) END
                        FROM {source} CROSS JOIN boundary
                        JOIN {self.repository.schema}.raw_assets asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        LEFT JOIN {self.repository.schema}.roi_label_annotations annotation
                          ON annotation.project_id = rois.project_id AND annotation.versioned_observation_id = rois.id AND annotation.is_current
                        LEFT JOIN {self.repository.schema}.classification_labels label
                          ON label.project_id = annotation.project_id AND label.id = annotation.label_id
                        WHERE {' AND '.join(conditions)} AND NOT rois.id = ANY(%s::uuid[])""",
                        [selection_id, *params, excluded],
                    )
                cursor.execute(f"""UPDATE {self.repository.schema}.scientific_selections SET member_count =
                    (SELECT count(*) FROM {self.repository.schema}.scientific_selection_observations WHERE selection_id = %s)
                    WHERE id = %s RETURNING *""", (selection_id, selection_id))
                row = cursor.fetchone()
            connection.commit()
        return row

    def get(self, selection_id: UUID | str, *, project_id: UUID | str, owner_user_id: UUID | str | None) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                WHERE id = %s AND project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid""", (_uuid(selection_id, name="selection_id"), _uuid(project_id, name="project_id"), None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id")))
            return cursor.fetchone()

    def list(self, *, project_id: UUID | str, owner_user_id: UUID | str | None, after_id: UUID | str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 101:
            raise ValueError("limit must be between 1 and 101.")
        after = None if after_id is None else _uuid(after_id, name="after_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                WHERE project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND (%s::uuid IS NULL OR id < %s::uuid)
                ORDER BY id DESC LIMIT %s""", (_uuid(project_id, name="project_id"), None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id"), after, after, limit))
            return cursor.fetchall()

    def list_items(self, selection_id: UUID | str, *, project_id: UUID | str, owner_user_id: UUID | str | None, after_position: int | None, limit: int) -> list[dict[str, Any]] | None:
        selection = self.get(selection_id, project_id=project_id, owner_user_id=owner_user_id)
        if selection is None:
            return None
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT position, observation_id, generation_id, annotation_id, annotation_snapshot
                FROM {self.repository.schema}.scientific_selection_observations
                WHERE selection_id = %s AND project_id = %s AND (%s::bigint IS NULL OR position > %s)
                ORDER BY position LIMIT %s""", (selection["id"], _uuid(project_id, name="project_id"), after_position, after_position, limit))
            return cursor.fetchall()
