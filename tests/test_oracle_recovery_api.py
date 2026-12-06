"""Recovery permissions, lifecycle, and selection boundaries in isolated PostgreSQL."""
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import JobStatus, PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.storage.oracle_job_recovery import OracleJobRecoveryRepository
from Pelagia.storage.postgres import ProjectAssetsFinalized
from test_postgres import postgres_repo  # noqa: F401


def _client(repository):
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)

    @app.exception_handler(ProjectAssetsFinalized)
    def finalized(_request: Request, exc: ProjectAssetsFinalized):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    return TestClient(app)


def _auth(repository, project_id, role):
    user = repository.create_user(f"recovery-{role}-{uuid4()}", password="test-password")
    repository.add_project_member(str(user["id"]), str(project_id), role=role)
    session = repository.create_session(str(user["id"]), str(project_id))
    return {"Authorization": f"Bearer {session['token']}"}


def _job(repository, project_id, status=JobStatus.DEAD_LETTERED, *, waiting=False, archived=False):
    row = repository.create_job(PipelineStage.CLASSIFY, project_id=str(project_id), status=status)
    with repository.connect() as connection:
        connection.execute(
            f"""UPDATE {repository.schema}.processing_jobs
            SET error_message='Oracle Builder request failed: connection refused',
                failure_category='dependency_unavailable:oracle_builder',
                attempt_count=%s, control_reason=%s,
                archived_at=CASE WHEN %s THEN NOW() ELSE NULL END
            WHERE id=%s""",
            (0 if waiting else 3, "dependency_wait:oracle_builder" if waiting else None, archived, row["id"]),
        )
        connection.commit()
    return str(row["id"])


def test_oracle_bulk_recovery_is_project_scoped_authorized_and_idempotent(postgres_repo):
    project = postgres_repo.create_project(f"recovery-api-{uuid4()}")
    other = postgres_repo.create_project(f"recovery-other-{uuid4()}")
    project_id = str(project["id"])
    failed = _job(postgres_repo, project_id)
    waiting = _job(postgres_repo, project_id, JobStatus.QUEUED, waiting=True)
    excluded = [
        _job(postgres_repo, project_id, JobStatus.PAUSED),
        _job(postgres_repo, project_id, JobStatus.CANCELLED),
        _job(postgres_repo, project_id, archived=True),
        _job(postgres_repo, str(other["id"])),
    ]
    before = {job_id: postgres_repo.get_job(job_id) for job_id in excluded}
    viewer, editor = (_auth(postgres_repo, project_id, role) for role in ("viewer", "editor"))
    client = _client(postgres_repo)
    path = f"/v2/projects/{project_id}/oracle-builder/recovery"
    summary = client.get(path, headers=viewer)
    assert summary.status_code == 200
    assert summary.json()["total_recoverable"] == 2
    assert client.post(path, headers=viewer).status_code == 403
    assert client.get(f"/v2/projects/{other['id']}/oracle-builder/recovery", headers=editor).status_code == 403
    assert client.post(f"/v2/projects/{other['id']}/oracle-builder/recovery", headers=editor).status_code == 403
    response = client.post(path, headers=editor)
    assert response.status_code == 200, response.text
    assert response.json()["retried"] == 2
    assert client.post(path, headers=editor).json()["retried"] == 0
    for job_id in (failed, waiting):
        row = postgres_repo.get_job(job_id)
        assert row["status"] == "queued" and row["attempt_count"] == 0
        assert row["control_reason"] is None and row["error_message"] is None
    assert {job_id: postgres_repo.get_job(job_id) for job_id in excluded} == before


def test_finalized_projects_block_manual_and_automatic_oracle_recovery(postgres_repo):
    project = postgres_repo.create_project(f"recovery-finalized-{uuid4()}")
    project_id = str(project["id"])
    waiting = _job(postgres_repo, project_id, JobStatus.QUEUED, waiting=True)
    headers = _auth(postgres_repo, project_id, "editor")
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.project_asset_lifecycle SET state='finalized' WHERE project_id=%s", (project_id,))
        connection.commit()
    client = _client(postgres_repo)
    path = f"/v2/projects/{project_id}/oracle-builder/recovery"
    assert client.get(path, headers=headers).json()["processing_open"] is False
    assert client.post(path, headers=headers).status_code == 409
    assert OracleJobRecoveryRepository(postgres_repo).release_waiting_jobs() == 0
    assert postgres_repo.get_job(waiting)["control_reason"] == "dependency_wait:oracle_builder"


def test_pending_pause_wins_over_oracle_hold(postgres_repo):
    project = postgres_repo.create_project(f"recovery-pause-{uuid4()}")
    job = postgres_repo.create_job(PipelineStage.CLASSIFY, project_id=str(project["id"]))
    claim = postgres_repo.claim_jobs("recovery-worker", stages=[PipelineStage.CLASSIFY])[0]
    postgres_repo.pause_jobs(project_id=str(project["id"]), job_ids=[str(job["id"])], reason="curator")
    result = OracleJobRecoveryRepository(postgres_repo).hold_claim(
        str(job["id"]), worker_id="recovery-worker", lease_token=str(claim["lease_token"]), error_message="connection refused",
    )
    assert result is None
    assert postgres_repo.get_job(str(job["id"]))["control_reason"].startswith("pause_requested:")
