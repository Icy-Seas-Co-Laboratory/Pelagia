"""Concurrency and identity regressions for the CPU-to-ML handoff ledger."""

from __future__ import annotations

from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.storage.preset_ml_evidence import PresetMlEvidenceRepository
from Pelagia.storage.preset_ml_handoffs import PresetMlHandoffRepository
from Pelagia.storage.postgres import RefinementPublicationLeaseLost
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_preset_ml_evidence import ARTIFACT, PIN, FakeOracle
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


class _OfflineOracle:
    def __getattr__(self, name):  # pragma: no cover - any access is the failure.
        raise AssertionError(f"CPU recipe unexpectedly accessed Oracle Builder: {name}")


def _completed_cpu_handoff(repository, tmp_path):
    environment, preset = _setup(repository, tmp_path)
    settings = _settings()
    settings["ml_evidence"] = {
        "enabled": True, "model_ref": ARTIFACT, "model_fingerprint_sha256": PIN,
    }
    revision = ProcessingPresetService(environment.context).add_revision(
        project_id=environment.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="ml-handoff-ledger-test",
    )
    job = queue_asset(
        environment.context, project_id=environment.project_id,
        asset=repository.get_asset(environment.asset_id, project_id=environment.project_id),
        snapshot=ProcessingPopulationService(repository)._preset_snapshot(
            environment.project_id, str(revision["id"]),
        ),
        request_id=str(uuid4()), actor={},
    )
    environment.context.oracle = _OfflineOracle()
    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-handoff-ledger-test",
    ).run_once(stages=[PipelineStage.SEGMENT]) == 1
    completed = repository.get_job(str(job["id"]), project_id=environment.project_id)
    handoff = PresetMlHandoffRepository(repository).completion_state(
        project_id=environment.project_id,
        handoff_id=completed["result"]["ml_evidence"]["handoff_id"],
    )
    return environment, completed, handoff


@pytest.mark.parametrize(("counts", "checkpoint_limit", "claims"), [
    ([0, 2100, 3200, 2892, 0], None, [[0, 2100, 3200, 2892, 0]]),
    ([0, 4100, 4092, 1, 0], None, [[0, 4100, 4092], [1, 0]]),
    ([0, 9000, 0, 7, 0], None, [[0, 9000], [0, 7, 0]]),
    ([0, 0, 0, 0, 0], None, [[0, 0, 0, 0, 0]]),
    ([0, 100, 0, 200, 0], 3, [[0, 100, 0], [200, 0]]),
])
def test_ml_claims_take_an_asset_prefix_budgeted_by_rois(
    postgres_repo, tmp_path, counts, checkpoint_limit, claims,
):
    environment, _producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    units_table = f"{postgres_repo.schema}.preset_ml_handoff_units"
    with postgres_repo.connect() as conn:
        rows = conn.execute(
            f"SELECT id FROM {units_table} WHERE handoff_id=%s ORDER BY created_at, id",
            (handoff["id"],),
        ).fetchall()
        for count, unit in zip(counts, rows, strict=True):
            conn.execute(f"UPDATE {units_table} SET observation_count=%s WHERE id=%s", (count, unit["id"]))
        conn.commit()
    [job] = postgres_repo.claim_jobs("ml-roi-budget", stages=[PipelineStage.CLASSIFY], limit=1)
    ledger = PresetMlHandoffRepository(postgres_repo)
    options = dict(
        project_id=environment.project_id, handoff_id=handoff["id"],
        consumer_job_id=job["id"], worker_id=job["worker_id"], lease_token=job["lease_token"],
        limit=checkpoint_limit, roi_limit=8192,
    )
    for expected in claims:
        leased = ledger.claim_units(**options)
        assert [unit["observation_count"] for unit in leased] == expected
        ledger.release_units(
            project_id=options["project_id"], handoff_id=options["handoff_id"],
            consumer_job_id=options["consumer_job_id"], worker_id=options["worker_id"],
            lease_token=options["lease_token"], unit_ids=[unit["id"] for unit in leased],
            error_detail="retry the claim",
        )
        retry = ledger.claim_units(**(options | {"limit": 1, "roi_limit": 1}))
        assert [(unit["id"], unit["claim_group_id"]) for unit in retry] == [
            (unit["id"], unit["claim_group_id"]) for unit in leased
        ]
        # Simulate durable completion here. Evidence publication is tested separately.
        with postgres_repo.connect() as conn:
            conn.execute(
                f"""UPDATE {units_table} SET status='complete', lease_token=NULL, completed_at=NOW()
                    WHERE id=ANY(%s) AND lease_token=%s""",
                ([unit["id"] for unit in leased], job["lease_token"]),
            )
            conn.commit()
    assert ledger.claim_units(**options) == []


