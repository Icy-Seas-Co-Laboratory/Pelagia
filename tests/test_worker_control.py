from __future__ import annotations

from datetime import UTC, datetime
from threading import Event, Thread

import pytest

from Pelagia.config import CoreConfig
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.worker_control import (
    WorkerControlDisabled,
    WorkerControlError,
    WorkerControlService,
)
from Pelagia.storage.worker_control import WorkerControlStore
from test_postgres import postgres_repo


class FakeRepository:
    schema = "worker_control_test"

    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.shutdown_calls: list[tuple[str, str | None]] = []

    def list_worker_sessions(self, **_kwargs):
        return list(self.sessions.values())

    def get_worker_session(self, worker_id):
        return self.sessions.get(worker_id)

    def touch_worker(self, worker_id, **values):
        previous = self.sessions.get(worker_id, {})
        shutdown = values.get("shutdown_requested")
        row = {
            **previous,
            "worker_id": worker_id,
            "last_heartbeat": datetime.now(UTC),
            **values,
            "shutdown_requested": previous.get("shutdown_requested", False) if shutdown is None else shutdown,
        }
        self.sessions[worker_id] = row
        return row

    def request_worker_shutdown(self, worker_id, reason=None, actor_id=None):
        self.shutdown_calls.append((worker_id, reason))
        row = self.sessions.get(worker_id)
        if row is None:
            return None
        row = {
            **row,
            "status": "draining" if row.get("status") != "stopped" else "stopped",
            "shutdown_requested": True,
            "metadata": {
                **(row.get("metadata") or {}),
                "shutdown_reason": reason,
                "shutdown_actor_id": actor_id,
            },
        }
        self.sessions[worker_id] = row
        return row


def make_service(tmp_path, *, enabled=True, worker_limit=16, ml_limit=1):
    config = CoreConfig()
    config.database.schema_name = "worker_control_test"
    config.administration.state_directory = tmp_path
    config.administration.worker_control_enabled = enabled
    config.administration.worker_limit = worker_limit
    config.administration.ml_worker_limit = ml_limit
    repository = FakeRepository()
    context = AppContext(config=config, repository=repository)
    return WorkerControlService(context), repository


