"""Project-scoped pointers to immutable processing-preset revisions."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from .postgres import PostgresRepository


class ProjectPresetTargetConflict(ValueError):
    """The target changed after a client read it."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


class ProjectPresetTargetRepository:
    """Persist a CAS-protected target without changing scientific products."""

    TARGET_KEY = "production"

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository
        self.schema = repository.schema

    def get(self, *, project_id: UUID | str) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            row = self._select(cursor, project)
        return self._view(row)

    def set(
        self,
        *,
        project_id: UUID | str,
        preset_revision_id: UUID | str | None,
        expected_revision: int,
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        target_revision = (
            None
            if preset_revision_id is None
            else _uuid(preset_revision_id, name="preset_revision_id")
        )
        expected = int(expected_revision)
        if expected < 0:
            raise ValueError("expected_revision must not be negative.")
        username = str(actor_username).strip()
        if not username:
            raise ValueError("actor_username must not be blank.")

        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    # Serializing on the project also prevents two first writers
                    # from both observing the absent target revision zero.
                    cursor.execute(
                        f"SELECT id FROM {self.schema}.projects WHERE id=%s FOR UPDATE",
                        (project,),
                    )
                    if cursor.fetchone() is None:
                        raise KeyError("Project was not found.")
                    cursor.execute(
                        f"""SELECT revision FROM {self.schema}.project_preset_targets
                        WHERE project_id=%s AND target_key=%s FOR UPDATE""",
                        (project, self.TARGET_KEY),
                    )
                    current = cursor.fetchone()
                    current_revision = 0 if current is None else int(current["revision"])
                    if current_revision != expected:
                        raise ProjectPresetTargetConflict(
                            "The Production target changed after it was opened; reload before saving."
                        )

                    preset_id = None
                    if target_revision is not None:
                        cursor.execute(
                            f"""SELECT revision.preset_id, preset.archived_at
                            FROM {self.schema}.processing_preset_revisions revision
                            JOIN {self.schema}.processing_presets preset
                              ON preset.id=revision.preset_id
                             AND preset.project_id=revision.project_id
                            WHERE revision.id=%s AND revision.project_id=%s""",
                            (target_revision, project),
                        )
                        preset = cursor.fetchone()
                        if preset is None:
                            raise KeyError(
                                "Processing preset revision was not found in this project."
                            )
                        if preset["archived_at"] is not None:
                            raise ValueError(
                                "An archived preset cannot become the Production target."
                            )
                        preset_id = preset["preset_id"]

                    next_revision = current_revision + 1
                    if current is None:
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.project_preset_targets
                            (project_id, target_key, preset_id, preset_revision_id, revision,
                             updated_by_user_id, updated_by_username)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                            (
                                project,
                                self.TARGET_KEY,
                                preset_id,
                                target_revision,
                                next_revision,
                                actor_user_id,
                                username,
                            ),
                        )
                    else:
                        cursor.execute(
                            f"""UPDATE {self.schema}.project_preset_targets
                            SET preset_id=%s, preset_revision_id=%s, revision=%s,
                                updated_by_user_id=%s, updated_by_username=%s,
                                updated_at=NOW()
                            WHERE project_id=%s AND target_key=%s AND revision=%s""",
                            (
                                preset_id,
                                target_revision,
                                next_revision,
                                actor_user_id,
                                username,
                                project,
                                self.TARGET_KEY,
                                current_revision,
                            ),
                        )
                        if cursor.rowcount != 1:
                            raise ProjectPresetTargetConflict(
                                "The Production target changed while it was being saved."
                            )
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.project_preset_target_history
                        (project_id, target_key, revision, preset_id, preset_revision_id,
                         updated_by_user_id, updated_by_username)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                        (
                            project,
                            self.TARGET_KEY,
                            next_revision,
                            preset_id,
                            target_revision,
                            actor_user_id,
                            username,
                        ),
                    )
                    row = self._select(cursor, project)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self._view(row)

    def _select(self, cursor: Any, project_id: UUID) -> dict[str, Any] | None:
        cursor.execute(
            f"""SELECT target.*, preset.name AS preset_name,
                       selected.revision_number AS preset_revision_number,
                       selected.pipeline_version, selected.config_hash,
                       preset.current_revision_id AS preset_current_revision_id,
                       current.revision_number AS preset_current_revision_number
                FROM {self.schema}.project_preset_targets target
                LEFT JOIN {self.schema}.processing_presets preset
                  ON preset.id=target.preset_id AND preset.project_id=target.project_id
                LEFT JOIN {self.schema}.processing_preset_revisions selected
                  ON selected.id=target.preset_revision_id
                 AND selected.preset_id=target.preset_id
                 AND selected.project_id=target.project_id
                LEFT JOIN {self.schema}.processing_preset_revisions current
                  ON current.id=preset.current_revision_id
                 AND current.preset_id=preset.id
                 AND current.project_id=preset.project_id
                WHERE target.project_id=%s AND target.target_key=%s""",
            (project_id, self.TARGET_KEY),
        )
        return cursor.fetchone()

    def _view(self, row: dict[str, Any] | None) -> dict[str, Any]:
        if row is None:
            return {
                "target_key": self.TARGET_KEY,
                "revision": 0,
                "preset_id": None,
                "preset_revision_id": None,
                "preset_name": None,
                "preset_revision_number": None,
                "pipeline_version": None,
                "config_hash": None,
                "preset_current_revision_id": None,
                "preset_current_revision_number": None,
                "update_available": False,
                "updated_by_user_id": None,
                "updated_by_username": None,
                "updated_at": None,
            }
        result = dict(row)
        result["update_available"] = bool(
            result.get("preset_revision_id")
            and result.get("preset_current_revision_id")
            and result["preset_revision_id"] != result["preset_current_revision_id"]
        )
        result.pop("project_id", None)
        result.pop("created_at", None)
        return result
