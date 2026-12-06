"""Aggregate high-water backpressure for CPU-to-ML handoffs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.preset_ml_capacity import (
    PresetMlCapacityService,
    PresetMlCapacityWait,
)
from Pelagia.storage.preset_ml_capacity import (
    CAPACITY_WAIT_REASON,
    PresetMlCapacityRepository,
)
from test_postgres import postgres_repo
from test_preset_ml_handoffs import _completed_cpu_handoff


def test_high_watermark_releases_cpu_claim_and_uses_aggregate_pending_counts(
    postgres_repo, tmp_path,
):
    environment, producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    capacity = PresetMlCapacityRepository(postgres_repo)
    pending = capacity.pending_observations(project_id=environment.project_id)
    assert pending == int(handoff["observation_count"]) > 0
    service = PresetMlCapacityService(SimpleNamespace(
        repository=postgres_repo,
        config=SimpleNamespace(oracle=SimpleNamespace(max_pending_observations=pending)),
    ))
    with pytest.raises(PresetMlCapacityWait) as raised:
        service.check(project_id=environment.project_id)
    assert raised.value.pending_observations == pending
    assert raised.value.high_watermark == pending

    retry = postgres_repo.create_job(
        PipelineStage.SEGMENT,
        project_id=environment.project_id,
        run_id=str(producer["run_id"]),
        asset_id=str(producer["asset_id"]),
        payload=dict(producer["payload"]),
        summary="capacity retry fixture",
        idempotency_key="preset-ml-capacity-fixture",
    )
    [claimed] = postgres_repo.claim_jobs(
        "preset-ml-capacity-test", stages=[PipelineStage.SEGMENT], limit=1,
    )
    assert str(claimed["id"]) == str(retry["id"])
    held = capacity.hold_claim(
        str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pending_observations=pending,
        high_watermark=pending,
    )
    assert held is not None
    assert held["status"] == "queued"
    assert held["control_reason"] == CAPACITY_WAIT_REASON
    assert held["attempt_count"] == 0
    assert capacity.pending_observations(project_id=environment.project_id) == pending

    postgres_repo.config.oracle.max_pending_observations = pending
    assert postgres_repo.claim_jobs(
        "capacity-blocked", stages=[PipelineStage.SEGMENT], limit=1,
    ) == []
    assert service.low_watermark == (pending * 80 + 99) // 100
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.preset_ml_handoffs "
            "SET status='cancelled' WHERE id=%s AND project_id=%s",
            (handoff["id"], environment.project_id),
        )
        connection.commit()
    assert capacity.pending_observations(project_id=environment.project_id) == 0
    assert service.check(project_id=environment.project_id) == 0
    [resumed] = postgres_repo.claim_jobs(
        "capacity-resumed", stages=[PipelineStage.SEGMENT], limit=1,
    )
    assert resumed["id"] == retry["id"]
    assert resumed["attempt_count"] == 1
    assert resumed["control_reason"] is None
