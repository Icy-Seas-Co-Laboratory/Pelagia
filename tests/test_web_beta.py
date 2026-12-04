"""Opt-in Playwright smoke against real project auth, PostgreSQL and a worker."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Event

from fastapi import FastAPI
import pytest
import uvicorn

from Pelagia.api.routes import auth, collections, exports, health, jobs, system, v2
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture
from test_refinement_generations import _candidate, _worker


@pytest.mark.skipif(os.getenv("PELAGIA_TEST_WEB_BETA") != "1", reason="Opt-in browser smoke")
@pytest.mark.parametrize(
    ("scenario", "seed_refinement"),
    [
        pytest.param("onboard a projectless admin", False, id="onboarding"),
        pytest.param("register a source and review a completed refinement", True, id="refinement"),
    ],
)
def test_web_beta(postgres_repo, tmp_path, scenario, seed_refinement):
    repository = postgres_repo
    user = repository.create_user("beta-admin", password="fixture-password", is_admin=True)
    context = AppContext(config=repository.config, repository=repository)
    app = FastAPI()
    app.state.context = context
    for router in (auth.router, auth.projects_router, collections.router, system.router, exports.router, health.router, jobs.router, v2.router):
        app.include_router(router)

    env = dict(os.environ)
    env["PELAGIA_BETA_RESULTS"] = str(tmp_path / "playwright")
    env["PELAGIA_WEB_STATE_DIR"] = str(tmp_path / "web-state")
    env["PELAGIA_SERVER_DIRECTORY"] = json.dumps([
        {"name": "Local test", "url": "/api"},
        {"name": "Offline test", "url": "http://127.0.0.1:1"},
    ])
    worker = None
    if seed_refinement:
        from test_v2_source_registration import _source

        project_id, asset_id, _, _ = _candidate(repository)
        project = repository.get_project(str(project_id))
        assert project is not None
        repository.add_project_member(str(user["id"]), str(project_id), role="admin")
        viewer = repository.create_user("beta-viewer", password="fixture-password")
        repository.add_project_member(str(viewer["id"]), str(project_id), role="viewer")
        empty_project = repository.create_project("beta-empty")
        repository.add_project_member(str(user["id"]), str(empty_project["id"]), role="admin")
        repository.create_project("beta-unassigned")
        source = tmp_path / "import" / "sequence"
        _source(source)
        repository.config.file_browser.root_path_import_dir = source.parent
        env["PELAGIA_BETA_SOURCE_PATH"] = str(source)
        env["PELAGIA_BETA_PROJECT_KEY"] = project["project_key"]
        worker = _worker(repository)
        from Pelagia.services.refinement_runs import RefinementRunService
        from uuid import uuid4
        completed_run = RefinementRunService(repository).submit(project_id=project_id, request_id=uuid4(), asset_ids=[asset_id])
        worker.run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT])
        env['PELAGIA_BETA_COMPLETED_RUN_ID'] = str(completed_run)

    stop_worker = Event()

    def drain_refinement_queue():
        while not stop_worker.is_set():
            worker.run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT])
            stop_worker.wait(0.2)

    root = Path(__file__).resolve().parents[1]
    with socket.socket() as api_socket, ThreadPoolExecutor(max_workers=2) as executor:
        api_socket.bind(("127.0.0.1", 0))
        env["PELAGIA_BETA_API_URL"] = f"http://127.0.0.1:{api_socket.getsockname()[1]}"
        with socket.socket() as web_port:
            web_port.bind(("127.0.0.1", 0))
            env["PELAGIA_BETA_WEB_URL"] = f"http://127.0.0.1:{web_port.getsockname()[1]}"

        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        api_task = executor.submit(server.run, sockets=[api_socket])
        worker_task = executor.submit(drain_refinement_queue) if worker is not None else None
        try:
            subprocess.run(
                ["npm", "run", "test:beta", "-w", "@pelagia/web", "--", "--grep", scenario],
                cwd=root, env=env, check=True, timeout=120,
            )
        finally:
            stop_worker.set()
            server.should_exit = True
            api_task.result(timeout=10)
            if worker_task is not None:
                worker_task.result(timeout=10)
