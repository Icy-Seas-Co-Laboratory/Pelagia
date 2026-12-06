"""Worker-owned execution of frozen-selection annotation and tag operations."""

from __future__ import annotations
from typing import Any

from ..storage.observation_annotations import (
    ObservationAnnotationConflict,
    ObservationAnnotationRepository,
)
from ..storage.observation_reviews import (
    ObservationReviewConflict,
    ObservationReviewRepository,
)
from ..storage.review_vocabularies import ReviewVocabularyRepository, VocabularyConflict
from ..storage.selection_operations import SelectionOperationRepository
from ..storage.review_collections import ReviewCollectionRepository


def execute_selection_operation(
    repository,
    *,
    project_id: str,
    operation_id: str,
    checkpoint=None,
    progress=None,
    batch_size: int = 100,
    after_mutation=None,
) -> dict[str, Any]:
    operations = SelectionOperationRepository(repository)
    operation = operations.begin(project_id=project_id, operation_id=operation_id)
    if operation["status"] in {"completed", "cancelled", "failed"}:
        return operation
    body = dict(operation["request"])
    kind = operation["kind"]
    annotations = ObservationAnnotationRepository(repository)
    tags = ReviewVocabularyRepository(repository)
    reviews = ObservationReviewRepository(repository)
    collections = ReviewCollectionRepository(repository)
    position = -1
    while True:
        rows = operations.members(
            project_id=project_id,
            operation_id=operation_id,
            after_position=position,
            limit=batch_size,
        )
        if not rows:
            break
        for member in rows:
            if checkpoint:
                checkpoint()
            if not operations.is_running(
                project_id=project_id, operation_id=operation_id
            ):
                return operations.get(project_id=project_id, operation_id=operation_id)
            if not operations.actor_can_continue(
                project_id=project_id, operation_id=operation_id
            ):
                return operations.cancel(
                    project_id=project_id, operation_id=operation_id
                )
            position = int(member["position"])
            result = "unchanged"
            detail: dict[str, Any] = {}
            # Labels are the common batch action.  Keep the assertion and its
            # durable operation checkpoint in one transaction, so a worker loss
            # cannot leave an applied label with no recoverable result row.
            if kind == "assign_label":
                with repository.connect() as connection, connection.cursor() as cursor:
                    try:
                        operations.assert_actor_can_continue_in_cursor(
                            cursor, project_id=project_id, operation_id=operation_id
                        )
                        expected = member.get("annotation_id")
                        created = annotations.assign(
                            project_id=project_id,
                            observation_id=str(member["observation_id"]),
                            label_id=str(body["label_id"]),
                            expected_current_id=None
                            if expected is None
                            else str(expected),
                            actor_user_id=None
                            if operation["created_by_user_id"] is None
                            else str(operation["created_by_user_id"]),
                            actor_username=operation["created_by_username"],
                            notes=body.get("notes"),
                            cursor=cursor,
                        )
                        result = "applied"
                        detail = {
                            "annotation_id": str(created["id"]),
                            "prior_label_id": (
                                member.get("annotation_snapshot") or {}
                            ).get("label_id"),
                        }
                        if after_mutation:
                            after_mutation()
                    except ObservationAnnotationConflict as exc:
                        result = "conflict"
                        detail = {"message": str(exc)}
                    except Exception:
                        # Let an injected/process failure roll back both mutation
                        # and checkpoint rather than misleading a retry.
                        connection.rollback()
                        raise
                    operations.record(
                        project_id=project_id,
                        operation_id=operation_id,
                        position=position,
                        observation_id=str(member["observation_id"]),
                        status=result,
                        detail=detail,
                        cursor=cursor,
                    )
                    connection.commit()
                if progress:
                    progress(position + 1)
                continue
            if kind == "set_review_status":
                with repository.connect() as connection, connection.cursor() as cursor:
                    try:
                        operations.assert_actor_can_continue_in_cursor(
                            cursor, project_id=project_id, operation_id=operation_id
                        )
                        expected_review = (
                            None
                            if member.get("review_id") is None
                            else str(member["review_id"])
                        )
                        prior_review = reviews.get(
                            project_id=project_id,
                            review_id=expected_review,
                            cursor=cursor,
                        )
                        if body["review_status"] == "unreviewed":
                            changed = reviews.clear(
                                project_id=project_id,
                                observation_id=str(member["observation_id"]),
                                expected_current_id=expected_review,
                                cursor=cursor,
                            )
                            result = "applied" if changed else "unchanged"
                            detail = {
                                "review_id": None,
                                "prior_review_id": expected_review,
                                "prior_status": None
                                if prior_review is None
                                else prior_review["status"],
                            }
                        else:
                            created_review = reviews.assign(
                                project_id=project_id,
                                observation_id=str(member["observation_id"]),
                                status=str(body["review_status"]),
                                expected_current_id=expected_review,
                                actor_user_id=None
                                if operation["created_by_user_id"] is None
                                else str(operation["created_by_user_id"]),
                                actor_username=operation["created_by_username"],
                                cursor=cursor,
                            )
                            result = "applied"
                            detail = {
                                "review_id": str(created_review["id"]),
                                "prior_review_id": expected_review,
                                "prior_status": None
                                if prior_review is None
                                else prior_review["status"],
                            }
                        if after_mutation:
                            after_mutation()
                    except ObservationReviewConflict as exc:
                        result = "conflict"
                        detail = {"message": str(exc)}
                    except Exception:
                        connection.rollback()
                        raise
                    operations.record(
                        project_id=project_id,
                        operation_id=operation_id,
                        position=position,
                        observation_id=str(member["observation_id"]),
                        status=result,
                        detail=detail,
                        cursor=cursor,
                    )
                    connection.commit()
                if progress:
                    progress(position + 1)
                continue
            if kind in {"add_tags", "remove_tags"}:
                with repository.connect() as connection, connection.cursor() as cursor:
                    try:
                        operations.assert_actor_can_continue_in_cursor(
                            cursor, project_id=project_id, operation_id=operation_id
                        )
                        changed, concepts = tags.apply_tags_in_cursor(
                            cursor,
                            project_id=project_id,
                            observation_id=str(member["observation_id"]),
                            concept_ids=body["concept_ids"],
                            action="add" if kind == "add_tags" else "remove",
                            actor_user_id=None
                            if operation["created_by_user_id"] is None
                            else str(operation["created_by_user_id"]),
                            actor_username=operation["created_by_username"],
                            operation_id=operation_id,
                            expected_current_ids=[
                                str(value)
                                for value in member.get("tag_assertion_ids", [])
                            ],
                        )
                        result = "applied" if changed else "unchanged"
                        cursor.execute(
                            f"SELECT id FROM {repository.schema}.observation_tag_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current ORDER BY id",
                            (project_id, str(member["observation_id"])),
                        )
                        detail = {
                            "concept_ids": concepts,
                            "resulting_tag_assertion_ids": [
                                str(row["id"]) for row in cursor.fetchall()
                            ],
                        }
                        if after_mutation:
                            after_mutation()
                    except VocabularyConflict as exc:
                        result = "conflict"
                        detail = {"message": str(exc)}
                    except Exception:
                        connection.rollback()
                        raise
                    operations.record(
                        project_id=project_id,
                        operation_id=operation_id,
                        position=position,
                        observation_id=str(member["observation_id"]),
                        status=result,
                        detail=detail,
                        cursor=cursor,
                    )
                    connection.commit()
                if progress:
                    progress(position + 1)
                continue
            if kind in {"collection_add", "collection_remove", "collection_copy", "collection_move"}:
                with repository.connect() as connection, connection.cursor() as cursor:
                    try:
                        operations.assert_actor_can_continue_in_cursor(cursor, project_id=project_id, operation_id=operation_id)
                        action = kind.removeprefix("collection_")
                        # Copy is intentionally the same explicit membership mutation as add.
                        changed = collections.apply_member_in_cursor(
                            cursor, project_id=project_id, collection_id=str(body["collection_id"]),
                            observation_id=str(member["observation_id"]), action="add" if action == "copy" else action,
                            source_collection_id=body.get("source_collection_id"),
                            actor_user_id=None if operation["created_by_user_id"] is None else str(operation["created_by_user_id"]),
                            actor_username=operation["created_by_username"],
                        )
                        result = "applied" if changed else "unchanged"
                        detail = {"collection_id": body["collection_id"], "action": action}
                        if after_mutation: after_mutation()
                    except (KeyError, ValueError) as exc:
                        result = "conflict"; detail = {"message": str(exc)}
                    except Exception:
                        connection.rollback(); raise
                    operations.record(project_id=project_id, operation_id=operation_id, position=position,
                        observation_id=str(member["observation_id"]), status=result, detail=detail, cursor=cursor)
                    connection.commit()
                if progress: progress(position + 1)
                continue
            if kind == "undo":
                source = operations.source_result(
                    project_id=project_id, operation_id=operation_id, position=position
                )
                source_operation = (
                    operations.get(
                        project_id=project_id,
                        operation_id=str(operation["source_operation_id"]),
                    )
                    if source
                    else None
                )
                source_kind = source_operation["kind"] if source_operation else ""
                if (
                    source
                    and source["status"] == "applied"
                    and source_kind
                    in {"assign_label", "set_review_status", "add_tags", "remove_tags"}
                ):
                    prior = dict(source.get("detail") or {})
                    with (
                        repository.connect() as connection,
                        connection.cursor() as cursor,
                    ):
                        try:
                            operations.assert_actor_can_continue_in_cursor(
                                cursor, project_id=project_id, operation_id=operation_id
                            )
                            if source_kind in {"add_tags", "remove_tags"}:
                                changed, _ = tags.apply_tags_in_cursor(
                                    cursor,
                                    project_id=project_id,
                                    observation_id=str(member["observation_id"]),
                                    concept_ids=prior.get("concept_ids", []),
                                    action="remove"
                                    if source_kind == "add_tags"
                                    else "add",
                                    actor_user_id=None
                                    if operation["created_by_user_id"] is None
                                    else str(operation["created_by_user_id"]),
                                    actor_username=operation["created_by_username"],
                                    operation_id=operation_id,
                                    expected_current_ids=prior.get(
                                        "resulting_tag_assertion_ids"
                                    ),
                                )
                                result = "undone" if changed else "unchanged"
                            elif source_kind == "assign_label":
                                if prior.get("prior_label_id"):
                                    annotations.assign(
                                        project_id=project_id,
                                        observation_id=str(member["observation_id"]),
                                        label_id=str(prior["prior_label_id"]),
                                        expected_current_id=prior.get("annotation_id"),
                                        actor_user_id=None
                                        if operation["created_by_user_id"] is None
                                        else str(operation["created_by_user_id"]),
                                        actor_username=operation["created_by_username"],
                                        notes="Undo batch annotation",
                                        cursor=cursor,
                                    )
                                    result = "undone"
                                else:
                                    result = (
                                        "undone"
                                        if annotations.clear(
                                            project_id=project_id,
                                            observation_id=str(
                                                member["observation_id"]
                                            ),
                                            expected_current_id=prior.get(
                                                "annotation_id"
                                            ),
                                            cursor=cursor,
                                        )
                                        else "unchanged"
                                    )
                            elif prior.get("prior_status") is None:
                                result = (
                                    "undone"
                                    if reviews.clear(
                                        project_id=project_id,
                                        observation_id=str(member["observation_id"]),
                                        expected_current_id=prior.get("review_id"),
                                        cursor=cursor,
                                    )
                                    else "unchanged"
                                )
                            else:
                                reviews.assign(
                                    project_id=project_id,
                                    observation_id=str(member["observation_id"]),
                                    status=str(prior["prior_status"]),
                                    expected_current_id=prior.get("review_id"),
                                    actor_user_id=None
                                    if operation["created_by_user_id"] is None
                                    else str(operation["created_by_user_id"]),
                                    actor_username=operation["created_by_username"],
                                    cursor=cursor,
                                )
                                result = "undone"
                            if after_mutation:
                                after_mutation()
                        except (
                            ObservationAnnotationConflict,
                            ObservationReviewConflict,
                            VocabularyConflict,
                        ) as exc:
                            result = "conflict"
                            detail = {"message": str(exc)}
                        except Exception:
                            connection.rollback()
                            raise
                        operations.record(
                            project_id=project_id,
                            operation_id=operation_id,
                            position=position,
                            observation_id=str(member["observation_id"]),
                            status=result,
                            detail=detail,
                            cursor=cursor,
                        )
                        connection.commit()
                    if progress:
                        progress(position + 1)
                    continue
                result = (
                    "unchanged"
                    if source is not None and source["status"] != "applied"
                    else "conflict"
                )
                detail = (
                    {}
                    if result == "unchanged"
                    else {
                        "message": (
                            "The source result is missing."
                            if source is None
                            else "The source operation cannot be safely undone."
                        )
                    }
                )
                with repository.connect() as connection, connection.cursor() as cursor:
                    operations.assert_actor_can_continue_in_cursor(
                        cursor, project_id=project_id, operation_id=operation_id
                    )
                    operations.record(
                        project_id=project_id,
                        operation_id=operation_id,
                        position=position,
                        observation_id=str(member["observation_id"]),
                        status=result,
                        detail=detail,
                        cursor=cursor,
                    )
                    connection.commit()
                if progress:
                    progress(position + 1)
                continue
            raise ValueError(f"Unsupported selection operation {kind!r}")
    return operations.finish(project_id=project_id, operation_id=operation_id)
