"""Cancellation and authorization fencing for durable Review selection freezes."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _worker
from test_review_vocabularies import _selection


def _client(repository, project, *, role="manager"):
    headers = _authorization(repository, project, role)
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app), headers


def test_running_freeze_cancel_targets_exact_postgres_backend(postgres_repo):
    project, _ = _selection(postgres_repo)
    client, viewer = _client(postgres_repo, project, role="viewer")
    queued = client.post("/v2/selections/observations/async", headers=viewer, json={
        "request_id": str(uuid4()), "population": "retained",
    })
    assert queued.status_code == 202, queued.text
    freeze = queued.json()
    backend_application_name = f"pelagia-freeze:{freeze['id']}"
    identity: Queue[tuple[int, object]] = Queue(maxsize=1)

    def hold_backend() -> str | None:
        with postgres_repo.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (backend_application_name,),
            )
            cursor.execute(
                """SELECT activity.pid, activity.backend_start
                FROM pg_stat_activity activity WHERE activity.pid=pg_backend_pid()"""
            )
            row = cursor.fetchone()
            identity.put((int(row["pid"]), row["backend_start"]))
            try:
                cursor.execute("SELECT pg_sleep(10)")
            except Exception as exc:  # cancelled by exact backend identity
                return getattr(exc, "sqlstate", None)
        return None

    with ThreadPoolExecutor(max_workers=1) as executor:
        sleeper = executor.submit(hold_backend)
        pid, backend_started_at = identity.get(timeout=2)
        with postgres_repo.connect() as connection:
            connection.execute(
                f"""UPDATE {postgres_repo.schema}.scientific_selection_freeze_requests
                SET status='running', backend_pid=%s, backend_started_at=%s,
                    backend_application_name=%s
                WHERE id=%s""",
                (pid, backend_started_at, backend_application_name, freeze["id"]),
            )
            connection.commit()
        cancelled = client.post(
            f"/v2/selections/observations/async/{freeze['id']}/cancel",
            headers=viewer,
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        assert sleeper.result(timeout=2) == "57014"

    with postgres_repo.connect() as connection:
        row = connection.execute(
            f"SELECT status, selection_id FROM {postgres_repo.schema}.scientific_selection_freeze_requests WHERE id=%s",
            (freeze["id"],),
        ).fetchone()
    assert row == {"status": "cancelled", "selection_id": None}


def test_freeze_worker_rechecks_revoked_owner_authorization(postgres_repo):
    project, _ = _selection(postgres_repo)
    client, manager = _client(postgres_repo, project)
    queued = client.post("/v2/selections/observations/async", headers=manager, json={
        "request_id": str(uuid4()), "population": "retained",
    })
    assert queued.status_code == 202, queued.text
    freeze = queued.json()
    token = manager["Authorization"].removeprefix("Bearer ")
    session = postgres_repo.get_session(token, touch=False)
    postgres_repo.remove_project_member(str(session["user_id"]), project)

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]) == 1
    with postgres_repo.connect() as connection:
        row = connection.execute(
            f"""SELECT status, selection_id, error
            FROM {postgres_repo.schema}.scientific_selection_freeze_requests WHERE id=%s""",
            (freeze["id"],),
        ).fetchone()
    assert row["status"] == "cancelled"
    assert row["selection_id"] is None
    assert "revoked" in row["error"].lower()


def test_global_admin_without_membership_can_freeze_and_batch_edit(postgres_repo):
    project, _ = _selection(postgres_repo)
    admin = postgres_repo.create_user(
        f"global-admin-{uuid4()}", password="test-password", is_admin=True,
    )
    session = postgres_repo.create_session(str(admin["id"]), project)
    headers = {"Authorization": f"Bearer {session['token']}"}
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=postgres_repo.config, repository=postgres_repo,
    )
    client = TestClient(app)
    queued = client.post(
        "/v2/selections/observations/async",
        headers=headers,
        json={"request_id": str(uuid4()), "population": "retained"},
    )
    assert queued.status_code == 202, queued.text
    assert _worker(postgres_repo).run_once(
        stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]
    ) == 1
    frozen = client.get(
        f"/v2/selections/observations/async/{queued.json()['id']}", headers=headers,
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "completed"
    label = postgres_repo.create_curation_label(
        project_id=project, name=f"admin-batch-{uuid4()}",
    )
    operation = client.post(
        "/v2/selection-operations",
        headers=headers,
        json={
            "request_id": str(uuid4()),
            "selection_id": frozen.json()["selection_id"],
            "kind": "assign_label",
            "label_id": str(label["id"]),
        },
    )
    assert operation.status_code == 202, operation.text
    assert _worker(postgres_repo).run_once(
        stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]
    ) == 1
    completed = client.get(
        f"/v2/selection-operations/{operation.json()['id']}", headers=headers,
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["applied_count"] == operation.json()["total_count"]


def test_inactive_global_admin_freeze_is_cancelled(postgres_repo):
    project, _ = _selection(postgres_repo)
    admin = postgres_repo.create_user(
        f"inactive-admin-{uuid4()}", password="test-password", is_admin=True,
    )
    session = postgres_repo.create_session(str(admin["id"]), project)
    headers = {"Authorization": f"Bearer {session['token']}"}
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=postgres_repo.config, repository=postgres_repo,
    )
    client = TestClient(app)
    queued = client.post(
        "/v2/selections/observations/async",
        headers=headers,
        json={"request_id": str(uuid4()), "population": "retained"},
    )
    assert queued.status_code == 202, queued.text
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.users SET is_active=false WHERE id=%s",
            (admin["id"],),
        )
        connection.commit()
    assert _worker(postgres_repo).run_once(
        stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]
    ) == 1
    with postgres_repo.connect() as connection:
        result = connection.execute(
            f"SELECT status, selection_id FROM {postgres_repo.schema}.scientific_selection_freeze_requests WHERE id=%s",
            (queued.json()["id"],),
        ).fetchone()
    assert result == {"status": "cancelled", "selection_id": None}
