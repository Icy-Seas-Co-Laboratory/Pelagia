"""PostgreSQL authority for project-scoped immutable processing presets."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from .postgres import PostgresRepository


class ProcessingPresetConflict(ValueError):
    """The named preset or expected current revision changed concurrently."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _json_value(value: Any, *, name: str) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must contain only finite JSON numbers.")
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{name} object keys must be strings.")
            result[key] = _json_value(item, name=name)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_value(item, name=name) for item in value]
    raise ValueError(f"{name} must contain only JSON values.")


def preset_config_hash(
    *, pipeline_version: str, settings_schema_version: str,
    settings: Mapping[str, Any], compatibility: Mapping[str, Any],
) -> str:
    """Hash the exact immutable revision document with stable serialization."""
    document = {
        "pipeline_version": pipeline_version,
        "settings_schema_version": settings_schema_version,
        "settings": _json_value(settings, name="settings"),
        "compatibility": _json_value(compatibility, name="compatibility"),
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(b"pelagia-processing-preset:v1\0" + encoded).hexdigest()


class ProcessingPresetRepository:
    """Persist named preset containers and append-only scientific revisions."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    @staticmethod
    def _name(value: str) -> str:
        name = str(value).strip()
        if not 1 <= len(name) <= 120:
            raise ValueError("Preset name must contain between 1 and 120 characters.")
        return name

    @staticmethod
    def _description(value: str | None) -> str | None:
        if value is None:
            return None
        description = str(value).strip()
        if len(description) > 4_000:
            raise ValueError("Preset description must be at most 4000 characters.")
        return description or None

    @staticmethod
    def _revision_document(
        *, pipeline_version: str, settings_schema_version: str,
        settings: Mapping[str, Any], compatibility: Mapping[str, Any],
    ) -> tuple[str, str, str, str, str]:
        pipeline = str(pipeline_version).strip()
        schema_version = str(settings_schema_version).strip()
        if not pipeline or not schema_version:
            raise ValueError("Pipeline and settings schema versions must not be blank.")
        normalized_settings = _json_value(settings, name="settings")
        normalized_compatibility = _json_value(compatibility, name="compatibility")
        if not isinstance(normalized_settings, dict) or not isinstance(normalized_compatibility, dict):
            raise ValueError("Preset settings and compatibility must be JSON objects.")
        config_hash = preset_config_hash(
            pipeline_version=pipeline, settings_schema_version=schema_version,
            settings=normalized_settings, compatibility=normalized_compatibility,
        )
        return (
            pipeline, schema_version,
            json.dumps(normalized_settings, sort_keys=True, separators=(",", ":"), allow_nan=False),
            json.dumps(normalized_compatibility, sort_keys=True, separators=(",", ":"), allow_nan=False),
            config_hash,
        )

    def create(
        self, *, project_id: UUID | str, name: str, description: str | None,
        pipeline_version: str, settings_schema_version: str,
        settings: Mapping[str, Any], compatibility: Mapping[str, Any],
        actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        resolved_name = self._name(name)
        resolved_description = self._description(description)
        document = self._revision_document(
            pipeline_version=pipeline_version, settings_schema_version=settings_schema_version,
            settings=settings, compatibility=compatibility,
        )
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""INSERT INTO {self.repository.schema}.processing_presets
                        (project_id, name, description, created_by_user_id, created_by_username)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING *""",
                        (project, resolved_name, resolved_description, actor_user_id, actor_username),
                    )
                    preset = cursor.fetchone()
                    revision = self._insert_revision(
                        cursor, preset_id=preset["id"], project_id=project, revision_number=1,
                        document=document, actor_user_id=actor_user_id, actor_username=actor_username,
                    )
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.processing_presets
                        SET current_revision_id = %s, updated_at = NOW()
                        WHERE id = %s AND project_id = %s""",
                        (revision["id"], preset["id"], project),
                    )
                connection.commit()
                return {**preset, "current_revision_id": revision["id"], "current_revision": revision}
            except Exception as exc:
                connection.rollback()
                if getattr(exc, "sqlstate", None) == "23505":
                    raise ProcessingPresetConflict(
                        "An active preset with this name already exists in the project."
                    ) from exc
                raise

    def add_revision(
        self, *, project_id: UUID | str, preset_id: UUID | str,
        expected_current_revision_id: UUID | str, pipeline_version: str,
        settings_schema_version: str, settings: Mapping[str, Any],
        compatibility: Mapping[str, Any], actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        preset = _uuid(preset_id, name="preset_id")
        expected = _uuid(expected_current_revision_id, name="expected_current_revision_id")
        document = self._revision_document(
            pipeline_version=pipeline_version, settings_schema_version=settings_schema_version,
            settings=settings, compatibility=compatibility,
        )
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id, current_revision_id, archived_at
                        FROM {self.repository.schema}.processing_presets
                        WHERE id = %s AND project_id = %s FOR UPDATE""",
                        (preset, project),
                    )
                    container = cursor.fetchone()
                    if container is None:
                        raise KeyError("Processing preset was not found in this project.")
                    if container["archived_at"] is not None:
                        raise ValueError("Archived processing presets cannot receive new revisions.")
                    if container["current_revision_id"] != expected:
                        raise ProcessingPresetConflict(
                            "The preset changed after it was opened; reload the current revision before saving."
                        )
                    cursor.execute(
                        f"""SELECT COALESCE(MAX(revision_number), 0) + 1 AS next_revision
                        FROM {self.repository.schema}.processing_preset_revisions
                        WHERE preset_id = %s AND project_id = %s""",
                        (preset, project),
                    )
                    number = int(cursor.fetchone()["next_revision"])
                    revision = self._insert_revision(
                        cursor, preset_id=preset, project_id=project, revision_number=number,
                        document=document, actor_user_id=actor_user_id, actor_username=actor_username,
                    )
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.processing_presets
                        SET current_revision_id = %s, updated_at = NOW()
                        WHERE id = %s AND project_id = %s AND current_revision_id = %s""",
                        (revision["id"], preset, project, expected),
                    )
                    if cursor.rowcount != 1:
                        raise ProcessingPresetConflict(
                            "The preset current revision changed while the new revision was being saved."
                        )
                connection.commit()
                return revision
            except Exception:
                connection.rollback()
                raise

    def _insert_revision(
        self, cursor, *, preset_id: UUID, project_id: UUID, revision_number: int,
        document: tuple[str, str, str, str, str], actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        pipeline, schema_version, settings_json, compatibility_json, config_hash = document
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.processing_preset_revisions
            (preset_id, project_id, revision_number, pipeline_version, settings_schema_version,
             settings, compatibility, config_hash, created_by_user_id, created_by_username)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
            RETURNING *""",
            (preset_id, project_id, revision_number, pipeline, schema_version,
             settings_json, compatibility_json, config_hash, actor_user_id, actor_username),
        )
        return cursor.fetchone()

    def list(self, *, project_id: UUID | str, include_archived: bool = False) -> list[dict[str, Any]]:
        project = _uuid(project_id, name="project_id")
        archived = "" if include_archived else "AND preset.archived_at IS NULL"
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT preset.*, revision.id AS revision_id,
                           revision.revision_number, revision.pipeline_version,
                           revision.settings_schema_version, revision.settings,
                           revision.compatibility, revision.config_hash,
                           revision.created_by_user_id AS revision_created_by_user_id,
                           revision.created_by_username AS revision_created_by_username,
                           revision.created_at AS revision_created_at
                FROM {self.repository.schema}.processing_presets preset
                JOIN {self.repository.schema}.processing_preset_revisions revision
                  ON revision.id = preset.current_revision_id
                 AND revision.preset_id = preset.id AND revision.project_id = preset.project_id
                WHERE preset.project_id = %s {archived}
                ORDER BY lower(preset.name), preset.id""",
                (project,),
            )
            return [self._with_current_revision(row) for row in cursor.fetchall()]

    def get(self, preset_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        preset = _uuid(preset_id, name="preset_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT preset.*, revision.id AS revision_id,
                           revision.revision_number, revision.pipeline_version,
                           revision.settings_schema_version, revision.settings,
                           revision.compatibility, revision.config_hash,
                           revision.created_by_user_id AS revision_created_by_user_id,
                           revision.created_by_username AS revision_created_by_username,
                           revision.created_at AS revision_created_at
                FROM {self.repository.schema}.processing_presets preset
                JOIN {self.repository.schema}.processing_preset_revisions revision
                  ON revision.id = preset.current_revision_id
                 AND revision.preset_id = preset.id AND revision.project_id = preset.project_id
                WHERE preset.id = %s AND preset.project_id = %s""",
                (preset, project),
            )
            row = cursor.fetchone()
            return None if row is None else self._with_current_revision(row)

    def get_revision(self, revision_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        revision = _uuid(revision_id, name="revision_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT revision.*, preset.name AS preset_name,
                           preset.description AS preset_description, preset.archived_at
                FROM {self.repository.schema}.processing_preset_revisions revision
                JOIN {self.repository.schema}.processing_presets preset
                  ON preset.id = revision.preset_id AND preset.project_id = revision.project_id
                WHERE revision.id = %s AND revision.project_id = %s""",
                (revision, project),
            )
            return cursor.fetchone()

    def list_revisions(
        self, preset_id: UUID | str, *, project_id: UUID | str,
    ) -> list[dict[str, Any]]:
        preset = _uuid(preset_id, name="preset_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT revision.*
                FROM {self.repository.schema}.processing_preset_revisions revision
                JOIN {self.repository.schema}.processing_presets preset
                  ON preset.id = revision.preset_id AND preset.project_id = revision.project_id
                WHERE revision.preset_id = %s AND revision.project_id = %s
                ORDER BY revision.revision_number DESC""",
                (preset, project),
            )
            return cursor.fetchall()

    def archive(self, preset_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        preset = _uuid(preset_id, name="preset_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.processing_presets
                    SET archived_at = COALESCE(archived_at, NOW()), updated_at = NOW()
                    WHERE id = %s AND project_id = %s RETURNING *""",
                    (preset, project),
                )
                row = cursor.fetchone()
            connection.commit()
            return row

    def update_metadata(
        self, preset_id: UUID | str, *, project_id: UUID | str,
        name: str | None = None, description: str | None = None,
        update_name: bool = False, update_description: bool = False,
    ) -> dict[str, Any] | None:
        """Update non-scientific container metadata without changing a revision."""
        preset = _uuid(preset_id, name="preset_id")
        project = _uuid(project_id, name="project_id")
        assignments: list[str] = []
        values: list[Any] = []
        if update_name:
            if name is None:
                raise ValueError("Preset name cannot be null.")
            assignments.append("name = %s")
            values.append(self._name(name))
        if update_description:
            assignments.append("description = %s")
            values.append(self._description(description))
        if not assignments:
            return self.get(preset, project_id=project)
        assignments.append("updated_at = NOW()")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.processing_presets
                        SET {', '.join(assignments)}
                        WHERE id = %s AND project_id = %s RETURNING id""",
                        (*values, preset, project),
                    )
                    found = cursor.fetchone()
                connection.commit()
            except Exception as exc:
                connection.rollback()
                if getattr(exc, "sqlstate", None) == "23505":
                    raise ProcessingPresetConflict(
                        "An active preset with this name already exists in the project."
                    ) from exc
                raise
        return None if found is None else self.get(preset, project_id=project)

    @staticmethod
    def _with_current_revision(row: Mapping[str, Any]) -> dict[str, Any]:
        item = dict(row)
        revision = {
            "id": item.pop("revision_id"),
            "preset_id": item["id"],
            "project_id": item["project_id"],
            "revision_number": item.pop("revision_number"),
            "pipeline_version": item.pop("pipeline_version"),
            "settings_schema_version": item.pop("settings_schema_version"),
            "settings": item.pop("settings"),
            "compatibility": item.pop("compatibility"),
            "config_hash": item.pop("config_hash"),
            "created_by_user_id": item.pop("revision_created_by_user_id"),
            "created_by_username": item.pop("revision_created_by_username"),
            "created_at": item.pop("revision_created_at"),
        }
        item["current_revision"] = revision
        return item
