from __future__ import annotations

from types import SimpleNamespace

from Pelagia.config import CoreConfig
from Pelagia.domain import PipelineStage
from Pelagia.processing.oracle_client import OracleUnavailableError
from Pelagia.services.context import AppContext
from Pelagia.services.oracle_job_recovery import OracleJobRecoveryWatcher
from Pelagia.workers.registry import HandlerRegistry
from Pelagia.workers.worker import Worker


class _WorkerRepository:
    def __init__(self, *, waiting: bool = False) -> None:
        self.waiting = waiting
        self.claimed_jobs: list[dict] = []
        self.holds: list[dict] = []
        self.failures: list[dict] = []
        self.completed: list[str] = []

    def get_worker_session(self, worker_id):
        return None

    def touch_worker(self, worker_id, **kwargs):
        return {"worker_id": worker_id, **kwargs}

    def claim_jobs(self, worker_id, stages=None):
        return list(self.claimed_jobs)

    def get_job_control(self, job_id, **kwargs):
        return {"id": job_id, "status": "leased", "control_reason": None}

    def heartbeat(self, worker_id, job_id, **kwargs):
        return {"id": job_id, "status": "leased"}

    def has_oracle_dependency_waits(self):
        return self.waiting

    def hold_job_for_oracle_dependency(self, job_id, **kwargs):
        self.waiting = True
        self.holds.append({"job_id": job_id, **kwargs})
        return {"id": job_id, "status": "queued"}

    def record_failure(self, job_id, error_message, **kwargs):
        self.failures.append({"job_id": job_id, "error_message": error_message, **kwargs})
        return {"id": job_id}

    def complete_job(self, job_id, **kwargs):
        self.completed.append(job_id)
        return {"id": job_id, "status": "succeeded"}

    def get_project(self, project_id):
        return {"id": project_id, "kvstore_root_path": None}


def _ml_job(job_id: str) -> dict:
    return {
        "id": job_id,
        "project_id": None,
        "stage": PipelineStage.CLASSIFY.value,
        "lease_token": "11111111-1111-1111-1111-111111111111",
        "payload": {
            "kind": "preset_ml_evidence",
            "registered_preset_recipe": {
                "preset": {"settings": {"ml_evidence": {"enabled": True}}},
            },
        },
    }


def _worker(repository: _WorkerRepository, handler) -> Worker:
    registry = HandlerRegistry()
    registry.register(PipelineStage.SEGMENT, handler)
    registry.register(PipelineStage.CLASSIFY, handler)
    return Worker(
        AppContext(config=CoreConfig(), repository=repository),
        registry,
        worker_id="oracle-recovery-test",
    )


def test_worker_holds_oracle_outage_without_using_normal_failure_path():
    repository = _WorkerRepository()
    repository.claimed_jobs = [_ml_job("job-1")]

    def unavailable(job, context):
        raise OracleUnavailableError("Oracle Builder request failed: connection refused")

    assert _worker(repository, unavailable).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    assert [row["job_id"] for row in repository.holds] == ["job-1"]
    assert repository.failures == []
    assert repository.completed == []


def test_known_outage_holds_later_ml_job_before_handler_work():
    repository = _WorkerRepository(waiting=True)
    repository.claimed_jobs = [_ml_job("job-2")]
    calls: list[str] = []

    assert _worker(repository, lambda job, context: calls.append(job["id"])).run_once(
        stages=[PipelineStage.CLASSIFY]
    ) == 1
    assert calls == []
    assert [row["job_id"] for row in repository.holds] == ["job-2"]


def test_known_oracle_outage_does_not_block_cpu_recipe_with_downstream_evidence():
    repository = _WorkerRepository(waiting=True)
    job = _ml_job("cpu-job")
    job["stage"] = PipelineStage.SEGMENT.value
    job["payload"].pop("kind")
    repository.claimed_jobs = [job]
    calls = []
    def cpu_handler(job, context):
        calls.append(job["id"])
        return {"frame_count": 1, "ml_evidence": {"status": "pending"}}
    assert _worker(repository, cpu_handler).run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert calls == ["cpu-job"]
    assert repository.completed == ["cpu-job"]
    assert repository.holds == []


class _WatcherStorage:
    def __init__(self, *, waiting: bool) -> None:
        self.waiting = waiting
        self.releases = 0

    def has_waiting_jobs(self):
        return self.waiting

    def release_waiting_jobs(self):
        self.releases += 1
        return 3


class _HealthClient:
    def __init__(self, status: str) -> None:
        self.status = status
        self.calls = 0

    def health(self):
        self.calls += 1
        return {"status": self.status}


def _watcher(*, waiting: bool, status: str):
    client = _HealthClient(status)
    watcher = OracleJobRecoveryWatcher(
        object(),
        oracle_config=SimpleNamespace(enabled=True),
        client=client,
    )
    watcher.storage = _WatcherStorage(waiting=waiting)
    return watcher, client


def test_watcher_does_not_probe_without_dependency_waits():
    watcher, client = _watcher(waiting=False, status="ready")
    assert watcher.poll_once() == 0
    assert client.calls == 0


def test_watcher_releases_only_after_json_readiness_is_ready():
    unavailable, unavailable_client = _watcher(waiting=True, status="unavailable")
    ready, ready_client = _watcher(waiting=True, status="ready")

    assert unavailable.poll_once() == 0
    assert unavailable.storage.releases == 0
    assert unavailable_client.calls == 1
    assert ready.poll_once() == 3
    assert ready.storage.releases == 1
    assert ready_client.calls == 1


def test_cpu_capacity_wait_releases_claim_without_failure(monkeypatch):
    from Pelagia.services.preset_ml_capacity import PresetMlCapacityWait
    import Pelagia.storage.preset_ml_capacity as capacity_module
    repository = _WorkerRepository()
    job = _ml_job('capacity-cpu')
    job['stage'] = PipelineStage.SEGMENT.value
    job['payload'].pop('kind')
    repository.claimed_jobs = [job]
    held = []
    monkeypatch.setattr(capacity_module, 'PresetMlCapacityRepository', lambda _: SimpleNamespace(
        hold_claim=lambda *args, **kwargs: held.append((args, kwargs)) or {'status': 'queued'}))

    def capacity_reached(job, context):
        raise PresetMlCapacityWait('project', 12000, 10000)

    assert _worker(repository, capacity_reached).run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert len(held) == 1
    assert held[0][1]['lease_token'] == job['lease_token']
    assert held[0][1]['pending_observations'] == 12000
    assert repository.failures == [] and repository.completed == []


def test_ml_publication_fence_acknowledges_pause_without_failure(monkeypatch):
    from Pelagia.storage.postgres import RefinementPublicationLeaseLost
    repository = _WorkerRepository()
    repository.claimed_jobs = [_ml_job('pause-during-publication')]
    paused = []
    control = {'reason': None}
    monkeypatch.setattr(repository, 'get_job_control', lambda *args, **kwargs: {
        'id': args[0], 'status': 'leased', 'control_reason': control['reason'],
    })
    monkeypatch.setattr(repository, 'finalize_paused_job',
        lambda *args, **kwargs: paused.append(args[0]) or {'status': 'paused'}, raising=False)

    def publication_race(job, context):
        control['reason'] = 'pause_requested:operator'
        raise RefinementPublicationLeaseLost('Publication rejected after pause request')

    assert _worker(repository, publication_race).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    assert paused == ['pause-during-publication']
    assert repository.failures == [] and repository.completed == []