def test_identical_request_reuses_one_scientific_handoff_and_child(postgres_repo, tmp_path):
    environment, producer, original = _completed_cpu_handoff(postgres_repo, tmp_path)
    request = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(producer["run_id"]), asset_id=str(producer["asset_id"]),
        payload=dict(producer["payload"]),
    )
    [claimed] = postgres_repo.claim_jobs(
        "ml-handoff-reuse", stages=[PipelineStage.SEGMENT], limit=1,
    )
    assert str(claimed["id"]) == str(request["id"])

    shared = PresetMlHandoffRepository(postgres_repo).open_handoff(
        project_id=environment.project_id, producer_job_id=str(producer["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pinned_target=original["pinned_target"],
    )

    assert str(shared["id"]) == str(original["id"])
    assert str(shared["consumer_job_id"]) == str(original["consumer_job_id"])
    with postgres_repo.connect() as connection:
        links = connection.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.preset_ml_handoff_requests "
            "WHERE project_id=%s AND handoff_id=%s",
            (environment.project_id, original["id"]),
        ).fetchone()
    assert links["count"] == 2
    ledger = PresetMlHandoffRepository(postgres_repo)
    only_second = ledger.cancel_for_requests(
        project_id=environment.project_id, request_job_ids=[str(claimed["id"])],
        reason="cancel duplicate request",
    )
    assert only_second["cancelled_handoffs"] == 0
    assert ledger.completion_state(
        project_id=environment.project_id, handoff_id=str(original["id"]),
    )["status"] == "closed"
    all_requests = ledger.cancel_for_requests(
        project_id=environment.project_id, request_job_ids=[str(producer["id"])],
        reason="cancel final linked request",
    )
    assert all_requests["cancelled_handoffs"] == 1
    assert ledger.completion_state(
        project_id=environment.project_id, handoff_id=str(original["id"]),
    )["status"] == "cancelled"
    assert postgres_repo.get_job(
        str(original["consumer_job_id"]), project_id=environment.project_id,
    )["status"] == "cancelled"
    resumed = ledger.open_handoff(
        project_id=environment.project_id, producer_job_id=str(producer["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pinned_target=original["pinned_target"],
    )
    assert str(resumed["id"]) == str(original["id"])
    assert resumed["status"] == "open"
    resumed = ledger.close_handoff(
        project_id=environment.project_id, handoff_id=str(resumed["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]),
        expected_checkpoint_count=int(original["checkpoint_count"]),
        expected_observation_count=int(original["observation_count"]),
    )
    assert resumed["status"] == "closed"
    assert postgres_repo.get_job(
        str(original["consumer_job_id"]), project_id=environment.project_id,
    )["status"] == "queued"


def test_completed_handoff_replay_survives_child_job_crash_window(postgres_repo, tmp_path):
    environment, _producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    child_id = str(handoff["consumer_job_id"])
    [child] = postgres_repo.claim_jobs(
        "ml-handoff-complete", stages=[PipelineStage.CLASSIFY], limit=1,
    )
    assert str(child["id"]) == child_id
    run = postgres_repo.create_classification_inference_run(
        project_id=environment.project_id, job_id=child_id, model_selector=ARTIFACT,
        evidence_kind="classification", parameters={}, artifact_id=ARTIFACT,
        artifact_fingerprint=PIN, output_schema_version="1.0.0",
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.classification_inference_runs
                SET status='complete',completed_at=NOW() WHERE id=%s""", (run["id"],),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.preset_ml_handoff_units
                SET status='complete',inference_run_id=%s,completed_at=NOW(),
                    consumer_job_id=%s,lease_token=NULL WHERE handoff_id=%s""",
            (run["id"], child_id, handoff["id"]),
        )
        connection.commit()
    ledger = PresetMlHandoffRepository(postgres_repo)
    first = ledger.complete_handoff(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
        consumer_job_id=child_id, worker_id=child["worker_id"],
        lease_token=str(child["lease_token"]), inference_run_id=str(run["id"]),
    )
    # Simulate a worker crash after the semantic commit but before generic
    # processing_jobs completion.  The queue gate must expose the complete
    # handoff once more, and replay under a new fencing token is harmless.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET status='queued',worker_id=NULL,lease_token=NULL,lease_expires_at=NULL,
                    available_at=NOW() WHERE id=%s""", (child_id,),
        )
        connection.commit()
    [reclaimed] = postgres_repo.claim_jobs(
        "ml-handoff-replay", stages=[PipelineStage.CLASSIFY], limit=1,
    )
    assert str(reclaimed["id"]) == child_id
    replay = ledger.complete_handoff(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
        consumer_job_id=child_id, worker_id=reclaimed["worker_id"],
        lease_token=str(reclaimed["lease_token"]), inference_run_id=str(run["id"]),
    )
    assert first["status"] == replay["status"] == "complete"
    assert str(replay["inference_run_id"]) == str(run["id"])


def test_open_producer_without_units_does_not_expose_child_or_false_completion(
    postgres_repo, tmp_path,
):
    environment, producer, source = _completed_cpu_handoff(postgres_repo, tmp_path)
    PresetMlHandoffRepository(postgres_repo).cancel_for_requests(
        project_id=environment.project_id, request_job_ids=[str(producer["id"])],
        reason="isolate open-producer test",
    )
    request = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(producer["run_id"]), asset_id=str(producer["asset_id"]),
        payload=dict(producer["payload"]),
    )
    [claimed] = postgres_repo.claim_jobs(
        "ml-open-producer", stages=[PipelineStage.SEGMENT], limit=1,
    )
    # A distinct producer identity creates a distinct, initially empty stream.
    handoff = PresetMlHandoffRepository(postgres_repo).open_handoff(
        project_id=environment.project_id, producer_job_id=str(claimed["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pinned_target=source["pinned_target"],
    )
    assert handoff["status"] == "open"
    assert postgres_repo.claim_jobs(
        "ml-must-wait", stages=[PipelineStage.CLASSIFY], limit=1,
    ) == []
    assert PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )["complete_units"] == 0


def test_new_request_restarts_a_directly_cancelled_ml_child(postgres_repo, tmp_path):
    environment, producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    child_id = str(handoff["consumer_job_id"])
    cancelled = postgres_repo.cancel_jobs(
        project_id=environment.project_id, job_ids=[child_id], reason="operator cancelled ML",
    )
    assert cancelled["cancelled_count"] == 1
    assert postgres_repo.get_job(child_id, project_id=environment.project_id)["status"] == "cancelled"
    assert PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )["status"] == "closed"

    request = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(producer["run_id"]), asset_id=str(producer["asset_id"]),
        payload=dict(producer["payload"]),
    )
    [claimed] = postgres_repo.claim_jobs(
        "ml-direct-cancel-restart", stages=[PipelineStage.SEGMENT], limit=1,
    )
    reopened = PresetMlHandoffRepository(postgres_repo).open_handoff(
        project_id=environment.project_id, producer_job_id=str(producer["id"]),
        request_job_id=str(request["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pinned_target=handoff["pinned_target"],
    )
    assert str(reopened["consumer_job_id"]) == child_id
    assert reopened["status"] == "closed"
    assert postgres_repo.get_job(child_id, project_id=environment.project_id)["status"] == "queued"


def test_matching_legacy_run_is_rebound_once_and_consumer_fencing_is_strict(
    postgres_repo, tmp_path,
):
    environment, producer, source = _completed_cpu_handoff(postgres_repo, tmp_path)
    PresetMlHandoffRepository(postgres_repo).cancel_for_requests(
        project_id=environment.project_id, request_job_ids=[str(producer["id"])],
        reason="isolate legacy-adoption test",
    )
    request = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(producer["run_id"]), asset_id=str(producer["asset_id"]),
        payload=dict(producer["payload"]),
    )
    [claimed] = postgres_repo.claim_jobs(
        "ml-legacy-producer", stages=[PipelineStage.SEGMENT], limit=1,
    )
    legacy = postgres_repo.create_classification_inference_run(
        project_id=environment.project_id, job_id=str(claimed["id"]),
        model_selector=ARTIFACT, evidence_kind="classification",
        parameters={"model_fingerprint_sha256": PIN}, artifact_id=ARTIFACT,
        artifact_fingerprint=PIN, output_schema_version="1.0.0",
    )
    handoff = PresetMlHandoffRepository(postgres_repo).open_handoff(
        project_id=environment.project_id, producer_job_id=str(claimed["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), pinned_target=source["pinned_target"],
    )
    assert str(handoff["inference_run_id"]) == str(legacy["id"])
    with postgres_repo.connect() as connection:
        rebound = connection.execute(
            f"SELECT job_id FROM {postgres_repo.schema}.classification_inference_runs WHERE id=%s",
            (legacy["id"],),
        ).fetchone()
    assert str(rebound["job_id"]) == str(handoff["consumer_job_id"])

    # Closing the zero-unit producer makes the child eligible without creating
    # an ROI list or another inference run.
    PresetMlHandoffRepository(postgres_repo).close_handoff(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
        request_job_id=str(claimed["id"]), worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), expected_checkpoint_count=0,
        expected_observation_count=0,
    )
    [child] = postgres_repo.claim_jobs(
        "ml-legacy-consumer", stages=[PipelineStage.CLASSIFY], limit=1,
    )
    with pytest.raises(RefinementPublicationLeaseLost):
        PresetMlHandoffRepository(postgres_repo).claim_units(
            project_id=environment.project_id, handoff_id=str(handoff["id"]),
            consumer_job_id=str(child["id"]), worker_id=child["worker_id"],
            lease_token=str(uuid4()), limit=8,
        )
    other = postgres_repo.create_project(f"ml-handoff-other-{uuid4().hex[:8]}")
    with pytest.raises(RefinementPublicationLeaseLost):
        PresetMlHandoffRepository(postgres_repo).claim_units(
            project_id=str(other["id"]), handoff_id=str(handoff["id"]),
            consumer_job_id=str(child["id"]), worker_id=child["worker_id"],
            lease_token=str(child["lease_token"]), limit=8,
        )


def test_checkpoint_status_preserves_item_batch_fallback_and_zero_marker_semantics(
    postgres_repo, tmp_path,
):
    environment, _producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    environment.context.oracle = FakeOracle()
    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-checkpoint-status",
    ).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    state = PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    inference_run_id = str(state["inference_run_id"])
    storage = PresetMlEvidenceRepository(postgres_repo)

    with postgres_repo.connect() as connection:
        checkpoint = connection.execute(
            f"""SELECT unit.checkpoint_id::text
                FROM {postgres_repo.schema}.preset_ml_handoff_units unit
                WHERE unit.project_id=%s AND unit.handoff_id=%s
                  AND unit.observation_count > 0
                ORDER BY unit.created_at,unit.id LIMIT 1""",
            (environment.project_id, handoff["id"]),
        ).fetchone()
    assert checkpoint is not None
    checkpoint_id = str(checkpoint["checkpoint_id"])
    direct = storage.checkpoint_status(
        project_id=environment.project_id, checkpoint_id=checkpoint_id,
        inference_run_id=inference_run_id,
    )
    assert direct["complete"] is True
    assert direct["succeeded"] == direct["evidence_count"] == direct["expected"]

    # Re-home this checkpoint's items into the pre-0072 representation, where
    # checkpoint provenance lived only on a single-checkpoint batch.  The
    # optimized item-led lookup must retain that compatibility path exactly.
    legacy_batch_id = str(uuid4())
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_batches
                    (id,project_id,inference_run_id,request_id,batch_index,status,
                     recipe_checkpoint_id,completed_at)
                SELECT %s,%s,%s,%s,coalesce(max(batch_index),-1)+1,'complete',%s,NOW()
                FROM {postgres_repo.schema}.classification_inference_batches
                WHERE inference_run_id=%s""",
            (legacy_batch_id, environment.project_id, inference_run_id,
             f"legacy-checkpoint-status:{uuid4()}", checkpoint_id, inference_run_id),
        )
        moved = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_batch_items
                    (project_id,inference_run_id,batch_id,versioned_observation_id,item_id,input_sha256,status)
                SELECT evidence.project_id,evidence.inference_run_id,%s,roi.id,roi.id::text,
                       evidence.oracle_result->>'input_sha256','succeeded'
                FROM {postgres_repo.schema}.versioned_refined_rois roi
                JOIN {postgres_repo.schema}.classification_evidence evidence
                  ON evidence.versioned_observation_id=roi.id AND evidence.project_id=roi.project_id
                WHERE roi.project_id=%s AND evidence.inference_run_id=%s
                  AND roi.metadata->>'recipe_checkpoint_id'=%s""",
            (legacy_batch_id, environment.project_id, inference_run_id, checkpoint_id),
        ).rowcount
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.preset_ml_handoff_units SET claim_group_id=NULL
                WHERE handoff_id=%s AND checkpoint_id=%s""", (handoff["id"], checkpoint_id),
        )
        connection.commit()
    assert moved == direct["expected"]
    legacy = storage.checkpoint_status(
        project_id=environment.project_id, checkpoint_id=checkpoint_id,
        inference_run_id=inference_run_id,
    )
    assert legacy == direct

    # A true zero checkpoint has no item row at all; its completed batch marker
    # remains a distinct legacy proof and must not be lost by the item-led plan.
    zero_checkpoint_id = str(uuid4())
    zero_batch_id = str(uuid4())
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_recipe_checkpoints
                    (id,project_id,job_id,frame_id,asset_id,run_id,unit_key,
                     recipe_hash,publication_fingerprint,input_binding,storage_policy,
                     result_metadata,product_count)
                SELECT %s,project_id,job_id,frame_id,asset_id,run_id,%s,
                       recipe_hash,publication_fingerprint,input_binding,storage_policy,
                       '{{}}'::jsonb,0
                FROM {postgres_repo.schema}.processing_recipe_checkpoints
                WHERE id=%s AND project_id=%s""",
            (zero_checkpoint_id, f"zero-checkpoint-status:{uuid4()}", checkpoint_id,
             environment.project_id),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.recipe_observation_projection_checkpoints
                    (checkpoint_id,project_id,generation_id,eligible,observation_count)
                SELECT %s,project_id,generation_id,true,0
                FROM {postgres_repo.schema}.recipe_observation_projection_checkpoints
                WHERE checkpoint_id=%s AND project_id=%s""",
            (zero_checkpoint_id, checkpoint_id, environment.project_id),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_batches
                    (id,project_id,inference_run_id,request_id,batch_index,status,
                     recipe_checkpoint_id,completed_at)
                SELECT %s,%s,%s,%s,coalesce(max(batch_index),-1)+1,'complete',%s,NOW()
                FROM {postgres_repo.schema}.classification_inference_batches
                WHERE inference_run_id=%s""",
            (zero_batch_id, environment.project_id, inference_run_id,
             f"zero-checkpoint-status:{uuid4()}", zero_checkpoint_id, inference_run_id),
        )
        connection.commit()
    zero = storage.checkpoint_status(
        project_id=environment.project_id, checkpoint_id=zero_checkpoint_id,
        inference_run_id=inference_run_id,
    )
    assert zero == {
        "checkpoint_id": zero_checkpoint_id,
        "inference_run_id": inference_run_id,
        "expected": 0,
        "succeeded": 0,
        "failed": 0,
        "reserved": 0,
        "evidence_count": 0,
        "completed_zero": True,
        "complete": True,
    }


def test_same_request_replay_revalidates_completed_evidence(postgres_repo, tmp_path):
    environment, producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    environment.context.oracle = FakeOracle()
    worker = Worker(
        environment.context, default_handler_registry(), worker_id="ml-same-request-first",
    )
    assert worker.run_once(stages=[PipelineStage.CLASSIFY]) == 1
    completed = PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    first_run_id = str(completed["inference_run_id"])
    assert completed["status"] == "complete"

    # Model a deliberate retry of the exact producer/request identity after its
    # supposedly complete evidence was damaged. A request-link replay must use
    # the same coverage validation as a new equivalent request.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""DELETE FROM {postgres_repo.schema}.classification_evidence
                WHERE id=(SELECT id FROM {postgres_repo.schema}.classification_evidence
                          WHERE project_id=%s AND inference_run_id=%s LIMIT 1)""",
            (environment.project_id, first_run_id),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET status='queued',result=NULL,worker_id=NULL,lease_token=NULL,
                    lease_expires_at=NULL,finished_at=NULL,available_at=NOW(),updated_at=NOW()
                WHERE id=%s AND project_id=%s""",
            (producer["id"], environment.project_id),
        )
        connection.commit()

    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-same-request-replay",
    ).run_once(stages=[PipelineStage.SEGMENT]) == 1
    reopened = PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    assert reopened["status"] == "closed"
    assert str(reopened["consumer_job_id"]) != str(handoff["consumer_job_id"])

    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-same-request-repair",
    ).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    repaired = PresetMlHandoffRepository(postgres_repo).completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    assert repaired["status"] == "complete"
    assert str(repaired["inference_run_id"]) != first_run_id


def test_open_zero_checkpoint_defers_until_later_nonzero_unit(postgres_repo, tmp_path):
    environment, producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    ledger = PresetMlHandoffRepository(postgres_repo)
    with postgres_repo.connect() as connection:
        units = list(connection.execute(
            f"""SELECT * FROM {postgres_repo.schema}.preset_ml_handoff_units
                WHERE project_id=%s AND handoff_id=%s ORDER BY created_at,id""",
            (environment.project_id, handoff["id"]),
        ).fetchall())
        assert len(units) >= 2
        first, later = units[:2]
        connection.execute(
            f"DELETE FROM {postgres_repo.schema}.preset_ml_handoff_units "
            "WHERE project_id=%s AND handoff_id=%s AND id<>%s",
            (environment.project_id, handoff["id"], first["id"]),
        )
        connection.execute(
            f"""DELETE FROM {postgres_repo.schema}.versioned_refined_rois
                WHERE project_id=%s AND metadata->>'recipe_checkpoint_id'=%s""",
            (environment.project_id, str(first["checkpoint_id"])),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.recipe_observation_projection_checkpoints
                SET observation_count=0 WHERE project_id=%s AND checkpoint_id=%s""",
            (environment.project_id, first["checkpoint_id"]),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.preset_ml_handoff_units
                SET observation_count=0,status='pending',consumer_job_id=NULL,lease_token=NULL,
                    inference_run_id=NULL,completed_at=NULL,error_detail=NULL
                WHERE project_id=%s AND id=%s""",
            (environment.project_id, first["id"]),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.preset_ml_handoffs
                SET status='open',checkpoint_count=1,observation_count=0,
                    completed_checkpoint_count=0,completed_observation_count=0,
                    expected_checkpoint_count=NULL,expected_observation_count=NULL,
                    inference_run_id=NULL,producer_closed_at=NULL,completed_at=NULL
                WHERE project_id=%s AND id=%s""",
            (environment.project_id, handoff["id"]),
        )
        connection.commit()

    oracle = FakeOracle()
    environment.context.oracle = oracle
    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-open-zero",
    ).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    waiting_child = postgres_repo.get_job(
        str(handoff["consumer_job_id"]), project_id=environment.project_id,
    )
    assert waiting_child["status"] == "queued"
    assert oracle.catalog_calls == oracle.predict_calls == 0
    waiting = ledger.completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    assert waiting["status"] == "open"
    assert waiting["pending_units"] == 1
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET available_at=NOW() "
            "WHERE project_id=%s AND id=%s",
            (environment.project_id, handoff["consumer_job_id"]),
        )
        connection.commit()
    assert postgres_repo.claim_jobs(
        "ml-zero-must-stay-dormant", stages=[PipelineStage.CLASSIFY], limit=1,
    ) == []

    # The producer later publishes a non-empty checkpoint. Its fresh unit sorts
    # ahead of the parked zero unit, creates the run, and both units complete
    # without ever treating the partial stream as a zero-output generation.
    with postgres_repo.connect() as connection:
        with connection.cursor() as cursor:
            ledger.attach_checkpoint_in_transaction(
                cursor, project_id=environment.project_id,
                handoff_id=str(handoff["id"]), checkpoint_id=str(later["checkpoint_id"]),
                producer_job_id=str(producer["id"]), generation_id=str(later["generation_id"]),
                observation_count=int(later["observation_count"]),
            )
        connection.commit()
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.preset_ml_handoffs
                SET status='closed',producer_closed_at=NOW(),expected_checkpoint_count=2,
                    expected_observation_count=%s WHERE project_id=%s AND id=%s""",
            (int(later["observation_count"]), environment.project_id, handoff["id"]),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET available_at=NOW() "
            "WHERE project_id=%s AND id=%s",
            (environment.project_id, handoff["consumer_job_id"]),
        )
        connection.commit()

    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-after-nonzero",
    ).run_once(stages=[PipelineStage.CLASSIFY]) == 1
    completed_child = postgres_repo.get_job(
        str(handoff["consumer_job_id"]), project_id=environment.project_id,
    )
    assert completed_child["status"] == "succeeded", completed_child.get("error_message")
    assert oracle.predict_calls > 0
    completed = ledger.completion_state(
        project_id=environment.project_id, handoff_id=str(handoff["id"]),
    )
    assert completed["status"] == "complete"
    assert completed["complete_units"] == 2
