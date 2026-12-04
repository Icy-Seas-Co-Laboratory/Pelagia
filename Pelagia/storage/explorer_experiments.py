"""PostgreSQL authority for durable, project-scoped Explorer definitions."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from .postgres import PostgresRepository


class ExplorerExperimentConflict(ValueError):
    """An experiment's current revision or save request changed concurrently."""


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


def experiment_definition_hash(definition: Mapping[str, Any]) -> str:
    """Hash the scientific definition, intentionally excluding display state."""
    encoded = json.dumps(
        _json_value(definition, name="definition"), sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode()
    return hashlib.sha256(b"pelagia-explorer-experiment:v1\0" + encoded).hexdigest()


class ExplorerExperimentRepository:
    """Persist named containers and immutable experiment definition revisions."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    @staticmethod
    def _name(value: str) -> str:
        name = str(value).strip()
        if not 1 <= len(name) <= 120:
            raise ValueError("Experiment name must contain between 1 and 120 characters.")
        return name

    @staticmethod
    def _notes(value: str | None) -> str | None:
        if value is None:
            return None
        notes = str(value).strip()
        if len(notes) > 16_000:
            raise ValueError("Experiment notes must be at most 16000 characters.")
        return notes or None

    @staticmethod
    def _document(
        definition: Mapping[str, Any], view_state: Mapping[str, Any] | None,
    ) -> tuple[str, str, str]:
        scientific = _json_value(definition, name="definition")
        view = _json_value(view_state or {}, name="view_state")
        if not isinstance(scientific, dict) or not isinstance(view, dict):
            raise ValueError("Experiment definition and view_state must be JSON objects.")
        return (
            json.dumps(scientific, sort_keys=True, separators=(",", ":"), allow_nan=False),
            json.dumps(view, sort_keys=True, separators=(",", ":"), allow_nan=False),
            experiment_definition_hash(scientific),
        )

    def create(
        self, *, project_id: UUID | str, name: str, notes: str | None,
        definition: Mapping[str, Any], view_state: Mapping[str, Any] | None,
        request_id: str | None, actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        document = self._document(definition, view_state)
        request = self._request_id(request_id)
        if request is not None:
            replay = self._create_replay(
                project_id=project, request_id=request, name=name, document=document,
                actor_user_id=actor_user_id,
            )
            if replay is not None:
                return replay
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""INSERT INTO {self.repository.schema}.explorer_experiments
                        (project_id, name, notes, created_by_user_id, created_by_username)
                        VALUES (%s, %s, %s, %s, %s) RETURNING *""",
                        (project, self._name(name), self._notes(notes), actor_user_id, actor_username),
                    )
                    experiment = cursor.fetchone()
                    revision = self._insert_revision(
                        cursor, experiment_id=experiment["id"], project_id=project,
                        revision_number=1, document=document, request_id=request,
                        actor_user_id=actor_user_id, actor_username=actor_username,
                    )
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.explorer_experiments
                        SET current_revision_id = %s, updated_at = NOW()
                        WHERE id = %s AND project_id = %s""",
                        (revision["id"], experiment["id"], project),
                    )
                connection.commit()
                return {**experiment, "current_revision_id": revision["id"], "current_revision": revision}
            except Exception as exc:
                connection.rollback()
                if getattr(exc, "sqlstate", None) == "23505":
                    if request is not None:
                        replay = self._create_replay(
                            project_id=project, request_id=request, name=name, document=document,
                            actor_user_id=actor_user_id,
                        )
                        if replay is not None:
                            return replay
                    raise ExplorerExperimentConflict(
                        "An experiment with this name already exists in the project, or request_id was already used."
                    ) from exc
                raise

    def add_revision(
        self, *, project_id: UUID | str, experiment_id: UUID | str,
        expected_current_revision_id: UUID | str, request_id: str,
        definition: Mapping[str, Any], view_state: Mapping[str, Any] | None,
        notes: str | None, actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        experiment = _uuid(experiment_id, name="experiment_id")
        expected = _uuid(expected_current_revision_id, name="expected_current_revision_id")
        request = self._request_id(request_id)
        assert request is not None
        document = self._document(definition, view_state)
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id, current_revision_id FROM {self.repository.schema}.explorer_experiments
                        WHERE id = %s AND project_id = %s FOR UPDATE""", (experiment, project),
                    )
                    container = cursor.fetchone()
                    if container is None:
                        raise KeyError("Explorer experiment was not found in this project.")
                    cursor.execute(
                        f"""SELECT * FROM {self.repository.schema}.explorer_experiment_revisions
                        WHERE experiment_id = %s AND project_id = %s AND request_id = %s""",
                        (experiment, project, request),
                    )
                    replay = cursor.fetchone()
                    if replay is not None:
                        if replay["created_by_user_id"] != actor_user_id:
                            raise ExplorerExperimentConflict(
                                "request_id was already used by another project member."
                            )
                        if (
                            replay["definition_hash"] != document[2]
                            or replay["definition"] != json.loads(document[0])
                            or replay["view_state"] != json.loads(document[1])
                        ):
                            raise ExplorerExperimentConflict(
                                "request_id was already used for a different experiment save."
                            )
                        connection.commit()
                        return replay
                    if container["current_revision_id"] != expected:
                        raise ExplorerExperimentConflict(
                            "The experiment changed after it was opened; reload the current revision before saving."
                        )
                    cursor.execute(
                        f"""SELECT COALESCE(MAX(revision_number), 0) + 1 AS next_revision
                        FROM {self.repository.schema}.explorer_experiment_revisions
                        WHERE experiment_id = %s AND project_id = %s""", (experiment, project),
                    )
                    revision = self._insert_revision(
                        cursor, experiment_id=experiment, project_id=project,
                        revision_number=int(cursor.fetchone()["next_revision"]), document=document,
                        request_id=request, actor_user_id=actor_user_id, actor_username=actor_username,
                    )
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.explorer_experiments
                        SET current_revision_id = %s, notes = %s, updated_at = NOW()
                        WHERE id = %s AND project_id = %s AND current_revision_id = %s""",
                        (revision["id"], self._notes(notes), experiment, project, expected),
                    )
                    if cursor.rowcount != 1:
                        raise ExplorerExperimentConflict("The experiment current revision changed while saving.")
                connection.commit()
                return revision
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _request_id(value: str | None) -> str | None:
        if value is None:
            return None
        request = str(value).strip()
        if not 1 <= len(request) <= 128:
            raise ValueError("request_id must contain between 1 and 128 characters.")
        return request

    def _create_replay(self, *, project_id: UUID, request_id: str, name: str,
                       document: tuple[str, str, str], actor_user_id: str | None) -> dict[str, Any] | None:
        """Return the same actor's matching create intent without exposing others' saves."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT revision.definition, revision.view_state, revision.definition_hash,
                           experiment.id, experiment.name, revision.created_by_user_id
                FROM {self.repository.schema}.explorer_experiment_revisions revision
                JOIN {self.repository.schema}.explorer_experiments experiment
                  ON experiment.id = revision.experiment_id AND experiment.project_id = revision.project_id
                WHERE revision.project_id = %s AND revision.request_id = %s AND revision.revision_number = 1""",
                (project_id, request_id),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        if row["created_by_user_id"] != actor_user_id:
            raise ExplorerExperimentConflict("request_id was already used by another project member.")
        if (
            row["name"] != self._name(name)
            or row["definition_hash"] != document[2]
            or row["definition"] != json.loads(document[0])
            or row["view_state"] != json.loads(document[1])
        ):
            raise ExplorerExperimentConflict("request_id was already used for a different experiment save.")
        result = self.get(row["id"], project_id=project_id)
        assert result is not None
        return result

    def _insert_revision(self, cursor, *, experiment_id: UUID, project_id: UUID,
                         revision_number: int, document: tuple[str, str, str], request_id: str | None,
                         actor_user_id: str | None, actor_username: str) -> dict[str, Any]:
        definition, view_state, definition_hash = document
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.explorer_experiment_revisions
            (experiment_id, project_id, revision_number, definition, view_state, definition_hash,
             request_id, created_by_user_id, created_by_username)
            VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s) RETURNING *""",
            (experiment_id, project_id, revision_number, definition, view_state, definition_hash,
             request_id, actor_user_id, actor_username),
        )
        return cursor.fetchone()

    def list(self, *, project_id: UUID | str) -> list[dict[str, Any]]:
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT id, project_id, name, notes, current_revision_id, created_at, updated_at
                FROM {self.repository.schema}.explorer_experiments
                WHERE project_id = %s ORDER BY lower(name), id""", (project,),
            )
            return cursor.fetchall()

    def get(self, experiment_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        experiment = _uuid(experiment_id, name="experiment_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT experiment.*, revision.id AS revision_id, revision.revision_number,
                           revision.definition, revision.view_state, revision.definition_hash,
                           revision.request_id, revision.created_by_user_id AS revision_created_by_user_id,
                           revision.created_by_username AS revision_created_by_username,
                           revision.created_at AS revision_created_at
                FROM {self.repository.schema}.explorer_experiments experiment
                JOIN {self.repository.schema}.explorer_experiment_revisions revision
                  ON revision.id = experiment.current_revision_id
                 AND revision.experiment_id = experiment.id AND revision.project_id = experiment.project_id
                WHERE experiment.id = %s AND experiment.project_id = %s""", (experiment, project),
            )
            row = cursor.fetchone()
            return None if row is None else self._with_current_revision(row)

    def list_revisions(self, experiment_id: UUID | str, *, project_id: UUID | str) -> list[dict[str, Any]]:
        experiment = _uuid(experiment_id, name="experiment_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.explorer_experiment_revisions
                WHERE experiment_id = %s AND project_id = %s ORDER BY revision_number DESC""", (experiment, project),
            )
            return cursor.fetchall()

    def get_revision(self, revision_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        revision = _uuid(revision_id, name="revision_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT revision.*, experiment.name AS experiment_name, experiment.notes AS experiment_notes
                FROM {self.repository.schema}.explorer_experiment_revisions revision
                JOIN {self.repository.schema}.explorer_experiments experiment
                  ON experiment.id = revision.experiment_id AND experiment.project_id = revision.project_id
                WHERE revision.id = %s AND revision.project_id = %s""", (revision, project),
            )
            return cursor.fetchone()

    @staticmethod
    def _with_current_revision(row: Mapping[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["current_revision"] = {
            "id": item.pop("revision_id"), "experiment_id": item["id"],
            "project_id": item["project_id"], "revision_number": item.pop("revision_number"),
            "definition": item.pop("definition"), "view_state": item.pop("view_state"),
            "definition_hash": item.pop("definition_hash"), "request_id": item.pop("request_id"),
            "created_by_user_id": item.pop("revision_created_by_user_id"),
            "created_by_username": item.pop("revision_created_by_username"),
            "created_at": item.pop("revision_created_at"),
        }
        return item
