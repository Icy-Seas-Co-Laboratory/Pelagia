from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from uuid import uuid4
from pathlib import Path

import numpy as np
import pytest

from Pelagia.domain import PipelineStage
from Pelagia.api.routes.v2 import ModelEvidence
from Pelagia.services.preset_ml_evidence import (
    ORACLE_PROTOCOL_MAX_INPUT_BYTES,
    PreparedPresetMlModel,
    PresetMlEvidenceError,
    PresetMlEvidenceService,
)
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.explorer_oracle_evidence import _EMPTY_LABEL_CATALOG
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.preset_ml_result_spool import restore_raw_results
from Pelagia.storage.project_evidence_compaction import HistoricalClassificationEvidenceCompactor
from Pelagia.storage.preset_ml_evidence import PresetMlEvidenceRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


PIN = "b" * 64
ARTIFACT = "pinned-classifier"


def test_checkpoint_observation_lookup_uses_checkpoint_order_index(postgres_repo):
    """The ML consumer's exact checkpoint lookup stays indexable at ROI scale."""
    index_name = "idx_versioned_refined_rois_project_checkpoint_roi_order"
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname=%s AND indexname=%s",
            (postgres_repo.schema, index_name),
        )
        index = cursor.fetchone()
        assert index is not None
        assert "(metadata ->> 'recipe_checkpoint_id'::text)" in index["indexdef"]
        cursor.execute("SET LOCAL enable_seqscan = off")
        cursor.execute(
            f"""EXPLAIN (FORMAT JSON)
            SELECT roi.id FROM {postgres_repo.schema}.versioned_refined_rois roi
            WHERE roi.project_id=%s
              AND roi.metadata->>'recipe_checkpoint_id'=%s
            ORDER BY roi.roi_index, roi.id
            LIMIT 100""",
            (str(uuid4()), str(uuid4())),
        )
        plan = cursor.fetchone()["QUERY PLAN"]
    assert index_name in str(plan)


@pytest.mark.parametrize("task", ["embedding", "clustering"])
def test_nonclassification_evidence_keeps_typed_embedding_and_task(task):
    vector = np.asarray([0.6, 0.8], dtype=np.float32)
    output = {
        "schema_name": "oracle_builder.inference.v2.image_output",
        "schema_version": "1.0.0", "type": "image_analysis", "model_task": task,
        "class_probabilities": None, "primary_decision": None,
        "embedding": {"values": vector, "dtype": "float32", "dimension": 2,
                      "normalized": True},
        "embedding_normalized": True, "knn": None, "prototype_similarity": None,
        "secondary_heads": None,
        "cluster_evidence": {"cluster_id": "c-1"} if task == "clustering" else None,
    }
    evidence = PresetMlEvidenceService._evidence(
        {"item_id": "item", "input_sha256": "a" * 64, "status": "ok",
         "model": {"artifact_id": ARTIFACT, "artifact_fingerprint": PIN},
         "output": output},
        observation_id=str(uuid4()), item_id="item", input_sha256="a" * 64,
        model={"artifact_id": ARTIFACT, "fingerprint_sha256": PIN, "task": task},
        label_catalog=_EMPTY_LABEL_CATALOG, descriptor={"sha256": "c" * 64},
        batch_parameters={"batch_diagnostics": {
            "identity_evidence_algorithm": "exhaustive_batched_operational_ties_v4",
            "identity_evidence_tie_resolution": 2e-6,
            "identity_evidence_support_tie_resolution": 2e-6,
            "phase_timings_ms": {"model": 100},
        }},
    )
    assert evidence["model_task"] == task
    assert evidence["embedding"] == {
        "dimension": 2, "dtype": "float32", "normalized": True, "l2_norm": 1.0,
    }
    assert evidence["oracle_result"]["pelagia_batch_evidence_policy"] == {
        "identity_evidence_algorithm": "exhaustive_batched_operational_ties_v4",
        "identity_evidence_tie_resolution": 2e-6,
        "identity_evidence_support_tie_resolution": 2e-6,
    }


