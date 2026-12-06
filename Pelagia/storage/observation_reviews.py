"""Append-only current Review decisions for immutable observations."""

from __future__ import annotations
from typing import Any
from .postgres import PostgresRepository
from .observation_visibility import visible_observation_sql


class ObservationReviewConflict(ValueError):
    """The review assertion captured by a frozen selection is stale."""


class ObservationReviewRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def get(
        self, *, project_id: str, review_id: str | None, cursor=None
    ) -> dict[str, Any] | None:
        if review_id is None:
            return None
        if cursor is not None:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.observation_review_assertions
                WHERE id=%s AND project_id=%s""",
                (review_id, project_id),
            )
            return cursor.fetchone()
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.observation_review_assertions
                WHERE id=%s AND project_id=%s""",
                (review_id, project_id),
            )
            return cursor.fetchone()

    def assign(
        self,
        *,
        project_id: str,
        observation_id: str,
        status: str,
        expected_current_id: str | None,
        actor_user_id: str | None,
        actor_username: str,
        cursor=None,
    ) -> dict[str, Any]:
        if status not in {"verified", "rejected", "needs_review"}:
            raise ValueError("Unknown Review state.")
        if cursor is not None:
            return self._assign(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                status=status,
                expected_current_id=expected_current_id,
                actor_user_id=actor_user_id,
                actor_username=actor_username,
            )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            row = self._assign(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                status=status,
                expected_current_id=expected_current_id,
                actor_user_id=actor_user_id,
                actor_username=actor_username,
            )
            connection.commit()
            return row

    def _assign(
        self,
        cursor,
        *,
        project_id: str,
        observation_id: str,
        status: str,
        expected_current_id: str | None,
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.versioned_refined_rois rois WHERE id=%s AND project_id=%s AND {visible_observation_sql(self.repository.schema)} FOR NO KEY UPDATE",
            (observation_id, project_id),
        )
        if cursor.fetchone() is None:
            raise KeyError(observation_id)
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.observation_review_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current FOR UPDATE",
            (project_id, observation_id),
        )
        current = cursor.fetchone()
        current_id = None if current is None else str(current["id"])
        if current_id != (
            None if expected_current_id is None else str(expected_current_id)
        ):
            raise ObservationReviewConflict("The current observation review changed.")
        if current is not None:
            cursor.execute(
                f"UPDATE {self.repository.schema}.observation_review_assertions SET is_current=false WHERE id=%s",
                (current["id"],),
            )
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.observation_review_assertions
              (project_id,versioned_observation_id,actor_user_id,actor_username,status,parent_review_id)
              VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
            (
                project_id,
                observation_id,
                actor_user_id,
                actor_username,
                status,
                None if current is None else current["id"],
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
        if cursor is not None:
            return self._clear(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                expected_current_id=expected_current_id,
            )
        with self.repository.connect() as connection, connection.cursor() as cursor:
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
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.versioned_refined_rois rois WHERE id=%s AND project_id=%s AND {visible_observation_sql(self.repository.schema)} FOR NO KEY UPDATE",
            (observation_id, project_id),
        )
        if cursor.fetchone() is None:
            raise KeyError(observation_id)
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.observation_review_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current FOR UPDATE",
            (project_id, observation_id),
        )
        current = cursor.fetchone()
        current_id = None if current is None else str(current["id"])
        if current_id != (
            None if expected_current_id is None else str(expected_current_id)
        ):
            raise ObservationReviewConflict("The current observation review changed.")
        if current is None:
            return False
        cursor.execute(
            f"UPDATE {self.repository.schema}.observation_review_assertions SET is_current=false WHERE id=%s",
            (current["id"],),
        )
        return True