def test_worker_store_serializes_capacity_and_request_replay(tmp_path):
    first = WorkerControlStore(tmp_path / "state")
    second = WorkerControlStore(tmp_path / "state")
    results = []
    errors = []

    def reserve(store, request_id):
        try:
            results.append(
                store.reserve(profile="ml", request_id=request_id, profile_limit=1, total_limit=1)
            )
        except ValueError as exc:
            errors.append(str(exc))

    threads = [
        Thread(target=reserve, args=(first, "request-1")),
        Thread(target=reserve, args=(second, "request-2")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 1
    assert len(errors) == 1
    row, created = first.reserve(
        profile="ml", request_id=results[0][0]["request_id"], profile_limit=1, total_limit=1,
    )
    assert created is False
    assert row["worker_id"] == results[0][0]["worker_id"]


def test_worker_start_is_opt_in(tmp_path):
    service, _repository = make_service(tmp_path, enabled=False)

    with pytest.raises(WorkerControlDisabled):
        service.start(profile="cpu", request_id="request-1")


def test_existing_external_ml_worker_blocks_second_gpu_dispatcher(tmp_path):
    service, repository = make_service(tmp_path)
    repository.sessions["external-ml"] = {
        "worker_id": "external-ml",
        "status": "idle",
        "capabilities": ["classify", "segment"],
        "shutdown_requested": False,
        "last_heartbeat": datetime.now(UTC),
    }

    with pytest.raises(WorkerControlError, match="ml worker limit"):
        service.start(profile="ml", request_id="request-ml")


def test_managed_start_uses_fixed_argv_and_server_database_environment(tmp_path, monkeypatch):
    service, repository = make_service(tmp_path)
    service.context.config.database.dsn = "postgresql://secret@example.invalid/pelagia"
    finished = Event()
    captured = {}

    class FakeProcess:
        pid = 43210

        def wait(self):
            finished.wait(2)
            return 0

    def popen(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr("Pelagia.services.worker_control.subprocess.Popen", popen)
    monkeypatch.setattr(WorkerControlService, "_pid_start_token", staticmethod(lambda _pid: "birth-token"))

    worker = service.start(
        profile="cpu", request_id="request-cpu", actor_id="admin-1",
    )
    replay = service.start(
        profile="cpu", request_id="request-cpu", actor_id="admin-1",
    )
    finished.set()

    assert worker["worker_id"] == replay["worker_id"]
    assert worker["managed"] is True
    assert "postgresql://secret" not in " ".join(captured["command"])
    assert captured["env"]["PELAGIA_DATABASE_DSN"] == service.context.config.database.dsn
    assert captured["env"]["PELAGIA_DATABASE_SCHEMA"] == repository.schema
    assert captured["command"][:3] == [captured["command"][0], "-m", "Pelagia"]
    assert captured["command"][3:6] == ["worker_run", "--worker-id", worker["worker_id"]]
    assert "classify" not in captured["command"][-1].split(",")
    assert "interchange_create" not in captured["command"][-1].split(",")
    assert repository.sessions[worker["worker_id"]]["metadata"]["started_by"] == "admin-1"
    assert repository.sessions[worker["worker_id"]]["metadata"]["request_id"] == "request-cpu"


def test_desktop_runtime_rejection_terminates_unregistered_ui_worker(tmp_path, monkeypatch):
    service, _repository = make_service(tmp_path)
    captured = {}

    class FakeProcess:
        pid = 43211

        def terminate(self):
            captured["terminated"] = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            captured["killed"] = True

    class RejectingRuntime:
        def register_api_worker(self, **_kwargs):
            raise RuntimeError("draining")

    monkeypatch.setattr("Pelagia.services.worker_control.subprocess.Popen", lambda *_args, **_kwargs: FakeProcess())
    monkeypatch.setattr(WorkerControlService, "_pid_start_token", staticmethod(lambda _pid: "birth-token"))
    monkeypatch.setattr(WorkerControlService, "_desktop_runtime", lambda _self: RejectingRuntime())

    with pytest.raises(WorkerControlError, match="rejected worker admission"):
        service.start(profile="cpu", request_id="request-rejected")
    assert captured["terminated"] is True


def test_starting_placeholder_is_not_reported_online(tmp_path):
    service, repository = make_service(tmp_path)
    repository.sessions["managed-cpu-pending"] = {
        "worker_id": "managed-cpu-pending",
        "status": "starting",
        "capabilities": ["segment"],
        "last_heartbeat": datetime.now(UTC),
    }

    assert service._is_online(repository.sessions["managed-cpu-pending"]) is False
    repository.sessions["managed-cpu-pending"]["status"] = "idle"
    assert service._is_online(repository.sessions["managed-cpu-pending"]) is True


def test_fixed_cpu_profile_contains_only_claimable_database_stages(postgres_repo, tmp_path):
    config = postgres_repo.config
    config.administration.state_directory = tmp_path
    service = WorkerControlService(AppContext(config=config, repository=postgres_repo))
    stages = [PipelineStage(value) for value in service.profiles["cpu"]["stages"]]

    assert postgres_repo.claim_jobs("profile-validation", stages=stages) == []


def test_stop_is_cooperative_for_external_worker_and_idempotent(tmp_path):
    service, repository = make_service(tmp_path, enabled=False)
    repository.sessions["external-cpu"] = {
        "worker_id": "external-cpu",
        "status": "working",
        "capabilities": ["segment"],
        "leased_job_id": "job-1",
        "shutdown_requested": False,
        "last_heartbeat": datetime.now(UTC),
    }

    first = service.stop(
        worker_id="external-cpu", reason="maintenance", actor_id="admin-1",
    )
    second = service.stop(
        worker_id="external-cpu", reason="maintenance", actor_id="admin-1",
    )

    assert first["state"] == "draining"
    assert first["leased_job_id"] == "job-1"
    assert second["shutdown_requested"] is True
    assert repository.sessions["external-cpu"]["metadata"]["shutdown_actor_id"] == "admin-1"
    assert repository.shutdown_calls == [
        ("external-cpu", "maintenance"),
        ("external-cpu", "maintenance"),
    ]