class FakeOracle:
    def __init__(self):
        self.catalog_calls = 0
        self.predict_calls = 0
        self.fail_on_call = None
        self.max_items = 1024
        self.extra_probabilities = []
        self.prototype_similarity = None
        self.knn = None
        self.packed = False
        self.request_admitted_bytes: list[int] = []
        self.request_resources: list[list[str]] = []

    def get_model(self, artifact_id):
        self.catalog_calls += 1
        return {"artifact_id": artifact_id, "fingerprint_sha256": PIN, "task": "classification",
                "capabilities": {"model_task": "classification", "request_task": "classification",
                    "required_inputs": ["image"], "default_outputs": ["class_probabilities", "primary_decision"],
                    "output_schema_name": "oracle_builder.inference.v2.image_output",
                    "output_schema_version": "1.0.0",
                    "labels": [
                        {"class_index": 0, "label_id": "target", "name": "Target"},
                        {"class_index": 1, "label_id": "background", "name": "Background"},
                    ]}}

    def warm_model(self, artifact_id, fingerprint):
        assert artifact_id == ARTIFACT and fingerprint == PIN
        return {"effective_max_batch_size": self.max_items}

    def effective_max_items(self, artifact_id, fingerprint):
        assert artifact_id == ARTIFACT and fingerprint == PIN
        return self.max_items

    def prepare_items(self, items, *, request_id):
        del request_id
        return [SimpleNamespace(item_id=item.item_id, input_sha256=hashlib.sha256(
            np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest()) for item in items]

    def predict_batch(self, artifact_id, items, *, fingerprint, task, outputs, request_id):
        assert artifact_id == ARTIFACT and fingerprint == PIN and task == "classification"
        self.predict_calls += 1
        self.request_resources.append([item.resource_id for item in items])
        self.request_admitted_bytes.append(sum(
            int(item.inputs["image"].nbytes) + 8 * 1024 for item in items
        ))
        prepared = self.prepare_items(items, request_id=request_id)
        results = [SimpleNamespace(result={"request_id": request_id, "item_id": item.item_id,
            "input_sha256": attested.input_sha256, "status": "ok", "duration_ms": 1.5,
            "model": {"artifact_id": artifact_id, "artifact_fingerprint": fingerprint},
            "output": {"schema_name": "oracle_builder.inference.v2.image_output",
                "schema_version": "1.0.0", "type": "image_analysis", "model_task": "classification",
                "class_probabilities": {"classes": [{"class_index": 0, "label_id": "target",
                    "label_name": "Target", "probability": 0.9}, *self.extra_probabilities]},
                "primary_decision": {"class_index": 0, "label_id": "target",
                    "label_name": "Target", "abstained": False},
                "embedding": None, "embedding_normalized": None, "knn": self.knn,
                "prototype_similarity": self.prototype_similarity, "secondary_heads": None,
                "cluster_evidence": None}}
            ) for item, attested in zip(items, prepared, strict=True)]
        if self.predict_calls == self.fail_on_call:
            results[0].result["status"] = "failed"
            results[0].result["error"] = {"message": "retryable fixture failure"}
            results[0].result.pop("output")
        if self.packed:
            catalog = [{key: value for key, value in row.items() if key != "probability"}
                       for row in [{"class_index": 0, "label_id": "target", "label_name": "Target"},
                                   *self.extra_probabilities]]
            for reply in results:
                if reply.result["status"] != "ok":
                    continue
                output = reply.result["output"]
                probabilities = output.pop("class_probabilities")["classes"]
                prototype = output.pop("prototype_similarity")
                output.pop("embedding")
                reply.packed_class_catalog = catalog
                reply.result["output"] = {"packed_classification": {
                    "fields": output, "class_probabilities_meta": {},
                    "class_probabilities": np.array([row["probability"] for row in probabilities], dtype=np.float32),
                    "prototype_similarity_meta": {key: value for key, value in prototype.items() if key != "similarities"},
                    "prototype_similarity_values": np.array(list(prototype["similarities"].values()), dtype=np.float32),
                }}
        return results


class RecordingMlStorage:
    def __init__(self, observations):
        self.observations_rows = observations
        self.reserved: list[list[dict[str, str]]] = []
        self.committed: list[list[dict]] = []

    def checkpoint(self, **_kwargs):
        return {
            "job_id": "job", "observation_count": len(self.observations_rows),
            "job_payload": {"registered_preset_recipe": {"preset": {"settings": {
                "ml_evidence": {"enabled": True, "model_ref": ARTIFACT,
                                "model_fingerprint_sha256": PIN},
            }}}},
        }

    def observations(self, **_kwargs):
        return self.observations_rows

    def completed_observation_ids(self, **_kwargs):
        return set()

    def reserve_observation_batch(self, *, items, **_kwargs):
        self.reserved.append(items)
        return {}

    def commit_observation_batch(self, *, results, **_kwargs):
        self.committed.append(results)
        return {}


def _batching_service(max_items: int, observation_count: int = 65):
    image = np.asarray([[1]], dtype=np.uint8)
    digest = hashlib.sha256(image.tobytes()).hexdigest()
    observations = []
    inputs = {}
    for _ in range(observation_count):
        observation_id = str(uuid4())
        observations.append({
            "id": observation_id,
            "bbox_x": 0, "bbox_y": 0, "bbox_w": 1, "bbox_h": 1,
            "crop_bbox_x": 0, "crop_bbox_y": 0, "crop_bbox_w": 1, "crop_bbox_h": 1,
            "metadata": {"recipe_product_descriptors": {"roi": {
                "encoding": "raw", "format": "raw_ndarray_c_order", "dtype": "|u1",
                "shape": [1, 1], "byte_count": 1, "payload_byte_count": 1, "sha256": digest,
            }}},
        })
        inputs[observation_id] = image
    context = SimpleNamespace(
        repository=SimpleNamespace(schema="test"), oracle=FakeOracle(),
        config=SimpleNamespace(oracle=SimpleNamespace(
            max_items_per_request=max_items, max_payload_bytes=ORACLE_PROTOCOL_MAX_INPUT_BYTES,
            enabled=True,
        )),
    )
    service = PresetMlEvidenceService(context)
    storage = RecordingMlStorage(observations)
    service.storage = storage
    prepared = PreparedPresetMlModel(
        project_id="project", job_id="job", run_id=str(uuid4()),
        model={"artifact_id": ARTIFACT, "fingerprint_sha256": PIN,
               "task": "classification", "default_outputs": []},
        detail={}, label_catalog=_EMPTY_LABEL_CATALOG,
    )
    service.process_checkpoint(
        project_id="project", checkpoint_id=str(uuid4()), in_memory_rois=inputs,
        prepared_model=prepared,
    )
    return storage, context.oracle


def test_ml_request_batches_honor_configured_limit_and_protocol_byte_budget():
    storage, oracle = _batching_service(1024)
    assert [len(items) for items in storage.reserved] == [65]
    assert all(len(items) <= 1024 for items in storage.reserved)
    assert all(size <= ORACLE_PROTOCOL_MAX_INPUT_BYTES for size in oracle.request_admitted_bytes)


def test_encoded_roi_handoff_requires_descriptor_hash_and_decodes_exact_bytes():
    image = np.asarray([[1, 2], [3, 4]], dtype=np.uint8)
    payload = image.tobytes()
    descriptor = {
        "encoding": "raw", "format": "raw_ndarray_c_order", "dtype": "|u1",
        "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    decoded = PresetMlEvidenceService._canonical_payload_input(payload, descriptor, "observation")
    np.testing.assert_array_equal(decoded, image)
    with pytest.raises(PresetMlEvidenceError, match="does not match"):
        PresetMlEvidenceService._canonical_payload_input(b"oops", descriptor, "observation")

    storage, oracle = _batching_service(17)
    assert [len(items) for items in storage.reserved] == [17, 17, 17, 14]
    assert all(size <= ORACLE_PROTOCOL_MAX_INPUT_BYTES for size in oracle.request_admitted_bytes)


@pytest.mark.parametrize("packed", [False, True])
def test_preset_ml_evidence_resumes_and_projects_to_review(postgres_repo, tmp_path, monkeypatch, packed):
    env, preset = _setup(postgres_repo, tmp_path)
    settings = _settings()
    settings["ml_evidence"] = {"enabled": True, "model_ref": ARTIFACT,
                               "model_fingerprint_sha256": PIN}
    revision = ProcessingPresetService(env.context).add_revision(
        project_id=env.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="ml-test")
    population = ProcessingPopulationService(postgres_repo)
    submission = population.submit(project_id=env.project_id, request_id=str(uuid4()), request={
        "operation": "preset", "preset_revision_id": str(revision["id"]),
        "selection": {"mode": "explicit", "asset_ids": [env.asset_id]}})
    director = ProcessingSubmissionService(env.context)
    assert director.dispatch(limit=1) == 1
    assert director.dispatch(limit=1) == 1
    [child] = population.status(project_id=env.project_id,
                                submission_id=str(submission["id"]))["child_runs"]
    oracle = FakeOracle()
    oracle.packed = packed
    oracle.max_items = 2
    oracle.fail_on_call = 2
    oracle.extra_probabilities = [
        {"class_index": index, "label_id": f"other-{index}", "probability": 0.01}
        for index in range(1, 8)
    ]
    oracle.prototype_similarity = {
        "predicted_class": 0, "nearest_similarity": 0.75,
        "similarities": {str(index): 0.75 - index / 16 for index in range(8)},
    }
    oracle.knn = {
        "strongest_label": 0, "label_agreement": 0.75,
        "weighted_label_support": {"0": 0.875, "1": 0.125}, "label_support_margin": 0.75,
    }
    env.context.oracle = oracle
    Worker(env.context, default_handler_registry(), worker_id="recipe-ml-test").run_once(
        stages=[PipelineStage.SEGMENT])
    job_id = str(child["id"])
    cpu_job = postgres_repo.get_job(job_id, project_id=env.project_id)
    assert cpu_job["status"] == "succeeded", cpu_job.get("error_message")
    assert cpu_job["result"]["ml_evidence"]["status"] == "pending"
    ml_job_id = cpu_job["result"]["ml_evidence"]["consumer_job_id"]
    checkpoints = ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(
        job_id, project_id=env.project_id, limit=100)
    assert len(checkpoints) == 5
    # An unavailable model service holds only the separate ML consumer; the
    # fully projected CPU generation remains Review-ready.
    Worker(env.context, default_handler_registry(), worker_id="recipe-ml-consumer-fail").run_once(
        stages=[PipelineStage.CLASSIFY])
    failed_ml = postgres_repo.get_job(ml_job_id, project_id=env.project_id)
    assert failed_ml["status"] == "queued"
    first_attempt = list(oracle.request_resources)
    with postgres_repo.connect() as connection:
        for table in ("classification_evidence", "preset_ml_result_chunks"):
            assert connection.execute(
                f"SELECT count(*) AS count FROM {postgres_repo.schema}.{table} WHERE project_id=%s",
                (env.project_id,),
            ).fetchone()["count"] == 0
        [claim] = connection.execute(
            f"""SELECT claim_group_id,count(*) AS units FROM {postgres_repo.schema}.preset_ml_handoff_units
                WHERE project_id=%s AND status='pending' GROUP BY claim_group_id""",
            (env.project_id,),
        ).fetchall()
        assert claim["claim_group_id"] is not None and claim["units"] == len(checkpoints)
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET available_at=NOW() WHERE id=%s",
            (ml_job_id,),
        )
        connection.commit()
    Worker(env.context, default_handler_registry(), worker_id="recipe-ml-retry-test").run_once(
        stages=[PipelineStage.CLASSIFY])
    assert postgres_repo.get_job(ml_job_id, project_id=env.project_id)["status"] == "succeeded"
    assert first_attempt == oracle.request_resources[len(first_attempt):][:len(first_attempt)]
    expected = len(RefinementGenerationRepository(postgres_repo).query_outputs(
        project_id=env.project_id, population="retained", limit=250,
    ))
    assert expected == 5

    rows = RefinementGenerationRepository(postgres_repo).query_outputs(
        project_id=env.project_id, population="retained", limit=250)
    evidence = [row["model_evidence"] for row in rows if row.get("model_evidence")]
    assert len(evidence) == expected
    assert evidence[0]["status"] == "complete"
    assert evidence[0]["model_ref"] == ARTIFACT
    assert evidence[0]["decision"]["label"] == "Target"
    assert len(evidence[0]["probabilities"]) == 5
    assert "similarities" not in evidence[0]["evidence"]["prototype"]
    detail = RefinementGenerationRepository(postgres_repo).get_output(
        rows[0]["id"], project_id=env.project_id, include_context=True,
    )
    assert len(detail["model_evidence"]["probabilities"]) == 8
    assert detail["model_evidence"]["evidence"]["prototype"]["similarities"] == oracle.prototype_similarity["similarities"]
    serialized = ModelEvidence.model_validate(evidence[0]).model_dump(mode="json")
    assert serialized["model_task"] == "classification"
    assert serialized["recipe_product_sha256"]
    with postgres_repo.connect() as connection:
        registered_labels = connection.execute(
            f"""SELECT label.name,mapping.class_index
            FROM {postgres_repo.schema}.model_class_mappings mapping
            JOIN {postgres_repo.schema}.model_artifacts artifact
              ON artifact.id=mapping.model_artifact_id
            JOIN {postgres_repo.schema}.classification_labels label
              ON label.id=mapping.project_label_id AND label.project_id=artifact.project_id
            WHERE artifact.project_id=%s AND artifact.artifact_id=%s
            ORDER BY mapping.class_index""",
            (env.project_id, ARTIFACT),
        ).fetchall()
        predicted_ids = connection.execute(
            f"""SELECT count(*) AS count
            FROM {postgres_repo.schema}.classification_evidence evidence
            JOIN {postgres_repo.schema}.classification_inference_runs run
              ON run.id=evidence.inference_run_id AND run.project_id=evidence.project_id
            WHERE evidence.project_id=%s AND run.job_id=%s
              AND evidence.predicted_label_id IS NOT NULL""",
            (env.project_id, ml_job_id),
        ).fetchone()["count"]
        stored_packet = connection.execute(
            f"""SELECT evidence.id,evidence.versioned_observation_id,probabilities,evidence_packet,oracle_result,evidence.inference_run_id,ml_claim_id,
                       pg_typeof(ml_confidence_real)::text AS confidence_type,
                       ml_confidence_real, ml_prototype_similarity_real, knn_class_index,
                       ml_knn_agreement_real, ml_knn_weighted_support_real, ml_knn_margin_real
            FROM {postgres_repo.schema}.classification_evidence evidence
            JOIN {postgres_repo.schema}.classification_inference_runs run
              ON run.id=evidence.inference_run_id AND run.project_id=evidence.project_id
            WHERE evidence.project_id=%s AND run.job_id=%s
            ORDER BY evidence.id
            LIMIT 1""",
            (env.project_id, ml_job_id),
        ).fetchone()
        assert stored_packet["confidence_type"] == "real"
        assert stored_packet["ml_confidence_real"] == pytest.approx(0.9)
        assert stored_packet["ml_prototype_similarity_real"] == 0.75
        assert stored_packet["knn_class_index"] == 0
        assert stored_packet["ml_knn_agreement_real"] == 0.75
        assert stored_packet["ml_knn_weighted_support_real"] == 0.875
        assert stored_packet["ml_knn_margin_real"] == 0.75
        assert stored_packet["oracle_result"].get("pelagia_raw_archive")
        with connection.cursor() as cursor:
            restore_raw_results(cursor, postgres_repo.schema, env.project_id, [stored_packet])
        count = connection.execute(
            f"""SELECT count(*) AS count FROM {postgres_repo.schema}.classification_inference_batches batch
                JOIN {postgres_repo.schema}.classification_inference_runs run ON run.id=batch.inference_run_id
                WHERE run.job_id=%s""", (ml_job_id,),
        ).fetchone()["count"]
        assert count == 0
    assert [(row["class_index"], row["name"]) for row in registered_labels] == [
        (0, "Target"), (1, "Background"),
    ]
    assert predicted_ids == expected
    # Review-facing data and the restored raw response retain the original values.
    assert len(stored_packet["probabilities"]) == 8
    first_probability = stored_packet["probabilities"][0]
    assert {key: value for key, value in first_probability.items() if key != "probability"} == {
        "class_index": 0, "label_id": "target", "label_name": "Target",
        "label": "Target", "label_source": "oracle_output",
    }
    assert first_probability["probability"] == pytest.approx(0.9)
    assert stored_packet["evidence_packet"]["decision"]["label_name"] == "Target"
    restored_classes = stored_packet["oracle_result"]["output"]["class_probabilities"]["classes"]
    expected_classes = [{"class_index": 0, "label_id": "target", "label_name": "Target", "probability": 0.9}, *oracle.extra_probabilities]
    assert [{key: value for key, value in row.items() if key != "probability"} for row in restored_classes] == [
        {key: value for key, value in row.items() if key != "probability"} for row in expected_classes]
    assert [row["probability"] for row in restored_classes] == pytest.approx(
        [row["probability"] for row in expected_classes])

    # Review must be able to pin a sealed model run instead of resolving a
    # potentially different "latest" evidence record for each observation.
    generations = RefinementGenerationRepository(postgres_repo)
    [inference_run] = generations.list_model_inference_runs(
        project_id=env.project_id, population="retained",
    )
    assert inference_run["model_ref"] == ARTIFACT
    assert inference_run["observation_count"] == expected
    pinned_rows = generations.query_outputs(
        project_id=env.project_id, population="retained",
        inference_run_id=inference_run["id"], limit=250,
    )
    assert len(pinned_rows) == expected
    assert {row["model_evidence"]["inference_run_id"] for row in pinned_rows} == {str(inference_run["id"])}
    total, analysis_rows = generations.analysis_rows(
        project_id=env.project_id, population="retained",
        inference_run_id=inference_run["id"], limit=250,
    )
    assert total == len(analysis_rows) == expected

    # Historical rows have no ML-claim spool. Their pointer must still restore
    # full detail when a Review inspector reads the retained output.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.classification_evidence
                SET ml_claim_id=NULL, oracle_result=%s::jsonb,
                    probabilities=%s::jsonb, evidence_packet=%s::jsonb
                WHERE id=%s AND project_id=%s""",
            (json.dumps(stored_packet["oracle_result"]), json.dumps(stored_packet["probabilities"]),
             json.dumps(stored_packet["evidence_packet"]), stored_packet["id"], env.project_id),
        )
        connection.commit()
    archived = HistoricalClassificationEvidenceCompactor(postgres_repo).compact_batch(
        project_id=str(env.project_id), limit=1,
    )
    assert archived.compacted_rows == 1
    historical_detail = RefinementGenerationRepository(postgres_repo).get_output(
        stored_packet["versioned_observation_id"], project_id=env.project_id, include_context=True,
    )
    assert historical_detail["model_evidence"]["evidence"]["prototype"]["similarities"] == (
        oracle.prototype_similarity["similarities"]
    )


def test_zero_output_job_completes_without_oracle_contact(postgres_repo, tmp_path):
    env, preset = _setup(postgres_repo, tmp_path)
    settings = _settings()
    settings["ml_evidence"] = {"enabled": True, "model_ref": ARTIFACT,
                               "model_fingerprint_sha256": PIN}
    revision = ProcessingPresetService(env.context).add_revision(
        project_id=env.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="ml-zero-test")
    asset = postgres_repo.get_asset(env.asset_id, project_id=env.project_id)
    Path(asset["path"]).write_bytes(b"not-a-decodable-video")
    payload = Path(asset["path"]).read_bytes()
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET checksum=%s,size_bytes=%s WHERE id=%s",
            ("sha256:" + hashlib.sha256(payload).hexdigest(), len(payload), env.asset_id),
        )
        connection.commit()
    population = ProcessingPopulationService(postgres_repo)
    submission = population.submit(project_id=env.project_id, request_id=str(uuid4()), request={
        "operation": "preset", "preset_revision_id": str(revision["id"]),
        "selection": {"mode": "explicit", "asset_ids": [env.asset_id]}})
    director = ProcessingSubmissionService(env.context)
    assert director.dispatch(limit=1) == 1
    assert director.dispatch(limit=1) == 1
    [child] = population.status(project_id=env.project_id,
                                submission_id=str(submission["id"]))["child_runs"]
    oracle = FakeOracle()
    env.context.oracle = oracle
    Worker(env.context, default_handler_registry(), worker_id="recipe-ml-zero-test").run_once(
        stages=[PipelineStage.SEGMENT])
    job = postgres_repo.get_job(str(child["id"]), project_id=env.project_id)
    assert job["status"] == "succeeded", job.get("error_message")
    assert job["result"]["completion"] == "completed_with_warning_no_valid_outputs"
    assert oracle.catalog_calls == oracle.predict_calls == 0
    ml_job_id = job["result"]["ml_evidence"]["consumer_job_id"]
    Worker(env.context, default_handler_registry(), worker_id="recipe-ml-zero-consumer-test").run_once(
        stages=[PipelineStage.CLASSIFY]
    )
    ml_job = postgres_repo.get_job(ml_job_id, project_id=env.project_id)
    assert ml_job["status"] == "succeeded", ml_job.get("error_message")
    assert oracle.catalog_calls == oracle.predict_calls == 0
    assert ml_job["result"]["status"] == "complete"


def test_ml_only_suffix_reuses_analysis_and_exact_evidence(postgres_repo, tmp_path):
    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)

    def run(revision_id, worker_id):
        snapshot = population._preset_snapshot(env.project_id, str(revision_id))
        job = queue_asset(
            env.context, project_id=env.project_id,
            asset=postgres_repo.get_asset(env.asset_id, project_id=env.project_id),
            snapshot=snapshot, request_id=str(uuid4()), actor={},
        )
        Worker(env.context, default_handler_registry(), worker_id=worker_id).run_once(
            stages=[PipelineStage.SEGMENT]
        )
        return postgres_repo.get_job(str(job["id"]), project_id=env.project_id)

    analysis = run(preset["current_revision"]["id"], "reuse-analysis")
    assert analysis["status"] == "succeeded", analysis.get("error_message")
    generation_repository = RefinementGenerationRepository(postgres_repo)
    original_observations = generation_repository.query_outputs(
        project_id=env.project_id, population="retained", limit=250,
    )
    original_ids = {str(row["id"]) for row in original_observations}
    assert original_ids
    original_preference = RefinementProfileRepository(postgres_repo).preferred(
        project_id=env.project_id, asset_id=env.asset_id,
    )
    label = postgres_repo.create_curation_label(
        project_id=env.project_id, name="reuse-preserved",
    )
    annotation = ObservationAnnotationRepository(postgres_repo).assign(
        project_id=env.project_id,
        observation_id=str(original_observations[0]["id"]),
        label_id=str(label["id"]),
        expected_current_id=None,
        actor_user_id=None,
        actor_username="ml-reuse-test",
    )
    settings = _settings()
    settings["ml_evidence"] = {
        "enabled": True, "model_ref": ARTIFACT,
        "model_fingerprint_sha256": PIN,
    }
    revision = ProcessingPresetService(env.context).add_revision(
        project_id=env.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="ml-reuse-test",
    )
    oracle = FakeOracle()
    env.context.oracle = oracle
    ml_job = run(revision["id"], "reuse-ml-suffix")
    assert ml_job["status"] == "succeeded", ml_job.get("error_message")
    assert ml_job["result"]["generation_id"] == ml_job["payload"]["registered_preset_recipe"]["reuse"]["generation_id"]
    assert ml_job["result"]["executed_stages"] == []
    assert not ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(
        str(ml_job["id"]), project_id=env.project_id
    )
    ml_consumer_id = ml_job["result"]["ml_evidence"]["consumer_job_id"]
    Worker(env.context, default_handler_registry(), worker_id="reuse-ml-consumer").run_once(
        stages=[PipelineStage.CLASSIFY]
    )
    ml_consumer = postgres_repo.get_job(ml_consumer_id, project_id=env.project_id)
    assert ml_consumer["status"] == "succeeded", ml_consumer.get("error_message")
    first_run_id = ml_consumer["result"]["inference_run_id"]
    calls = oracle.predict_calls
    repeated = run(revision["id"], "reuse-exact-evidence")
    assert repeated["status"] == "succeeded", repeated.get("error_message")
    assert oracle.predict_calls == calls
    assert repeated["result"]["ml_evidence"]["inference_run_id"] == first_run_id
    assert "ml_evidence" in repeated["result"]["reused_stages"]
    assert {
        str(row["id"]) for row in generation_repository.query_outputs(
            project_id=env.project_id, population="retained", limit=250,
        )
    } == original_ids
    current_annotations = ObservationAnnotationRepository(postgres_repo).list_for_observation(
        str(original_observations[0]["id"]), project_id=env.project_id,
    )
    assert [str(row["id"]) for row in current_annotations if row["is_current"]] == [
        str(annotation["id"])
    ]
    assert RefinementProfileRepository(postgres_repo).preferred(
        project_id=env.project_id, asset_id=env.asset_id,
    ) == original_preference

    # A run-level complete flag is insufficient: damaged evidence coverage
    # must force a new exact ML pass over the retained ROI population.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""DELETE FROM {postgres_repo.schema}.classification_evidence
                WHERE id=(SELECT id FROM {postgres_repo.schema}.classification_evidence
                          WHERE project_id=%s AND inference_run_id=%s LIMIT 1)""",
            (env.project_id, first_run_id),
        )
        connection.commit()
    repaired = run(revision["id"], "reuse-repair-evidence")
    assert repaired["status"] == "succeeded", repaired.get("error_message")
    repaired_consumer_id = repaired["result"]["ml_evidence"]["consumer_job_id"]
    Worker(env.context, default_handler_registry(), worker_id="reuse-repair-consumer").run_once(
        stages=[PipelineStage.CLASSIFY]
    )
    repaired_consumer = postgres_repo.get_job(repaired_consumer_id, project_id=env.project_id)
    assert repaired_consumer["status"] == "succeeded", repaired_consumer.get("error_message")
    assert oracle.predict_calls > calls
    assert repaired_consumer["result"]["inference_run_id"] != first_run_id


