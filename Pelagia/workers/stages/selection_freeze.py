"""Freeze a Review population in one SQL membership snapshot transaction."""
from __future__ import annotations
from ...services.context import AppContext
from ...storage.scientific_selections import (
    ScientificSelectionCancelled,
    ScientificSelectionRepository,
)


def _owner_can_read(cursor, schema: str, *, project_id, owner_user_id) -> bool:
    """Match API read authorization and lock the identities used to decide it."""
    if owner_user_id is None:
        return True
    cursor.execute(
        f"""SELECT actor.is_admin, membership.role
        FROM {schema}.users actor
        JOIN {schema}.projects project ON project.id=%s AND project.is_active
        LEFT JOIN {schema}.project_memberships membership
          ON membership.user_id=actor.id AND membership.project_id=project.id
        WHERE actor.id=%s AND actor.is_active
          AND (actor.is_admin OR membership.role IN ('viewer','editor','manager','admin'))
        FOR SHARE OF actor, project""",
        (project_id, owner_user_id),
    )
    authorization = cursor.fetchone()
    if authorization is None:
        return False
    if authorization["is_admin"]:
        return True
    cursor.execute(
        f"""SELECT 1 FROM {schema}.project_memberships
        WHERE project_id=%s AND user_id=%s
          AND role IN ('viewer','editor','manager','admin') FOR SHARE""",
        (project_id, owner_user_id),
    )
    return cursor.fetchone() is not None


