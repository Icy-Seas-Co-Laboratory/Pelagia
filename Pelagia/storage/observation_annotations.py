"""Project-scoped, append-only assertions for versioned observations."""

from __future__ import annotations

from typing import Any

from .postgres import PostgresRepository
from .observation_visibility import visible_observation_sql


class ObservationAnnotationConflict(ValueError):
    """The caller's expected current assertion no longer matches storage."""


class ObservationAnnotationRepository:
    """Keep annotation history attached to immutable versioned observations."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def list_labels(self, *, project_id: str, include_deprecated: bool = False) -> list[dict[str, Any]]:
        """Annotation choices need the catalog, not population-wide evidence counts."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT id,name,display_name,stable_concept_id,parent_label_id,deprecated_at
                    FROM {self.repository.schema}.classification_labels
                    WHERE project_id=%s AND (%s OR deprecated_at IS NULL)
                    ORDER BY deprecated_at NULLS FIRST, coalesce(display_name,name), id""",
                (project_id, include_deprecated),
            )
            return list(cursor.fetchall())

    def list_for_observation(
        self,
        observation_id: str,
        *,
        project_id: str,
    ) -> list[dict[str, Any]]:
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                self._require_observation(
                    cursor, observation_id=observation_id, project_id=project_id
                )
                cursor.execute(
                    f"""SELECT annotations.*
                    FROM {self.repository.schema}.roi_label_annotations annotations
                    WHERE annotations.project_id = %s
                      AND annotations.versioned_observation_id = %s
                    ORDER BY annotations.created_at DESC, annotations.id DESC""",
                    (project_id, observation_id),
                )
                return cursor.fetchall()

    def assign(
        self,
        *,
        project_id: str,
        observation_id: str,
        label_id: str,
        expected_current_id: str | None,
        actor_user_id: str | None,
        actor_username: str,
        notes: str | None = None,
        cursor=None,
    ) -> dict[str, Any]:
        """Replace a current assertion only when its caller-observed ID matches.

        The previous assertion remains in history as the new row's parent.
        Holding the observation row lock serializes competing CAS
        attempts even before the partial current-row index is consulted.
        """
        if cursor is not None:
            return self._assign(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                label_id=label_id,
                expected_current_id=expected_current_id,
                actor_user_id=actor_user_id,
                actor_username=actor_username,
                notes=notes,
            )
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                created = self._assign(
                    cursor,
                    project_id=project_id,
                    observation_id=observation_id,
                    label_id=label_id,
                    expected_current_id=expected_current_id,
                    actor_user_id=actor_user_id,
                    actor_username=actor_username,
                    notes=notes,
                )
            connection.commit()
        return created

    def _assign(
        self,
        cursor,
        *,
        project_id: str,
        observation_id: str,
        label_id: str,
        expected_current_id: str | None,
        actor_user_id: str | None,
        actor_username: str,
        notes: str | None,
    ) -> dict[str, Any]:
        self._require_observation(
            cursor, observation_id=observation_id, project_id=project_id, lock=True
        )
        cursor.execute(
            f"""SELECT id
                    FROM {self.repository.schema}.classification_labels
                    WHERE id = %s AND project_id = %s AND deprecated_at IS NULL
                    FOR SHARE""",
            (label_id, project_id),
        )
        if cursor.fetchone() is None:
            raise KeyError(label_id)
        cursor.execute(
            f"""SELECT id
                    FROM {self.repository.schema}.roi_label_annotations
                    WHERE project_id = %s
                      AND versioned_observation_id = %s
                      AND is_current
                    FOR UPDATE""",
            (project_id, observation_id),
        )
        current = cursor.fetchone()
        current_id = None if current is None else str(current["id"])
        if current_id != (
            None if expected_current_id is None else str(expected_current_id)
        ):
            raise ObservationAnnotationConflict(
                "The current observation annotation changed."
            )
        if current is not None:
            cursor.execute(
                f"UPDATE {self.repository.schema}.roi_label_annotations "
                "SET is_current = false WHERE id = %s",
                (current["id"],),
            )
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.roi_label_annotations
                    (project_id, versioned_observation_id, label_id, actor_user_id,
                     actor_username, parent_annotation_id, notes)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING *""",
            (
                project_id,
                observation_id,
                label_id,
                actor_user_id,
                actor_username,
                None if current is None else current["id"],
                notes,
            ),
        )
        return cursor.fetchone()

    def clear(
        self,
        *,
        project_id: str,
        observation_id: str,
        expected_current_id: str | None,
        cursor=None,
    ) -> bool:
        """Remove the current label assertion only under the captured CAS value."""
        if cursor is not None:
            return self._clear(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                expected_current_id=expected_current_id,
            )
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                changed = self._clear(
                    cursor,
                    project_id=project_id,
                    observation_id=observation_id,
                    expected_current_id=expected_current_id,
                )
            connection.commit()
        return changed

    def _clear(
        self,
        cursor,
        *,
        project_id: str,
        observation_id: str,
        expected_current_id: str | None,
    ) -> bool:
        self._require_observation(
            cursor, observation_id=observation_id, project_id=project_id, lock=True
        )
        cursor.execute(
            f"""SELECT id FROM {self.repository.schema}.roi_label_annotations
                    WHERE project_id=%s AND versioned_observation_id=%s AND is_current
                    FOR UPDATE""",
            (project_id, observation_id),
        )
        current = cursor.fetchone()
        current_id = None if current is None else str(current["id"])
        if current_id != (
            None if expected_current_id is None else str(expected_current_id)
        ):
            raise ObservationAnnotationConflict(
                "The current observation annotation changed."
            )
        if current is None:
            return False
        cursor.execute(
            f"UPDATE {self.repository.schema}.roi_label_annotations SET is_current=false WHERE id=%s",
            (current["id"],),
        )
        return True

    def _require_observation(
        self, cursor, *, observation_id: str, project_id: str, lock: bool = False
    ) -> None:
        locking = "FOR NO KEY UPDATE" if lock else ""
        cursor.execute(
            f"""SELECT id
            FROM {self.repository.schema}.versioned_refined_rois rois
            WHERE id = %s AND project_id = %s AND {visible_observation_sql(self.repository.schema)}
            {locking}""",
            (observation_id, project_id),
        )
        if cursor.fetchone() is None:
            raise KeyError(observation_id)