def test_preset_classification_reads_retained_mask_only_when_declared(monkeypatch):
    from types import SimpleNamespace
    from Pelagia.services import preset_ml_evidence

    image = np.arange(12, dtype=np.uint8).reshape(3, 4)
    mask = np.zeros_like(image)
    mask[1, 2] = 255
    descriptor = {
        "payload_ref": "mask-object", "sha256": "a" * 64, "encoding": "raw",
        "format": "raw_ndarray_c_order", "dtype": "|u1", "shape": [3, 4],
        "byte_count": 12, "payload_byte_count": 12,
    }
    observation = {
        "id": "roi", "bbox_x": 11, "bbox_y": 21, "bbox_w": 2, "bbox_h": 2,
        "crop_bbox_x": 10, "crop_bbox_y": 20, "crop_bbox_w": 4, "crop_bbox_h": 3,
        "metadata": {"recipe_product_descriptors": {"mask": descriptor}},
    }
    store = object()
    service = PresetMlEvidenceService(SimpleNamespace(repository=SimpleNamespace(hot_store=store, schema="test")))
    reads = []

    def read_array(selected_store, stored, **kwargs):
        assert selected_store is store and kwargs["trusted_metadata"]
        reads.append(stored.payload_ref)
        return mask

    monkeypatch.setattr(preset_ml_evidence, "read_array", read_array)
    image_only, _ = service._classification_inputs({}, "survey", observation, image)
    assert list(image_only) == ["image"]
    assert reads == []
    inputs, metadata = service._classification_inputs(
        {"optional_inputs": ["refined_mask"]}, "survey", observation, image,
    )
    np.testing.assert_array_equal(inputs["image"], image[1:3, 1:3])
    np.testing.assert_array_equal(inputs["refined_mask"], [[0, 1], [0, 0]])
    assert reads == ["mask-object"]
    assert metadata["refined_mask"] == "aligned_to_frame_bbox"