def handle(job: dict, context: AppContext) -> dict:
    if context.repository is None:
        raise RuntimeError("Selection freeze requires PostgreSQL")
    request_id = str((job.get("payload") or {})["selection_freeze_request_id"])
    repository = context.repository
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT request.*
            FROM {repository.schema}.scientific_selection_freeze_requests request
            WHERE request.id = %s AND request.project_id = %s
            FOR UPDATE OF request""",
            (request_id, job["project_id"]),
        )
        request = cursor.fetchone()
        if request is not None and request["status"] not in {"completed", "cancelled"}:
            if not _owner_can_read(
                cursor, repository.schema, project_id=request["project_id"],
                owner_user_id=request["owner_user_id"],
            ):
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET status='cancelled', error='Selection owner authorization was revoked.',
                        completed_at=now(), backend_pid=NULL, backend_started_at=NULL,
                        backend_application_name=NULL
                    WHERE id=%s RETURNING *""", (request_id,),
                )
                request = cursor.fetchone()
            else:
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET status='running', error=NULL
                    WHERE id=%s AND status IN ('queued','running','failed') RETURNING *""",
                    (request_id,),
                )
                request = cursor.fetchone()
        connection.commit()
    if request is None:
        raise KeyError(request_id)
    if request["status"] == "completed":
        return {"selection_freeze_request_id": request_id, "selection_id": request["selection_id"]}
    if request["status"] == "cancelled":
        return {"selection_freeze_request_id": request_id, "status": "cancelled"}
    body = dict(request["request"])
    registered_backend: dict[str, object] = {}
    backend_application_name = f"pelagia-freeze:{request_id}"

    def register_backend(pid, backend_started_at) -> None:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {repository.schema}.scientific_selection_freeze_requests
                WHERE id=%s AND project_id=%s AND status='running' AND job_id=%s
                FOR UPDATE""",
                (request_id, job["project_id"], job["id"]),
            )
            live_request = cursor.fetchone()
            authorized = live_request is not None and _owner_can_read(
                cursor, repository.schema, project_id=job["project_id"],
                owner_user_id=live_request["owner_user_id"],
            )
            if authorized:
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET backend_pid=%s, backend_started_at=%s,
                        backend_application_name=%s
                    WHERE id=%s RETURNING id""",
                    (pid, backend_started_at, backend_application_name, request_id),
                )
                registered = cursor.fetchone()
            else:
                registered = None
                if live_request is not None:
                    cursor.execute(
                        f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                        SET status='cancelled', error='Selection owner authorization was revoked.',
                            completed_at=now(), backend_pid=NULL, backend_started_at=NULL,
                            backend_application_name=NULL
                        WHERE id=%s""",
                        (request_id,),
                    )
            connection.commit()
        if registered is None:
            raise ScientificSelectionCancelled("Selection freeze was cancelled or authorization was revoked.")
        registered_backend.update(
            pid=pid, backend_started_at=backend_started_at,
            application_name=backend_application_name,
        )

    def publish_request(cursor, selection) -> None:
        cursor.execute(
            f"""SELECT * FROM {repository.schema}.scientific_selection_freeze_requests
            WHERE id=%s AND project_id=%s AND status='running' AND job_id=%s
              AND backend_pid=pg_backend_pid()
              AND backend_application_name=current_setting('application_name')
            FOR UPDATE""",
            (request_id, job["project_id"], job["id"]),
        )
        live_request = cursor.fetchone()
        if live_request is None or not _owner_can_read(
            cursor, repository.schema, project_id=job["project_id"],
            owner_user_id=None if live_request is None else live_request["owner_user_id"],
        ):
            raise ScientificSelectionCancelled(
                "Selection freeze was cancelled or authorization was revoked before publication."
            )
        cursor.execute(
            f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
            SET status='completed', selection_id=%s, completed_at=now(),
                backend_pid=NULL, backend_started_at=NULL,
                backend_application_name=NULL
            WHERE id=%s RETURNING id""",
            (selection["id"], request_id),
        )
        if cursor.fetchone() is None:
            raise ScientificSelectionCancelled(
                "Selection freeze was cancelled or authorization was revoked before publication."
            )
    try:
        selection = ScientificSelectionRepository(repository).freeze_observations(
            project_id=str(job["project_id"]), owner_user_id=request["owner_user_id"],
            request_id=request["request_id"],
            scope={key:value for key,value in body.items() if key not in {"observation_ids","exclude_ids"}},
            observation_ids=body.get("observation_ids"), exclude_ids=body.get("exclude_ids"),
            interactive=False, on_backend_registered=register_backend,
            before_commit=publish_request,
            backend_application_name=backend_application_name,
        )
        return {"selection_freeze_request_id": request_id, "selection_id": selection["id"], "member_count": selection["member_count"]}
    except ScientificSelectionCancelled:
        if registered_backend:
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET status='cancelled', error=coalesce(error, 'Selection freeze cancelled.'),
                        completed_at=coalesce(completed_at, now()),
                        backend_pid=NULL, backend_started_at=NULL,
                        backend_application_name=NULL
                    WHERE id=%s AND project_id=%s AND status='running'
                      AND backend_pid=%s AND backend_started_at=%s
                      AND backend_application_name=%s""",
                    (request_id, job["project_id"], registered_backend["pid"],
                     registered_backend["backend_started_at"],
                     registered_backend["application_name"]),
                )
                connection.commit()
        return {"selection_freeze_request_id": request_id, "status": "cancelled_or_superseded"}
    except Exception as exc:
        with repository.connect() as connection, connection.cursor() as cursor:
            if registered_backend:
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET status='failed', error=%s, completed_at=now(),
                        backend_pid=NULL, backend_started_at=NULL,
                        backend_application_name=NULL
                    WHERE id=%s AND project_id=%s AND status='running'
                      AND backend_pid=%s AND backend_started_at=%s
                      AND backend_application_name=%s""",
                    (str(exc)[:2000], request_id, job["project_id"],
                     registered_backend["pid"], registered_backend["backend_started_at"],
                     registered_backend["application_name"]),
                )
            else:
                cursor.execute(
                    f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
                    SET status='failed', error=%s, completed_at=now()
                    WHERE id=%s AND project_id=%s AND status='running'
                      AND backend_pid IS NULL""",
                    (str(exc)[:2000], request_id, job["project_id"]),
                )
            failed = cursor.rowcount
            connection.commit()
        if not failed:
            return {"selection_freeze_request_id": request_id, "status": "cancelled"}
        raise
