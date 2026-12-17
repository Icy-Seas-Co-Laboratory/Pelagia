import hashlib
import numpy as np
import pytest
from oracle_data_contracts.inference_v2 import InferenceItem as V2InferenceItem

from Pelagia.config import CoreConfig
from Pelagia.domain import DetectionRecord, FrameRecord, PipelineStage
from Pelagia.processing.frame_model import FrameData
from Pelagia.processing.detection_refinement import RoiRefinementPrediction
from Pelagia.processing.oracle_client import OracleUnavailableError
from Pelagia.services.context import AppContext
from Pelagia.storage.postgres import RefinementPublicationLeaseLost
from Pelagia.workers.handlers import (
    HandlerRegistry,
    background_frames_handler,
    classification_handler,
    default_handler_registry,
    extract_frames_handler,
    preprocess_frames_handler,
    roi_detection_handler,
    roi_refinement_handler,
    _store_embedding_payloads,
)
from Pelagia.workers.worker import Worker
from Pelagia.workers.memory import MemoryAvailability
from Pelagia.workers.progress import JobLeaseLost, JobPauseRequested, JobProgressReporter
from Pelagia.workers.runtime import worker_runtime_profile


class FakeRepository:
    def __init__(self):
        self.assets = {
            "asset-1": {
                "id": "asset-1",
                "path": "/tmp/source.avi",
                "collections": ["test"],
            }
        }
        self.claimed_jobs = []
        self.completed = []
        self.failures = []
        self.created_jobs = []
        self.successor_dispatches = []
        self.materialized_dispatches = []
        self.replaced_detections = []
        self.replace_detection_options = []
        self.refined_detections = []
        self.refinement_publication_claims = []
        self.background_calls = []
        self.touches = []
        self.requeued = 0
        self.progress_updates = []
        self.frame_status_rows = []
        self.frame_stage_status_updates = []
        self.frame_status_count_refreshes = []
        self.processing_status_snapshot_touches = []
        self.frames_with_background = set()
        self.shutdown_requested = False
        self.project_calls = []
        self.heartbeats = []
        self.job_control = {"status": "leased", "control_reason": None}
        self.paused_jobs = []
        self.deferred_jobs = []
        self.oracle_batches = []
        self.finalized_oracle_batches = []
        self.candidate_seed_queries = []

    def list_classification_inference_batches(self, **kwargs):
        return list(self.oracle_batches)

    def reserve_classification_inference_batch(self, **kwargs):
        self.oracle_batches.append(kwargs)
        return kwargs

    def complete_classification_inference_batch(self, **kwargs):
        return kwargs

    def finalize_classification_inference_batch(self, **kwargs):
        self.finalized_oracle_batches.append(kwargs)
        self.complete_classification_inference_batch(
            **{key: kwargs[key] for key in (
                "project_id", "inference_run_id", "request_id", "results"
            )}
        )
        results_by_item = {
            str(result["item_id"]): result for result in kwargs["results"]
        }
        for batch in self.oracle_batches:
            if batch["request_id"] != kwargs["request_id"]:
                continue
            for item in batch["items"]:
                result = results_by_item.get(str(item["item_id"]))
                if result is not None and item.get("status") != "succeeded":
                    item["status"] = result["status"]
        for method_name, context_key, records_key in (
            ("store_classification_evidence_batch", "classification_context", "classification_records"),
            ("store_embedding_evidence_batch", "embedding_context", "embedding_records"),
            ("store_clustering_evidence_batch", "clustering_context", "clustering_records"),
        ):
            records = kwargs.get(records_key) or []
            method = getattr(self, method_name, None)
            if records and callable(method):
                method(
                    evidence_context=kwargs[context_key],
                    records=records,
                    batch_request_id=kwargs["request_id"],
                )
        return kwargs

    def get_asset(self, asset_id, **kwargs):
        self.project_calls.append(("get_asset", kwargs.get("project_id")))
        return self.assets.get(asset_id)

    def get_project(self, project_id):
        return {"id": project_id, "kvstore_root_path": None}

    def claim_jobs(self, worker_id, stages=None):
        return list(self.claimed_jobs)

    def complete_job(self, job_id, result=None, **kwargs):
        self.completed.append((job_id, result))
        return {"id": job_id, "status": "succeeded", "result": result}

    def record_failure(self, job_id, error_message, retryable=True, **kwargs):
        self.failures.append((job_id, error_message, retryable))
        return {"id": job_id, "status": "queued", "error_message": error_message}

    def create_job(self, stage, **kwargs):
        job = {"id": "segment-job-1", "stage": stage.value, **kwargs}
        self.created_jobs.append(job)
        return job

    def enqueue_successor_dispatch(self, **kwargs):
        dispatch = {"id": "segment-dispatch-1", **kwargs}
        self.successor_dispatches.append(dispatch)
        return dispatch

    def materialize_pending_dispatches(self, *, parent_job_id=None, **kwargs):
        self.materialized_dispatches.append(parent_job_id)
        return {"materialized": 1, "failed": 0}

    def get_job_control(self, job_id, **kwargs):
        return None if self.job_control is None else {"id": job_id, **self.job_control}

    def finalize_paused_job(self, job_id, **kwargs):
        self.paused_jobs.append((job_id, kwargs))
        self.job_control = None
        return {"id": job_id, "status": "paused"}

    def defer_unstarted_job(self, job_id, **kwargs):
        self.deferred_jobs.append((job_id, kwargs))
        return {"id": job_id, "status": "queued"}

    def update_job_progress(self, job_id, progress, summary=None, log_message=None, **kwargs):
        self.progress_updates.append(
            {
                "job_id": job_id,
                "progress": progress,
                "summary": summary,
                "log_message": log_message,
            }
        )
        return {"id": job_id, "progress": progress}

    def ensure_frame_status_rows(self, **kwargs):
        self.frame_status_rows.append(kwargs)
        return len(kwargs.get("frame_ids") or [])

    def upsert_frame_stage_status(self, **kwargs):
        self.frame_stage_status_updates.append(kwargs)
        return len(kwargs.get("frame_ids") or [])

    def refresh_frame_status_counts(self, **kwargs):
        self.frame_status_count_refreshes.append(kwargs)
        return len(kwargs.get("frame_ids") or [])

    def touch_processing_status_snapshot(self, **kwargs):
        self.processing_status_snapshot_touches.append(kwargs)
        return {"status_version": len(self.processing_status_snapshot_touches)}

    def list_frames(self, asset_id, **kwargs):
        self.project_calls.append(("list_frames", kwargs.get("project_id")))
        return [{"id": "frame-1", "asset_id": asset_id, "frame_index": 1, **kwargs}]

    def get_frame_record(self, frame_id, **kwargs):
        self.project_calls.append(("get_frame_record", kwargs.get("project_id")))
        if frame_id != "frame-1":
            return None
        return FrameRecord(
            id="frame-1",
            run_id="run-1",
            asset_id="asset-1",
            frame_index=1,
            width=4,
            height=4,
            kvstore_hash="kvstore-key",
            preview_thumbhash=b"thumb",
            background_kvstore_hash=(
                "background-key" if frame_id in self.frames_with_background else None
            ),
            background_payload_ref=(
                "background-key" if frame_id in self.frames_with_background else None
            ),
            background_payload_encoding=(
                "raw" if frame_id in self.frames_with_background else None
            ),
            background_payload_format=(
                "raw_ndarray_c_order" if frame_id in self.frames_with_background else None
            ),
            background_payload_dtype=(
                "float32" if frame_id in self.frames_with_background else None
            ),
            background_payload_shape=(
                [4, 4] if frame_id in self.frames_with_background else []
            ),
        )

    def get_frame_records(self, frame_ids, **kwargs):
        return [
            record
            for frame_id in frame_ids
            if (record := self.get_frame_record(frame_id, **kwargs)) is not None
        ]

    def replace_frame_detections(self, run_id, frame_ids, detections, **kwargs):
        self.project_calls.append(("replace_frame_detections", kwargs.get("project_id")))
        self.replace_detection_options.append(kwargs)
        rows = [
            {"id": f"det-{index}", "frame_id": detection.frame_id}
            for index, detection in enumerate(detections, start=1)
        ]
        self.replaced_detections.append((run_id, frame_ids, detections))
        return rows

    def get_detection(self, detection_id, **kwargs):
        self.project_calls.append(("get_detection", kwargs.get("project_id")))
        if detection_id not in {"det-1", "det-no-roi"}:
            return None
        roi = np.array([[0, 20], [40, 80]], dtype=np.uint8)
        mask = np.array([[0, 255], [255, 0]], dtype=np.uint8)
        return {
            "id": detection_id,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "frame_id": "frame-1",
            "roi_index": 1,
            "bbox_x": 0,
            "bbox_y": 0,
            "bbox_w": 2,
            "bbox_h": 2,
            "crop_bbox_x": 0,
            "crop_bbox_y": 0,
            "crop_bbox_w": 2,
            "crop_bbox_h": 2,
            "area": 2,
            "perimeter": 4,
            "major_axis_length": 2,
            "minor_axis_length": 2,
            "min_gray_value": 20,
            "mean_gray_value": 30,
            "roi_payload": None if detection_id == "det-no-roi" else roi.tobytes(order="C"),
            "mask_payload": mask.tobytes(order="C"),
            "roi_encoding": "raw",
            "roi_format": "raw_ndarray_c_order",
            "roi_dtype": "uint8",
            "roi_shape": [2, 2],
            "mask_encoding": "raw",
            "mask_format": "raw_ndarray_c_order",
            "mask_dtype": "uint8",
            "mask_shape": [2, 2],
            "metadata": {},
        }

    def get_detections(self, detection_ids, **kwargs):
        self.project_calls.append(("get_detections", kwargs.get("project_id")))
        return [
            row
            for detection_id in detection_ids
            if (row := self.get_detection(detection_id, **kwargs)) is not None
        ]

    def get_frame_candidate_seed_records(self, frame_ids, **kwargs):
        self.candidate_seed_queries.append((list(frame_ids), kwargs.get("project_id")))
        return [
            self.get_detection("det-1", **kwargs)
            for frame_id in frame_ids
            if frame_id == "frame-1"
        ]

    def upsert_refined_detections(
        self,
        refined_detections,
        *,
        job_id=None,
        project_id=None,
        worker_id=None,
        lease_token=None,
    ):
        self.project_calls.append(("upsert_refined_detections", project_id))
        self.refinement_publication_claims.append((worker_id, lease_token))
        rows = []
        for candidate_detection_id, detection in refined_detections:
            row = {
                "id": f"refined-{candidate_detection_id}",
                "candidate_detection_id": candidate_detection_id,
                "job_id": job_id,
                "run_id": detection.run_id,
                "frame_id": detection.frame_id,
                "roi_index": detection.roi_index,
                "metadata": detection.metadata,
            }
            rows.append(row)
        self.refined_detections.append(refined_detections)
        return rows

    def touch_worker(self, worker_id, **kwargs):
        row = {"worker_id": worker_id, **kwargs}
        self.touches.append(row)
        return row

    def get_worker_session(self, worker_id):
        return {"worker_id": worker_id, "shutdown_requested": self.shutdown_requested}

    def requeue_expired_jobs(self):
        self.requeued += 1
        return {"queued": 0, "dead_lettered": 0}

    def heartbeat(self, worker_id, job_id, **kwargs):
        self.heartbeats.append((worker_id, job_id))
        return {"id": job_id, "worker_id": worker_id, "status": "leased"}


class FakeOracle:
    method_name = "oracle_builder:test-refiner"

    def refine_batch(self, inputs):
        return [
            RoiRefinementPrediction(
                mask=np.asarray(item.candidate_mask),
                metadata={"oracle_model": {"artifact_id": "artifact-test"}},
            )
            for item in inputs
        ]


def make_context(repository, *, min_available_memory_fraction=0.0):
    # Most worker tests exercise job behavior, independent of the host running
    # pytest. Memory-admission tests opt into the production threshold below.
    config = CoreConfig()
    config.queue.min_available_memory_fraction = min_available_memory_fraction
    return AppContext(config=config, repository=repository, kvstore=None, oracle=FakeOracle())


def test_progress_checkpoint_acknowledges_requested_pause():
    repo = FakeRepository()
    repo.job_control = {"status": "leased", "control_reason": "pause_requested:operator"}
    reporter = JobProgressReporter(
        {"id": "job-1", "_worker_id": "worker-1", "_lease_token": "lease-1"},
        make_context(repo),
        stage=PipelineStage.SEGMENT.value,
        unit="frames",
        total=10,
    )

    with pytest.raises(JobPauseRequested):
        reporter.checkpoint()

    assert repo.paused_jobs == [
        ("job-1", {"worker_id": "worker-1", "lease_token": "lease-1"})
    ]
    assert repo.failures == []


def test_worker_lease_heartbeat_passes_fenced_identity_once():
    class StrictHeartbeatRepository:
        def __init__(self):
            self.calls = []

        def heartbeat(self, worker_id, job_id, *, lease_token):
            self.calls.append((worker_id, job_id, lease_token))
            return {"id": job_id, "status": "leased"}

    repository = StrictHeartbeatRepository()
    worker = Worker(
        context=make_context(repository), handlers=HandlerRegistry(), worker_id="worker-1",
    )

    with worker._maintain_job_lease("job-1", "lease-1"):
        pass

    assert repository.calls == [("worker-1", "job-1", "lease-1")]


def test_worker_runtime_profile_requires_explicit_non_mixed_stages():
    with pytest.raises(ValueError, match="explicit stages"):
        worker_runtime_profile(None)
    assert worker_runtime_profile([PipelineStage.SEGMENT]) == "cpu"
    assert worker_runtime_profile([PipelineStage.ROI_REFINEMENT]) == "cpu"
    assert worker_runtime_profile([PipelineStage.SEGMENT, PipelineStage.ROI_REFINEMENT]) == "cpu"


def _v2_evidence_oracle(legacy_oracle, *, model_task: str):
    fingerprint = "f" * 64
    outputs = {
        "classification": ["class_probabilities", "primary_decision", "embedding", "embedding_normalized"],
        "embedding": ["embedding", "embedding_normalized"],
        "clustering": ["embedding", "embedding_normalized", "cluster_evidence"],
    }[model_task]

    class Adapter:
        def get_model(self, artifact_id):
            return {"artifact_id": artifact_id, "fingerprint_sha256": fingerprint,
                    "capabilities": {"model_task": model_task, "request_task": "classification",
                                     "output_schema_name": "oracle_builder.inference.v2.image_output",
                                     "output_schema_version": "1.0.0", "default_outputs": outputs}}

        def warm_model(self, artifact_id, pinned):
            assert pinned == fingerprint
            return {"model": {"artifact_id": artifact_id}}

        def prepare_items(self, items, *, request_id):
            return [V2InferenceItem.from_array(item.inputs["image"], item_id=item.item_id,
                                                request_id=request_id) for item in items]

        def predict_batch(self, artifact_id, items, *, fingerprint, task, outputs, request_id):
            assert fingerprint == "f" * 64 and task == "classification"
            assert set(outputs) == set(self.get_model(artifact_id)["capabilities"]["default_outputs"])
            old_rows = legacy_oracle.predict_batch(artifact_id, items)
            prepared = self.prepare_items(items, request_id=request_id)
            result = []
            for old, item in zip(old_rows, prepared, strict=True):
                original = old.result["output"]
                embedding = original.get("embedding")
                normalized = original.get("embedding_normalized", True) if embedding is not None else None
                evidence = original.get("evidence") or {}
                cluster = evidence if model_task == "clustering" else original.get("clustering_evidence")
                output = {
                    "schema_name": "oracle_builder.inference.v2.image_output", "schema_version": "1.0.0",
                    "type": "image_analysis", "model_task": model_task,
                    "class_probabilities": {"classes": original["probabilities"]}
                    if model_task == "classification" else None,
                    "primary_decision": original.get("decision") if model_task == "classification" else None,
                    "embedding": {"values": embedding, "dtype": "float32", "dimension": int(embedding.size),
                                  "normalized": normalized} if embedding is not None else None,
                    "embedding_normalized": normalized,
                    "knn": evidence.get("knn") if model_task == "classification" else None,
                    "prototype_similarity": evidence.get("prototype") if model_task == "classification" else None,
                    "secondary_heads": None, "cluster_evidence": cluster, "diagnostics": None,
                }
                result.append(type("Response", (), {"transport_request_id": request_id, "result": {
                    "request_id": request_id, "item_id": item.item_id, "input_sha256": item.input_sha256,
                    "status": "ok", "result_id": old.result["result_id"], "duration_ms": old.result["execution"]["duration_ms"],
                    "model": {"artifact_id": artifact_id, "artifact_fingerprint": fingerprint,
                              "task": model_task}, "output": output,
                }})())
            return result

    return Adapter()


def test_classification_handler_persists_evidence_without_creating_human_labels():
    repo = FakeRepository()
    stored_evidence = []
    completed_runs = []
    created_runs = []
    repo.create_classification_inference_run = lambda **values: created_runs.append(values) or {
        "id": "inference-run-1"
    }
    repo.count_classification_targets = lambda **values: 1
    padded_roi = np.arange(20, dtype="uint8").reshape(4, 5)
    repo.list_classification_targets = lambda **values: (
        [
            {
                "id": "refined-1",
                "created_at": "2026-01-01T00:00:00+00:00",
                "bbox_x": 12,
                "bbox_y": 21,
                "bbox_w": 2,
                "bbox_h": 2,
                "crop_bbox_x": 10,
                "crop_bbox_y": 20,
                "crop_bbox_w": 5,
                "crop_bbox_h": 4,
                "roi_payload": padded_roi.tobytes(),
                "roi_encoding": "raw",
                "roi_format": "raw_ndarray_c_order",
                "roi_dtype": "uint8",
                "roi_shape": [4, 5],
            }
        ]
        if values.get("after_id") is None
        else []
    )
    repo.prepare_classification_evidence_context = lambda **values: {
        "id": "evidence-context-1",
        **values,
    }
    repo.store_classification_evidence_batch = lambda **values: stored_evidence.append(values) or [
        {"id": "evidence-1"}
    ]
    repo.complete_classification_inference_run = lambda run_id, **values: completed_runs.append(
        (run_id, values)
    ) or {"id": run_id, **values}

    class ClassificationOracle:
        def __init__(self):
            self.calls = 0

        def predict_batch(self, model_ref, items):
            self.calls += 1
            assert model_ref == "classifier"
            assert items[0].resource_type == "refined_detection"
            np.testing.assert_array_equal(
                items[0].inputs["image"],
                np.asarray([[7, 8], [12, 13]], dtype="uint8"),
            )
            assert items[0].metadata["classification_input"] == {
                "policy": "refined_detection_bbox_v1",
                "frame_bbox": [12, 21, 2, 2],
                "stored_crop_bbox": [10, 20, 5, 4],
                "stored_shape": [4, 5],
                "input_shape": [2, 2],
            }
            return [
                type(
                    "Response",
                    (),
                    {
                        "transport_request_id": "transport-1",
                        "result": {
                            "result_id": "result-1",
                            "execution": {"duration_ms": 12.5},
                            "model": {
                                "artifact_id": "00000000-0000-0000-0000-000000000011",
                                "run_id": "00000000-0000-0000-0000-000000000012",
                                "task": "classification",
                            },
                            "output": {
                                "type": "classification",
                                "decision": {"class_index": 0, "label_name": "copepod"},
                                "probabilities": [
                                    {"class_index": 0, "label_name": "copepod", "probability": 0.9},
                                    {"class_index": 1, "label_name": "other", "probability": 0.1},
                                ],
                                "embedding": np.asarray([1.0, 0.0], dtype="float32"),
                                "evidence": {},
                            },
                        },
                    },
                )()
            ]

    class ClassificationKVStore:
        def __init__(self):
            self.payloads = []

        def put_store(self, payload):
            self.payloads.append(payload)
            return "embedding-key"

    kvstore = ClassificationKVStore()
    legacy_oracle = ClassificationOracle()
    context = AppContext(
        config=CoreConfig(), repository=repo, kvstore=kvstore,
        oracle=_v2_evidence_oracle(legacy_oracle, model_task="classification")
    )
    context._project_kvstores["project-1"] = kvstore
    result = classification_handler(
        {
            "id": "job-classify",
            "project_id": "project-1",
            "stage": PipelineStage.CLASSIFY.value,
            "payload": {"model_ref": "classifier", "roi_ids": []},
        },
        context,
    )

    assert result["detection_count"] == 1
    assert result["input_crop_policy"] == "refined_detection_bbox_v1"
    assert created_runs[0]["parameters"]["input_crop_policy"] == "refined_detection_bbox_v1"
    assert created_runs[0]["parameters"]["target_count"] == 1
    stored_record = stored_evidence[0]["records"][0]
    assert stored_record["embedding_payload_ref"] == "embedding-key"
    assert "embedding" not in stored_record["output"]
    assert result["oracle_execution_ms"] == 12.5
    assert result["oracle_average_execution_ms"] == 12.5
    assert {
        "classification.target_database_read",
        "classification.roi_decode",
        "classification.roi_crop",
        "classification.evidence_context_database_write",
        "classification.embedding_serialize",
        "classification.embedding_store",
        "classification.evidence_database_batch_write",
    } <= set(result["timings"]["phases_ms"])
    assert completed_runs[-1][1]["status"] == "complete"
    assert not hasattr(repo, "assign_curation_labels")
    assert repo.progress_updates[-1]["progress"]["total"] == 1

    resumed = classification_handler(
        {
            "id": "job-classify",
            "project_id": "project-1",
            "stage": PipelineStage.CLASSIFY.value,
            "payload": {"model_ref": "classifier", "roi_ids": []},
        },
        context,
    )
    assert resumed["detection_count"] == 1
    assert legacy_oracle.calls == 1
    assert len(stored_evidence) == 1


def test_clustering_handler_persists_cluster_packet_without_classification_labels():
    repo = FakeRepository()
    repo.create_classification_inference_run = lambda **values: {"id": "cluster-run-1", **values}
    repo.count_classification_targets = lambda **values: 1
    repo.list_classification_targets = lambda **values: (
        [{
            "id": "refined-cluster-1",
            "created_at": "2026-01-01T00:00:00+00:00",
            "bbox_x": 0,
            "bbox_y": 0,
            "bbox_w": 2,
            "bbox_h": 2,
            "crop_bbox_x": 0,
            "crop_bbox_y": 0,
            "crop_bbox_w": 2,
            "crop_bbox_h": 2,
            "roi_payload": np.ones((2, 2), dtype="uint8").tobytes(),
            "roi_encoding": "raw",
            "roi_format": "raw_ndarray_c_order",
            "roi_dtype": "uint8",
            "roi_shape": [2, 2],
        }] if values.get("after_id") is None else []
    )
    repo.prepare_clustering_evidence_context = lambda **values: {"id": "cluster-context", **values}
    stored = []
    repo.store_clustering_evidence_batch = lambda **values: stored.append(values) or [{"id": "cluster-evidence-1"}]
    repo.complete_classification_inference_run = lambda run_id, **values: {"id": run_id, **values}

    class ClusteringOracle:
        def predict_batch(self, model_ref, items):
            assert model_ref == "roi-clusters"
            return [type("Response", (), {
                "transport_request_id": "transport-cluster-1",
                "result": {
                    "result_id": "cluster-result-1",
                    "execution": {"duration_ms": 4.0},
                    "model": {
                        "artifact_id": "00000000-0000-0000-0000-000000000021",
                        "run_id": "00000000-0000-0000-0000-000000000022",
                        "task": "clustering",
                    },
                    "output": {
                        "type": "clustering",
                        "embedding": np.asarray([1.0, 0.0], dtype="float32"),
                        "evidence": {
                            "type": "roi_clustering",
                            "decision": {
                                "cluster_index": 1,
                                "cluster_id": "cluster-0001",
                                "similarity": 0.97,
                                "novel": False,
                                "abstained": False,
                            },
                            "clusters": [],
                            "nearest_neighbors": [],
                        },
                    },
                },
            })()]

    class ClusteringKVStore:
        def put_store(self, payload):
            assert payload
            return "cluster-embedding-key"

    kvstore = ClusteringKVStore()
    context = AppContext(
        config=CoreConfig(),
        repository=repo,
        kvstore=kvstore,
        oracle=_v2_evidence_oracle(ClusteringOracle(), model_task="clustering"),
    )
    context._project_kvstores["project-1"] = kvstore
    result = classification_handler({
        "id": "job-cluster",
        "project_id": "project-1",
        "stage": PipelineStage.CLASSIFY.value,
        "payload": {
            "model_ref": "roi-clusters",
            "evidence_kind": "clustering",
            "roi_ids": [],
        },
    }, context)

    assert result["evidence_kind"] == "clustering"
    assert stored[0]["records"][0]["evidence_packet"]["decision"]["cluster_id"] == "cluster-0001"
    assert stored[0]["records"][0]["embedding_payload_ref"] == "cluster-embedding-key"


def test_embedding_storage_batches_payloads_and_preserves_reference_order():
    class BatchStore:
        def __init__(self):
            self.batches = []

        def put_many(self, payloads):
            batch = list(payloads)
            self.batches.append(batch)
            return [f"ref-{payload.decode()}" for payload in batch]

    store = BatchStore()
    payloads = [str(index).encode() for index in range(251)]

    assert _store_embedding_payloads(store, payloads) == [f"ref-{index}" for index in range(251)]
    assert [len(batch) for batch in store.batches] == [250, 1]


def test_classification_batches_embeddings_and_maps_refs_to_derived_cluster_records():
    repo = FakeRepository()
    repo.create_classification_inference_run = lambda **values: {"id": "multi-run", **values}
    rows = [
        {
            "id": f"refined-{index}", "created_at": f"2026-01-0{index}T00:00:00+00:00",
            "bbox_x": 0, "bbox_y": 0, "bbox_w": 2, "bbox_h": 2,
            "crop_bbox_x": 0, "crop_bbox_y": 0, "crop_bbox_w": 2, "crop_bbox_h": 2,
            "roi_payload": np.full((2, 2), index, dtype="uint8").tobytes(),
            "roi_encoding": "raw", "roi_format": "raw_ndarray_c_order",
            "roi_dtype": "uint8", "roi_shape": [2, 2],
        }
        for index in (1, 2)
    ]
    repo.list_classification_targets = lambda **values: [] if values.get("after_id") else rows
    repo.prepare_classification_evidence_context = lambda **values: {"id": "class-context", **values}
    repo.prepare_clustering_evidence_context = lambda **values: {"id": "cluster-context", **values}
    repo.complete_classification_inference_run = lambda run_id, **values: {"id": run_id, **values}

    class MultiOracle:
        def predict_batch(self, _model_ref, items):
            return [type("Response", (), {"result": {
                "result_id": f"result-{index}", "execution": {"duration_ms": 1.0},
                "model": {"artifact_id": "unused", "task": "classification"},
                "output": {
                    "type": "classification", "decision": {"class_index": 0},
                    "probabilities": [{"class_index": 0, "probability": 1.0}],
                    "embedding": np.asarray([float(index), 0.0], dtype="float32"),
                    "clustering_evidence": {"decision": {"cluster_id": f"cluster-{index}"}},
                },
            }})() for index, _ in enumerate(items, start=1)]

    class BatchStore:
        def __init__(self):
            self.batches = []

        def put_many(self, payloads):
            batch = list(payloads)
            self.batches.append(batch)
            return [f"embedding-ref-{index}" for index in range(1, len(batch) + 1)]

    store = BatchStore()
    context = AppContext(config=CoreConfig(), repository=repo, kvstore=store,
                         oracle=_v2_evidence_oracle(MultiOracle(), model_task="classification"))
    context._project_kvstores["project-1"] = store

    classification_handler({
        "id": "job-multi", "project_id": "project-1", "stage": PipelineStage.CLASSIFY.value,
        "payload": {"model_ref": "classifier", "roi_ids": []},
    }, context)

    assert [len(batch) for batch in store.batches] == [2]
    finalized = repo.finalized_oracle_batches[0]
    assert [record["embedding_payload_ref"] for record in finalized["classification_records"]] == [
        "embedding-ref-1", "embedding-ref-2"
    ]
    assert [record["embedding_payload_ref"] for record in finalized["clustering_records"]] == [
        "embedding-ref-1", "embedding-ref-2"
    ]


def test_embedding_batch_failure_does_not_finalize_evidence():
    repo = FakeRepository()
    repo.create_classification_inference_run = lambda **values: {"id": "failed-store-run", **values}
    row = {
        "id": "refined-1", "created_at": "2026-01-01T00:00:00+00:00",
        "bbox_x": 0, "bbox_y": 0, "bbox_w": 2, "bbox_h": 2,
        "crop_bbox_x": 0, "crop_bbox_y": 0, "crop_bbox_w": 2, "crop_bbox_h": 2,
        "roi_payload": np.ones((2, 2), dtype="uint8").tobytes(),
        "roi_encoding": "raw", "roi_format": "raw_ndarray_c_order",
        "roi_dtype": "uint8", "roi_shape": [2, 2],
    }
    repo.list_classification_targets = lambda **values: [] if values.get("after_id") else [row]
    repo.prepare_embedding_evidence_context = lambda **values: {"id": "embedding-context", **values}
    repo.complete_classification_inference_run = lambda run_id, **values: {"id": run_id, **values}

    class EmbeddingOracle:
        def predict_batch(self, _model_ref, _items):
            return [type("Response", (), {"result": {
                "result_id": "result-1", "execution": {"duration_ms": 1.0},
                "model": {"artifact_id": "unused", "task": "embedding"},
                "output": {"type": "embedding", "embedding": np.asarray([1.0], dtype="float32"),
                           "embedding_normalized": True},
            }})()]

    class FailedBatchStore:
        def put_many(self, _payloads):
            raise RuntimeError("batch write failed")

    store = FailedBatchStore()
    context = AppContext(config=CoreConfig(), repository=repo, kvstore=store,
                         oracle=_v2_evidence_oracle(EmbeddingOracle(), model_task="embedding"))
    context._project_kvstores["project-1"] = store

    with pytest.raises(RuntimeError, match="batch write failed"):
        classification_handler({
            "id": "job-failed-store", "project_id": "project-1", "stage": PipelineStage.CLASSIFY.value,
            "payload": {"model_ref": "embedder", "evidence_kind": "embedding", "roi_ids": []},
        }, context)
    assert repo.finalized_oracle_batches == []


def test_classification_oracle_outage_leaves_inference_run_nonterminal():
    repo = FakeRepository()
    completed_runs = []
    repo.create_classification_inference_run = lambda **values: {"id": "outage-run", **values}
    repo.count_classification_targets = lambda **values: 1
    repo.list_classification_targets = lambda **values: ([{
        "id": "refined-outage", "created_at": "2026-01-01T00:00:00+00:00",
        "bbox_x": 0, "bbox_y": 0, "bbox_w": 2, "bbox_h": 2,
        "crop_bbox_x": 0, "crop_bbox_y": 0, "crop_bbox_w": 2, "crop_bbox_h": 2,
        "roi_payload": np.ones((2, 2), dtype="uint8").tobytes(),
        "roi_encoding": "raw", "roi_format": "raw_ndarray_c_order",
        "roi_dtype": "uint8", "roi_shape": [2, 2],
    }] if values.get("after_id") is None else [])
    repo.complete_classification_inference_run = lambda run_id, **values: completed_runs.append(
        (run_id, values)
    )

    class UnavailableOracle:
        def predict_batch(self, model_ref, items):
            raise OracleUnavailableError("Oracle Builder request failed: connection refused")

    context = AppContext(
        config=CoreConfig(), repository=repo,
        oracle=_v2_evidence_oracle(UnavailableOracle(), model_task="classification"),
    )
    with pytest.raises(OracleUnavailableError):
        classification_handler({
            "id": "job-outage", "project_id": "project-1",
            "stage": PipelineStage.CLASSIFY.value,
            "payload": {"model_ref": "classifier", "roi_ids": []},
        }, context)

    assert completed_runs == []
    assert all(
        (row["progress"].get("current") or {}).get("phase") != "failed"
        for row in repo.progress_updates
    )


def test_embedding_handler_persists_embedding_product_without_cluster_evidence():
    repo = FakeRepository()
    repo.create_classification_inference_run = lambda **values: {"id": "embedding-run-1", **values}
    repo.count_classification_targets = lambda **values: 1
    repo.list_classification_targets = lambda **values: ([{
        "id": "refined-embedding-1", "created_at": "2026-01-01T00:00:00+00:00",
        "bbox_x": 0, "bbox_y": 0, "bbox_w": 2, "bbox_h": 2,
        "crop_bbox_x": 0, "crop_bbox_y": 0, "crop_bbox_w": 2, "crop_bbox_h": 2,
        "roi_payload": np.ones((2, 2), dtype="uint8").tobytes(),
        "roi_encoding": "raw", "roi_format": "raw_ndarray_c_order",
        "roi_dtype": "uint8", "roi_shape": [2, 2],
    }] if values.get("after_id") is None else [])
    repo.prepare_embedding_evidence_context = lambda **values: {"id": "embedding-context", **values}
    stored = []
    repo.store_embedding_evidence_batch = lambda **values: stored.append(values) or [{"id": "embedding-evidence-1"}]
    repo.complete_classification_inference_run = lambda run_id, **values: {"id": run_id, **values}

    class EmbeddingOracle:
        def predict_batch(self, model_ref, items):
            assert model_ref == "roi-embedding"
            return [type("Response", (), {"transport_request_id": "transport-embedding-1", "result": {
                "result_id": "embedding-result-1", "execution": {"duration_ms": 4.0},
                "model": {"artifact_id": "00000000-0000-0000-0000-000000000031", "run_id": "00000000-0000-0000-0000-000000000032", "task": "embedding"},
                "output": {"type": "embedding", "embedding": np.asarray([1.0, 0.0], dtype="float32"), "embedding_normalized": True},
            }})()]

    class EmbeddingKVStore:
        def put_store(self, payload):
            assert payload
            self.payload = payload
            return "embedding-key"

    kvstore = EmbeddingKVStore()
    context = AppContext(config=CoreConfig(), repository=repo, kvstore=kvstore,
                         oracle=_v2_evidence_oracle(EmbeddingOracle(), model_task="embedding"))
    context._project_kvstores["project-1"] = kvstore
    result = classification_handler({
        "id": "job-embedding", "project_id": "project-1", "stage": PipelineStage.CLASSIFY.value,
        "payload": {"model_ref": "roi-embedding", "evidence_kind": "embedding", "roi_ids": []},
    }, context)

    assert result["evidence_kind"] == "embedding"
    assert result["detection_count"] == 1
    assert stored[0]["records"][0]["embedding_payload_ref"] == "embedding-key"
    digest = hashlib.sha256(kvstore.payload).hexdigest()
    assert stored[0]["records"][0]["embedding_sha256"] == digest
    assert stored[0]["records"][0]["oracle_result"]["output_packet"]["embedding"]["sha256"] == digest
    assert stored[0]["records"][0]["embedding_normalized"] is True


def test_extract_frames_handler_ingests_registered_asset(monkeypatch):
    repo = FakeRepository()
    repo.assets["asset-1"]["kind"] = "video"
    repo.assets["asset-1"]["metadata"] = {
        "analysis": "generated",
        "source_scan_mode": "line_scan",
        "source_foreground_polarity": "dark",
        "source": "asset",
        "line_scan_geometry": {"scan_axis": "y"},
    }
    context = make_context(repo)
    calls = []

    def fake_ingest_video_file(*args, **kwargs):
        calls.append((args, kwargs))
        return [{"id": 10}, {"id": 11}]

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        fake_ingest_video_file,
    )

    job = {
        "id": "job-1",
        "stage": PipelineStage.EXTRACT_FRAMES.value,
        "run_id": "run-1",
        "asset_id": "asset-1",
        "payload": {
            "n_tile": 1,
            "metadata": {"source": "test"},
        },
    }

    result = extract_frames_handler(job, context)
    timings = result.pop("timings")

    assert result == {
        "stage": PipelineStage.EXTRACT_FRAMES.value,
        "project_id": None,
        "run_id": "run-1",
        "asset_id": "asset-1",
        "source_path": "/tmp/source.avi",
        "frame_count": 2,
        "frame_ids": [10, 11],
        "reported_source_frame_count": None,
        "decoded_source_frame_count": 2,
        "warnings": [],
    }
    assert timings["schema_version"] == 1
    assert timings["unit_count"] == 2

    args, kwargs = calls[0]
    assert args == ("/tmp/source.avi",)
    assert kwargs["n_tile"] == 1
    assert kwargs["context"] is context
    assert kwargs["run_id"] == "run-1"
    assert kwargs["asset_id"] == "asset-1"
    assert "flatfield_correction" not in kwargs
    assert "flatfield_q" not in kwargs
    assert "flatfield_axis" not in kwargs
    assert "flatfield_maximum_value" not in kwargs
    assert kwargs["adaptive_background_subtraction"] is False
    assert kwargs["adaptive_background_period"] == 50
    assert kwargs["apply_mask"] is False
    assert kwargs["mask_path"] is None
    assert kwargs["metadata"]["source"] == "test"
    assert kwargs["metadata"]["analysis"] == "generated"
    assert kwargs["metadata"]["source_scan_mode"] == "line_scan"
    assert kwargs["metadata"]["source_foreground_polarity"] == "dark"
    assert kwargs["metadata"]["line_scan_geometry"] == {"scan_axis": "y"}
    assert kwargs["metadata"]["collections"] == ["test"]
    assert kwargs["metadata"]["worker_job_id"] == "job-1"


def test_extract_frames_handler_rejects_stored_tiled_job():
    repo = FakeRepository()
    context = make_context(repo)

    with pytest.raises(ValueError, match="Stored extract-frames job requests n_tile=2"):
        extract_frames_handler(
            {
                "id": "job-legacy-tile",
                "stage": PipelineStage.EXTRACT_FRAMES.value,
                "run_id": "run-1",
                "asset_id": "asset-1",
                "payload": {"n_tile": 2},
            },
            context,
        )


def test_extract_frames_handler_reports_video_ingest_progress(monkeypatch):
    repo = FakeRepository()
    repo.assets["asset-1"]["kind"] = "video"
    context = make_context(repo)

    def fake_ingest_video_file(*args, **kwargs):
        progress_callback = kwargs["progress_callback"]
        progress_callback(
            {
                "event": "video_opened",
                "filename": "source.avi",
                "source_frame_count": 50,
                "source_frames_read": 0,
                "stored_tile_count": 0,
                "n_tile": 5,
                "estimated_tile_count": 10,
                "fps": 20.0,
            }
        )
        progress_callback(
            {
                "event": "tile_stored",
                "filename": "source.avi",
                "source_frame_count": 50,
                "source_frames_read": 25,
                "source_frame_start": 21,
                "source_frame_end": 25,
                "stored_tile_count": 5,
                "tile_number": 5,
                "n_tile": 5,
                "estimated_tile_count": 10,
                "fps": 20.0,
            }
        )
        return [
            {"id": "tile-1"},
            {"id": "tile-2"},
            {"id": "tile-3"},
            {"id": "tile-4"},
            {"id": "tile-5"},
        ]

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        fake_ingest_video_file,
    )

    result = extract_frames_handler(
        {
            "id": "job-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"n_tile": 1},
        },
        context,
    )

    assert result["frame_count"] == 5
    assert result["reported_source_frame_count"] == 50
    assert result["decoded_source_frame_count"] == 25
    assert result["warnings"] == [
        "Video container reported 50 source frames, but decoding produced 25; "
        "the decoded frame population was preserved."
    ]
    progress_payloads = [update["progress"] for update in repo.progress_updates]
    assert progress_payloads[0]["completed"] == 0
    assert any(payload["completed"] == 25 for payload in progress_payloads)
    assert progress_payloads[-1]["completed"] == 50
    assert progress_payloads[-1]["total"] == 50
    assert progress_payloads[-1]["secondary"]["stored_frame_count"] == 5
    mid_progress = next(payload for payload in progress_payloads if payload["completed"] == 25)
    assert mid_progress["unit"] == "frames"
    assert mid_progress["current"]["tile_number"] == 5
    assert mid_progress["secondary"]["stored_tile_count"] == 5
    assert mid_progress["secondary"]["estimated_tile_count"] == 10


def test_extract_frames_handler_records_durable_segment_dispatch(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        lambda *args, **kwargs: [{"id": 10}],
    )

    result = extract_frames_handler(
        {
            "id": "job-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "_worker_id": "worker-1",
            "_lease_token": "lease-1",
            "payload": {
                "enqueue_segment": True,
                "padding": 4,
                "roi_encoding": "raw",
            },
        },
        context,
    )

    assert result["segment_dispatch_id"] == "segment-dispatch-1"
    assert repo.created_jobs == []
    assert repo.successor_dispatches[0]["stage"] == PipelineStage.SEGMENT
    assert repo.successor_dispatches[0]["payload"] == {
        "command_type": "segment_frames",
        "command_version": 1,
        "frame_ids": [10],
            "padding": 4,
            "roi_encoding": "raw",
            "small_roi_encoding": "jpg",
            "large_roi_encoding": "jpg",
            "large_roi_min_pixels": 1000,
            "roi_quality": 75,
            "mask_encoding": "zstd",
            "collections": ["test"],
    }
    assert repo.successor_dispatches[0]["depends_on"] == ["job-1"]
    assert repo.successor_dispatches[0]["idempotency_key"] == "legacy-extract-segment:job-1"


def test_preparation_extract_batches_segment_dispatch_by_decoded_bytes_with_stable_identity(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    repo.assets["asset-1"]["kind"] = "video"
    rows = [
        {"id": f"frame-{index}", "payload_shape": [10, 10], "payload_dtype": "uint8"}
        for index in range(3)
    ]
    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        lambda *args, **kwargs: rows,
    )
    monkeypatch.setattr(
        "Pelagia.services.processing_queue.SEGMENT_INPUT_BYTES_PER_JOB", 150,
    )
    monkeypatch.setattr(
        "Pelagia.services.processing_queue.SEGMENT_FRAMES_PER_JOB", 100,
    )
    job = {
        "id": "preparation-root",
        "stage": PipelineStage.EXTRACT_FRAMES.value,
        "run_id": "run-1",
        "asset_id": "asset-1",
        "_worker_id": "worker-1",
        "_lease_token": "lease-1",
        "payload": {
            "n_tile": 1,
            "enqueue_segment": True,
            "preparation_pipeline": "full_frame_extract_segment_v1",
            "segment_options": {"apply_preprocessing": True},
        },
    }

    first = extract_frames_handler(job, context)
    first_dispatches = list(repo.successor_dispatches)
    repo.successor_dispatches.clear()
    second = extract_frames_handler(job, context)
    second_dispatches = list(repo.successor_dispatches)

    assert first["segment_batch_count"] == second["segment_batch_count"] == 3
    assert first["segment_batch_sizes"] == second["segment_batch_sizes"] == [1, 1, 1]
    assert [dispatch["payload"]["frame_ids"] for dispatch in first_dispatches] == [
        ["frame-0"], ["frame-1"], ["frame-2"],
    ]
    assert [dispatch["idempotency_key"] for dispatch in first_dispatches] == [
        dispatch["idempotency_key"] for dispatch in second_dispatches
    ]
    assert len(set(dispatch["idempotency_key"] for dispatch in first_dispatches)) == 3
    assert all(
        dispatch["payload"]["preparation_pipeline"] == "full_frame_extract_segment_v1"
        and dispatch["payload"]["apply_preprocessing"] is True
        for dispatch in first_dispatches
    )


def test_extract_frames_handler_preserves_project_when_enqueuing_segment(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo).for_project("project-1")

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        lambda *args, **kwargs: [{"id": "frame-1"}],
    )

    result = extract_frames_handler(
        {
            "id": "job-1",
            "project_id": "project-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "_worker_id": "worker-1",
            "_lease_token": "lease-1",
            "payload": {"enqueue_segment": True},
        },
        context,
    )

    assert result["project_id"] == "project-1"
    assert repo.created_jobs == []
    assert repo.successor_dispatches[0]["project_id"] == "project-1"
    assert repo.successor_dispatches[0]["stage"] == PipelineStage.SEGMENT
    assert ("get_asset", "project-1") in repo.project_calls
    assert repo.frame_status_rows == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "asset_id": "asset-1",
        }
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_extract_frames_handler_publishes_status_before_field_finalization(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo).for_project("project-1")

    class FailingFieldAddon:
        def __init__(self, **kwargs):
            pass

        def consume(self, frame_row, array):
            pass

        def finalize(self):
            raise RuntimeError("field finalization failed")

    monkeypatch.setattr("Pelagia.workers.handlers.MeanFieldIngestAddon", FailingFieldAddon)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        lambda *args, **kwargs: [{"id": "frame-1"}],
    )

    with pytest.raises(RuntimeError, match="field finalization failed"):
        extract_frames_handler(
            {
                "id": "job-1",
                "project_id": "project-1",
                "stage": PipelineStage.EXTRACT_FRAMES.value,
                "run_id": "run-1",
                "asset_id": "asset-1",
                "payload": {},
            },
            context,
        )

    assert repo.frame_status_rows == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "asset_id": "asset-1",
        }
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_extract_frames_handler_ingests_image_sequence_folder(monkeypatch, tmp_path):
    repo = FakeRepository()
    image_dir = tmp_path / "frames"
    image_dir.mkdir()
    repo.assets["asset-1"]["path"] = str(image_dir)
    repo.assets["asset-1"]["kind"] = "image_sequence"
    context = make_context(repo)
    calls = []

    def fake_ingest_image_folder(*args, **kwargs):
        calls.append((args, kwargs))
        return [{"id": 20}, {"id": 21}]

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_image_folder",
        fake_ingest_image_folder,
    )

    result = extract_frames_handler(
        {
            "id": "job-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"recursive": True},
        },
        context,
    )

    assert result["frame_count"] == 2
    assert result["frame_ids"] == [20, 21]
    args, kwargs = calls[0]
    assert args == (str(image_dir),)
    assert kwargs["recursive"] is True
    assert kwargs["context"] is context
    assert kwargs["run_id"] == "run-1"
    assert kwargs["asset_id"] == "asset-1"


def test_extract_frames_handler_uses_interchange_fast_path(monkeypatch, tmp_path):
    repo = FakeRepository()
    package = tmp_path / "interchange"
    package.mkdir()
    repo.assets["asset-1"]["path"] = str(package)
    repo.assets["asset-1"]["kind"] = "interchange"
    context = make_context(repo)
    calls = []

    def fake_ingest_interchange(*args, **kwargs):
        calls.append((args, kwargs))
        return [{"id": "frame-20"}]

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_interchange_dataset",
        fake_ingest_interchange,
    )

    result = extract_frames_handler(
        {
            "id": "job-1", "project_id": "project-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1", "asset_id": "asset-1",
            "payload": {
                "kind": "interchange", "generate_backgrounds": False,
                "generate_flatfield_profiles": False,
                "interchange_dataset_uuid": "dataset-1",
                "interchange_shard_uuid": "shard-1",
                "interchange_shard_start_index": 8,
                "interchange_shard_frame_count": 2,
                "n_tile": 1,
            },
        },
        context,
    )

    assert result["frame_ids"] == ["frame-20"]
    assert calls[0][0] == (str(package),)
    assert calls[0][1]["context"] is context
    assert calls[0][1]["shard_uuid"] == "shard-1"
    assert calls[0][1]["expected_dataset_uuid"] == "dataset-1"
    assert calls[0][1]["expected_shard_start_index"] == 8
    assert calls[0][1]["expected_shard_frame_count"] == 2
    assert calls[0][1]["n_tile"] == 1
    assert result["interchange_shard_uuid"] == "shard-1"


def test_preprocess_frames_handler_stores_preprocessed_payloads(monkeypatch):
    repo = FakeRepository()
    repo.frames_with_background.add("frame-1")
    context = make_context(repo)
    retrieved = []
    preprocessed = []
    stored = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original", frame_record=None):
        retrieved.append((frame_id, context, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_preprocess_frame(frame, **kwargs):
        preprocessed.append((frame, kwargs))
        return frame

    def fake_store_preprocessed_frames(frames, **kwargs):
        stored.append((list(frames), kwargs))
        return [{"id": frame_id} for frame_id, _ in frames]

    monkeypatch.setattr("Pelagia.workers.handlers.retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr("Pelagia.workers.handlers.preprocess_frame_for_segmentation", fake_preprocess_frame)
    monkeypatch.setattr("Pelagia.workers.handlers.store_preprocessed_frames", fake_store_preprocessed_frames)

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "frame_ids": ["frame-1"],
                "min_field_value": 2,
                "max_field_value": 200,
                "encoding": "jpg",
            },
        },
        context,
    )

    assert result["stage"] == PipelineStage.PREPROCESS_FRAMES.value
    assert result["frame_count"] == 1
    assert result["preprocessed_frame_ids"] == ["frame-1"]
    assert result["timings"]["schema_version"] == 1
    assert result["timings"]["unit_count"] == 1
    assert result["timings"]["phase_counts"]["selection.frame_metadata_lookup"] == 1
    assert retrieved == [("frame-1", context, "original")]
    assert preprocessed[0][1]["min_field_value"] == 2
    assert preprocessed[0][1]["max_field_value"] == 200
    assert stored[0][1]["encoding"] == "jpg"
    assert stored[0][0][0][0] == "frame-1"


def test_preprocess_frames_handler_processes_database_work_units(monkeypatch):
    class WorkUnitRepository(FakeRepository):
        def __init__(self):
            super().__init__()
            self.record_batches = []

        def get_frame_records(self, frame_ids, **kwargs):
            self.record_batches.append(list(frame_ids))
            return [
                FrameRecord(
                    id=frame_id,
                    run_id="run-1",
                    asset_id="asset-1",
                    frame_index=index,
                    width=4,
                    height=4,
                    kvstore_hash=f"kv-{frame_id}",
                    preview_thumbhash=b"thumb",
                )
                for index, frame_id in enumerate(frame_ids)
            ]

    repository = WorkUnitRepository()
    context = make_context(repository)
    frame_ids = [f"frame-{index}" for index in range(26)]
    stored_batches = []

    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, **kwargs: FrameData(
            sourcePath="/tmp",
            filename=f"{frame_id}.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            metadata={"frame_id": frame_id},
        ),
    )
    monkeypatch.setattr(
        "Pelagia.workers.handlers.preprocess_frame_for_segmentation",
        lambda frame, **kwargs: frame,
    )

    def fake_store(frames, **kwargs):
        stored_batches.append([frame_id for frame_id, _ in frames])
        return [{"id": frame_id} for frame_id, _ in frames]

    monkeypatch.setattr("Pelagia.workers.handlers.store_preprocessed_frames", fake_store)

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess-units",
            "project_id": "project-1",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "payload": {"frame_ids": frame_ids, "background_correction": False},
        },
        context,
    )

    assert repository.record_batches == [frame_ids[:25], frame_ids[25:]]
    assert stored_batches == [frame_ids[:25], frame_ids[25:]]
    assert result["frame_count"] == 26
    assert result["timings"]["phase_counts"]["selection.frame_metadata_lookup"] == 2


def test_preprocess_frames_handler_accepts_frame_ids_from_multiple_assets(monkeypatch):
    class MixedAssetRepository(FakeRepository):
        def get_frame_record(self, frame_id, **kwargs):
            records = {
                "frame-1": ("asset-1", "run-1"),
                "frame-2": ("asset-2", "run-2"),
            }
            asset_id, run_id = records.get(frame_id, (None, None))
            if asset_id is None:
                return None
            return FrameRecord(
                id=frame_id,
                run_id=run_id,
                asset_id=asset_id,
                frame_index=1,
                width=4,
                height=4,
                kvstore_hash="kvstore-key",
                preview_thumbhash=b"thumb",
                background_kvstore_hash="background-key",
                background_payload_ref="background-key",
            )

    repository = MixedAssetRepository()
    context = make_context(repository)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, **kwargs: FrameData(
            sourcePath="/tmp",
            filename=f"{frame_id}.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            metadata={"frame_id": frame_id},
        ),
    )
    monkeypatch.setattr("Pelagia.workers.handlers.preprocess_frame_for_segmentation", lambda frame, **kwargs: frame)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.store_preprocessed_frames",
        lambda frames, **kwargs: [{"id": frame_id} for frame_id, _ in frames],
    )

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess-mixed",
            "project_id": "project-1",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "payload": {"frame_ids": ["frame-1", "frame-2"], "background_correction": False},
        },
        context,
    )

    assert result["asset_id"] is None
    assert result["run_id"] is None
    assert result["asset_ids"] == ["asset-1", "asset-2"]
    assert result["run_ids"] == ["run-1", "run-2"]
    assert result["preprocessed_frame_ids"] == ["frame-1", "frame-2"]


def test_roi_detection_handler_accepts_frame_ids_from_multiple_assets(monkeypatch):
    class MixedAssetRepository(FakeRepository):
        def get_frame_record(self, frame_id, **kwargs):
            records = {
                "frame-1": ("asset-1", "run-1"),
                "frame-2": ("asset-2", "run-2"),
            }
            asset_id, run_id = records.get(frame_id, (None, None))
            if asset_id is None:
                return None
            return FrameRecord(
                id=frame_id,
                run_id=run_id,
                asset_id=asset_id,
                frame_index=1,
                width=4,
                height=4,
                kvstore_hash="kvstore-key",
                preview_thumbhash=b"thumb",
            )

    repository = MixedAssetRepository()
    context = make_context(repository).for_project("project-1")
    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, **kwargs: FrameData(
            sourcePath="/tmp",
            filename=f"{frame_id}.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            metadata={"frame_id": frame_id},
        ),
    )

    def fake_segment_frame(frame, *, frame_record, **kwargs):
        return [
            DetectionRecord(
                run_id=frame_record.run_id,
                frame_id=frame_record.id,
                roi_index=0,
                bbox_x=0,
                bbox_y=0,
                bbox_w=1,
                bbox_h=1,
                area=1.0,
                perimeter=4.0,
                major_axis_length=1.0,
                minor_axis_length=1.0,
                min_gray_value=0,
                mean_gray_value=0.0,
                roi_payload=b"roi",
            )
        ]

    monkeypatch.setattr("Pelagia.workers.handlers.segment_frame", fake_segment_frame)

    result = roi_detection_handler(
        {
            "id": "job-segment-mixed",
            "project_id": "project-1",
            "stage": PipelineStage.SEGMENT.value,
            "payload": {"frame_ids": ["frame-1", "frame-2"]},
        },
        context,
    )

    assert result["asset_id"] is None
    assert result["run_id"] is None
    assert result["asset_ids"] == ["asset-1", "asset-2"]
    assert result["run_ids"] == ["run-1", "run-2"]
    assert [(run_id, frame_ids) for run_id, frame_ids, _ in repository.replaced_detections] == [
        ("run-1", ["frame-1"]),
        ("run-2", ["frame-2"]),
    ]
    assert repository.frame_status_count_refreshes == [
        {"project_id": "project-1", "frame_ids": ["frame-1", "frame-2"], "asset_id": None}
    ]


def test_preprocess_frames_handler_allows_frames_without_correction_fields(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, **kwargs: FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
        ),
    )
    monkeypatch.setattr(
        "Pelagia.workers.handlers.store_preprocessed_frames",
        lambda frames, **kwargs: [{"id": frame_id} for frame_id, _ in frames],
    )

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"]},
        },
        context,
    )

    assert result["frame_count"] == 1


def test_preprocess_frames_handler_skips_background_generation_when_present(monkeypatch):
    repo = FakeRepository()
    repo.frames_with_background.add("frame-1")
    context = make_context(repo)
    calls = []

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ensure_asset_background_windows",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, context=None, payload_kind="original", frame_record=None: FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            bkg=np.ones((4, 4), dtype=np.float32),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        ),
    )
    monkeypatch.setattr("Pelagia.workers.handlers.preprocess_frame_for_segmentation", lambda frame, **kwargs: frame)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.store_preprocessed_frames",
        lambda frames, **kwargs: [{"id": frame_id} for frame_id, _ in frames],
    )

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "frame_ids": ["frame-1"],
                "background_correction": True,
            },
        },
        context,
    )

    assert calls == []
    assert "background_generation" not in result


def test_preprocess_frames_handler_does_not_regenerate_stale_background_reference(monkeypatch):
    repo = FakeRepository()
    repo.frames_with_background.add("frame-1")
    context = make_context(repo)
    def fake_retrieve_frame(frame_id, context=None, payload_kind="original", frame_record=None):
        raise KeyError("stale-background-key")

    monkeypatch.setattr("Pelagia.workers.handlers.retrieve_frame", fake_retrieve_frame)

    with pytest.raises(KeyError, match="stale-background-key"):
        preprocess_frames_handler(
            {
                "id": "job-preprocess",
                "stage": PipelineStage.PREPROCESS_FRAMES.value,
                "run_id": "run-1",
                "asset_id": "asset-1",
                "payload": {"frame_ids": ["frame-1"], "background_correction": True},
            },
            context,
        )


def test_preprocess_frames_handler_uses_project_context(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo).for_project("project-1")

    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, context=None, payload_kind="original", frame_record=None: FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.zeros((4, 4), dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        ),
    )
    monkeypatch.setattr("Pelagia.workers.handlers.preprocess_frame_for_segmentation", lambda frame, **kwargs: frame)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.store_preprocessed_frames",
        lambda frames, **kwargs: [{"id": frame_id} for frame_id, _ in frames],
    )

    result = preprocess_frames_handler(
        {
            "id": "job-preprocess",
            "project_id": "project-1",
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"]},
        },
        context,
    )

    assert result["project_id"] == "project-1"
    assert ("get_frame_record", "project-1") in repo.project_calls
    assert repo.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "status": "working",
            "job_id": "job-preprocess",
        },
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "status": "succeeded",
            "job_id": "job-preprocess",
        },
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_background_frames_handler_generates_background_for_frame_batch(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    calls = []

    def fake_generate_background_for_frames(frame_ids, **kwargs):
        calls.append((frame_ids, kwargs))
        return {
            "background_payload_ref": "background-key",
            "frame_ids": frame_ids,
            "frame_count": len(frame_ids),
            "updated_frame_count": len(frame_ids),
        }

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ensure_asset_background_windows",
        fake_generate_background_for_frames,
    )

    result = background_frames_handler(
        {
            "id": "job-background",
            "stage": PipelineStage.BACKGROUND_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "frame_ids": ["frame-1"],
                "payload_kind": "original",
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["stage"] == PipelineStage.BACKGROUND_FRAMES.value
    assert result["run_id"] == "run-1"
    assert result["asset_id"] == "asset-1"
    assert result["background_payload_ref"] == "background-key"
    assert result["timings"]["unit_count"] == 1
    assert result["timings"]["phase_counts"]["selection.frame_metadata_lookup"] == 1
    assert calls == [
        (
            ["frame-1"],
            {"context": context, "payload_kind": "original", "encoding": "raw"},
        )
    ]


def test_roi_detection_handler_segments_frames_and_stores_detections(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    retrieved = []
    segmented = []

    def fake_retrieve_frame(frame_id, context=None):
        retrieved.append((frame_id, context))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=None,
            width=4,
            height=4,
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_segment_frame(frame, **kwargs):
        segmented.append((frame, kwargs))
        return [
            DetectionRecord(
                run_id="run-1",
                frame_id=frame.metadata["frame_id"],
                roi_index=1,
                bbox_x=1,
                bbox_y=1,
                bbox_w=2,
                bbox_h=2,
                area=4.0,
                perimeter=8.0,
                major_axis_length=2.0,
                minor_axis_length=2.0,
                min_gray_value=0,
                mean_gray_value=1.0,
                roi_payload=b"roi",
            )
        ]

    monkeypatch.setattr("Pelagia.workers.handlers.retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr("Pelagia.workers.handlers.segment_frame", fake_segment_frame)

    result = roi_detection_handler(
        {
            "id": "job-2",
            "stage": PipelineStage.SEGMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "frame_ids": ["frame-1"],
                "threshold": 100,
                "min_perimeter": 3,
                "padding": 5,
                "roi_encoding": "raw",
                "mask_augmentation_steps": ["erode"],
                "erode_iterations": 2,
                "roi_assembly_method": "contours",
                "min_area": 4,
                "store_roi_payload_min_area": 10,
                "always_store_mask": False,
                "candidate_intermediate_policy": {
                    "version": "versioned_refinement_intermediate.v1",
                    "role": "versioned_refinement_input",
                    "roi_encoding": "zstd",
                    "mask_encoding": "zstd",
                },
            },
        },
        context,
    )

    assert result["stage"] == PipelineStage.SEGMENT.value
    assert result["run_id"] == "run-1"
    assert result["asset_id"] == "asset-1"
    assert result["frame_count"] == 1
    assert result["detection_count"] == 1
    assert result["detection_ids"] == ["det-1"]
    assert repo.replace_detection_options == [{"project_id": None, "returning": "ids"}]
    assert result["timings"]["unit_count"] == 1
    assert result["timings"]["phase_counts"]["segmentation.database_update"] == 1
    assert retrieved == [("frame-1", context)]
    assert segmented[0][1]["threshold"] == 100
    assert segmented[0][1]["min_perimeter"] == 3
    assert segmented[0][1]["padding"] == 5
    assert segmented[0][1]["roi_encoding"] == "raw"
    assert segmented[0][1]["mask_augmentation_steps"] == ["erode"]
    assert segmented[0][1]["erode_iterations"] == 2
    assert segmented[0][1]["roi_assembly_method"] == "contours"
    assert segmented[0][1]["min_area"] == 4
    assert segmented[0][1]["store_roi_payload_min_area"] == 10
    assert segmented[0][1]["always_store_mask"] is False
    assert result["resolved_options"]["roi_assembly"]["roi_assembly_method"] == "contours"
    assert result["candidate_intermediate_policy"]["role"] == "versioned_refinement_input"
    assert (
        repo.replaced_detections[0][2][0].metadata["candidate_intermediate_policy"]["version"]
        == "versioned_refinement_intermediate.v1"
    )
    assert repo.replaced_detections[0][0] == "run-1"
    assert repo.replaced_detections[0][1] == ["frame-1"]


def test_roi_detection_handler_preserves_project_id(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo).for_project("project-1")

    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, context=None, payload_kind="original": FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=None,
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        ),
    )
    monkeypatch.setattr("Pelagia.workers.handlers.segment_frame", lambda frame, **kwargs: [])

    result = roi_detection_handler(
        {
            "id": "job-segment",
            "project_id": "project-1",
            "stage": PipelineStage.SEGMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"]},
        },
        context,
    )

    assert result["project_id"] == "project-1"
    assert ("get_frame_record", "project-1") in repo.project_calls
    assert ("replace_frame_detections", "project-1") in repo.project_calls
    assert repo.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.SEGMENT.value,
            "status": "working",
            "job_id": "job-segment",
        },
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.SEGMENT.value,
            "status": "succeeded",
            "job_id": "job-segment",
        },
    ]
    assert repo.frame_status_count_refreshes == [
        {"project_id": "project-1", "frame_ids": ["frame-1"], "asset_id": "asset-1"}
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_roi_refinement_handler_refines_and_stores_candidate_rois():
    repo = FakeRepository()
    context = make_context(repo)

    result = roi_refinement_handler(
        {
            "id": "job-refine",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "method": "oracle",
                "model_ref": "test-refiner",
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["stage"] == PipelineStage.ROI_REFINEMENT.value
    assert result["run_id"] == "run-1"
    assert result["asset_id"] == "asset-1"
    assert result["detection_count"] == 1
    assert result["refined_count"] == 1
    assert result["detection_ids"] == ["det-1"]
    assert result["refined_detection_ids"] == ["refined-det-1"]
    assert result["refinement_method"] == "oracle_builder:test-refiner"
    assert result["timings"]["unit_count"] == 1
    assert result["timings"]["phase_counts"]["refinement.model_inference"] == 1
    assert result["timings"]["phase_counts"]["refinement.database_update"] == 1
    assert result["inference_backend"] == "oracle_builder"
    assert result["resolved_options"]["allow_frame_expansion"] is False
    assert repo.refined_detections[0][0][0] == "det-1"
    assert repo.refined_detections[0][0][1].metadata["detection_stage"] == "refined"


def test_roi_refinement_handler_skips_missing_crops_in_mixed_job():
    repo = FakeRepository()
    result = roi_refinement_handler(
        {"id": "mixed-refine", "stage": PipelineStage.ROI_REFINEMENT.value,
         "payload": {"detection_ids": ["det-1", "det-no-roi"], "method": "identity",
                     "allow_frame_expansion": False}},
        make_context(repo),
    )
    assert result["detection_count"] == 1
    assert result["skipped_count"] == 1
    assert result["refined_count"] == 1
    assert repo.refined_detections[0][0][0] == "det-1"


def test_roi_refinement_handler_identity_promotes_without_oracle():
    repo = FakeRepository()

    class FailingOracle:
        @property
        def method_name(self):
            raise AssertionError("Identity refinement must not resolve an Oracle backend")

        def refine_batch(self, _inputs):
            raise AssertionError("Identity refinement must not call Oracle")

    context = AppContext(
        config=CoreConfig(), repository=repo, kvstore=None, oracle=FailingOracle()
    )
    result = roi_refinement_handler(
        {
            "id": "job-identity",
            "project_id": "project-1",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "payload": {
                "detection_ids": ["det-1"],
                "method": "identity",
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["method"] == "identity"
    assert result["refinement_method"] == "identity"
    assert result["inference_backend"] == "none"
    assert result["model_ref"] is None
    stored = repo.refined_detections[0][0][1]
    assert stored.metadata["identity_promotion"] is True
    assert stored.metadata["refinement_bypassed"] is True
    assert result["timings"]["phase_counts"].get("refinement.model_inference", 0) == 0
    assert sum(operation == "get_detections" for operation, _ in repo.project_calls) == 1


@pytest.mark.parametrize("method", ["heuristic_v2", "heuristic_v2b"])
def test_roi_refinement_handler_v2_family_loads_consistent_candidate_seeds_and_assesses_connections(monkeypatch, method):
    repo = FakeRepository()
    context = make_context(repo)
    assessments = []
    monkeypatch.setattr(
        "Pelagia.workers.handlers.assess_refined_roi_connections",
        lambda **kwargs: assessments.append(kwargs) or {"assessed_asset_count": 0, "runs": []},
    )

    result = roi_refinement_handler(
        {
            "id": "job-v2",
            "project_id": "project-1",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "method": method,
                "v2_max_growth_pixels": 0,
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["method"] == method
    assert result["refinement_method"] == method
    assert result["inference_backend"] == "pelagia_builtin"
    assert repo.candidate_seed_queries == [(["frame-1"], "project-1")]
    stored = repo.refined_detections[0][0][1]
    assert (stored.crop_bbox_x, stored.crop_bbox_y, stored.crop_bbox_w, stored.crop_bbox_h) == (0, 0, 2, 2)
    assert stored.metadata["refinement_algorithm"] == method
    assert assessments and assessments[0]["asset_ids"] == {"asset-1"}
    assert result["connection_assessment"] == {"assessed_asset_count": 0, "runs": []}


def test_roi_refinement_handler_v3_uses_graph_cut_and_candidate_seed_query(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.assess_refined_roi_connections",
        lambda **_kwargs: {"assessed_asset_count": 0, "runs": []},
    )

    result = roi_refinement_handler(
        {
            "id": "job-v3",
            "project_id": "project-1",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "method": "heuristic_v3",
                "v3_max_growth_pixels": 0,
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["method"] == "heuristic_v3"
    assert result["inference_backend"] == "pelagia_builtin"
    assert repo.candidate_seed_queries == [(["frame-1"], "project-1")]
    assert repo.refined_detections[0][0][1].metadata["refinement_algorithm"] == "heuristic_v3"


def test_queued_refinement_stores_rows_before_continuity_failure(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    monkeypatch.setattr(
        "Pelagia.workers.handlers.assess_refined_roi_connections",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("continuity unavailable")),
    )

    with pytest.raises(RuntimeError, match="continuity unavailable"):
        roi_refinement_handler(
            {
                "id": "job-retryable-refinement",
                "project_id": "project-1",
                "stage": PipelineStage.ROI_REFINEMENT.value,
                "run_id": "run-1",
                "asset_id": "asset-1",
                "payload": {
                    "detection_ids": ["det-1"],
                    "method": "identity",
                    "allow_frame_expansion": False,
                    "encoding": "raw",
                },
            },
            context,
        )

    # Retry reuse is covered at the PostgresRepository boundary; this verifies
    # that the worker reaches that durable boundary before continuity runs.
    assert len(repo.refined_detections) == 1
    assert repo.refined_detections[0][0][0] == "det-1"


def test_roi_refinement_handler_stops_after_post_publication_lease_loss(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)

    def lose_lease(**_kwargs):
        raise RefinementPublicationLeaseLost("refinement publication lease lost")

    monkeypatch.setattr("Pelagia.workers.handlers.assess_refined_roi_connections", lose_lease)

    with pytest.raises(JobLeaseLost, match="refinement publication lease lost"):
        roi_refinement_handler(
            {
                "id": "job-fenced-refinement",
                "_worker_id": "worker-1",
                "_lease_token": "lease-1",
                "project_id": "project-1",
                "stage": PipelineStage.ROI_REFINEMENT.value,
                "run_id": "run-1",
                "asset_id": "asset-1",
                "payload": {
                    "detection_ids": ["det-1"],
                    "method": "identity",
                    "allow_frame_expansion": False,
                    "encoding": "raw",
                },
            },
            context,
        )

    assert len(repo.refined_detections) == 1
    assert [update["status"] for update in repo.frame_stage_status_updates] == ["working"]


def test_roi_refinement_handler_preserves_project_id():
    repo = FakeRepository()
    context = make_context(repo).for_project("project-1")

    result = roi_refinement_handler(
        {
            "id": "job-refine",
            "_worker_id": "worker-refine",
            "_lease_token": "lease-refine",
            "project_id": "project-1",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "model_ref": "test-refiner",
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["project_id"] == "project-1"
    assert ("get_detections", "project-1") in repo.project_calls
    assert ("upsert_refined_detections", "project-1") in repo.project_calls
    assert repo.refinement_publication_claims == [("worker-refine", "lease-refine")]
    assert repo.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "status": "working",
            "job_id": "job-refine",
            "worker_id": "worker-refine",
            "lease_token": "lease-refine",
        },
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "status": "succeeded",
            "job_id": "job-refine",
            "worker_id": "worker-refine",
            "lease_token": "lease-refine",
        },
    ]
    assert repo.frame_status_count_refreshes == [
        {"project_id": "project-1", "frame_ids": ["frame-1"], "asset_id": None}
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_roi_refinement_handler_uses_project_size_policy():
    repo = FakeRepository()
    context = make_context(repo)

    result = roi_refinement_handler(
        {
            "id": "job-refine-auto",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "model_ref": "test-refiner",
                "allow_frame_expansion": False,
                "encoding": "auto",
            },
        },
        context,
    )

    assert result["refined_count"] == 1
    assert result["resolved_options"]["encoding"] is None
    assert repo.refined_detections[0][0][1].roi_encoding == "zstd"


def test_roi_refinement_handler_skips_candidate_without_roi_crop(monkeypatch):
    repo = FakeRepository()
    context = make_context(repo)
    loaded = []

    def fake_retrieve_frame(frame_id, *, context, payload_kind):
        loaded.append((frame_id, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.array([[0, 20], [40, 80]], dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    monkeypatch.setattr("Pelagia.workers.handlers.retrieve_frame", fake_retrieve_frame)

    result = roi_refinement_handler(
        {
            "id": "job-refine-no-roi",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-no-roi"],
                "method": "oracle",
                "model_ref": "test-refiner",
                "encoding": "raw",
            },
        },
        context,
    )

    assert result["refined_count"] == 0
    assert result["skipped_count"] == 1
    assert loaded == []
    assert repo.refined_detections == []


def test_default_registry_includes_roi_detection_handler(monkeypatch):
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-2",
            "stage": PipelineStage.SEGMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"]},
        }
    ]
    context = make_context(repo)

    monkeypatch.setattr(
        "Pelagia.workers.handlers.retrieve_frame",
        lambda frame_id, context=None: FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=None,
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        ),
    )
    monkeypatch.setattr("Pelagia.workers.handlers.segment_frame", lambda frame, **kwargs: [])

    worker = Worker(
        context=context,
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert repo.completed[0][1]["stage"] == PipelineStage.SEGMENT.value
    assert repo.completed[0][1]["detection_count"] == 0


def test_default_registry_includes_roi_refinement_handler():
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-refine",
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {
                "detection_ids": ["det-1"],
                "model_ref": "test-refiner",
                "allow_frame_expansion": False,
                "encoding": "raw",
            },
        }
    ]
    worker = Worker(
        context=make_context(repo),
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.ROI_REFINEMENT]) == 1
    assert repo.completed[0][1]["stage"] == PipelineStage.ROI_REFINEMENT.value
    assert repo.completed[0][1]["refined_count"] == 1


def test_default_registry_includes_registry_transfer_handlers():
    handlers = default_handler_registry()

    assert PipelineStage.REGISTRY_LOAD in handlers._handlers
    assert PipelineStage.REGISTRY_EXPORT in handlers._handlers
    assert PipelineStage.REGISTRY_GENERATE in handlers._handlers
    assert PipelineStage.TELEMETRY_IMPORT in handlers._handlers


def test_default_registry_includes_background_frames_handler(monkeypatch):
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-background",
            "stage": PipelineStage.BACKGROUND_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"], "payload_kind": "original"},
        }
    ]

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ensure_asset_background_windows",
        lambda frame_ids, **kwargs: {
            "background_payload_ref": "background-key",
            "frame_ids": frame_ids,
            "frame_count": len(frame_ids),
            "updated_frame_count": len(frame_ids),
        },
    )

    worker = Worker(
        context=make_context(repo),
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.BACKGROUND_FRAMES]) == 1
    assert repo.completed[0][1]["stage"] == PipelineStage.BACKGROUND_FRAMES.value
    assert repo.completed[0][1]["background_payload_ref"] == "background-key"
    assert repo.completed[0][1]["frame_count"] == 1


def test_worker_run_once_uses_default_extract_frames_handler(monkeypatch):
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-1",
            "stage": PipelineStage.EXTRACT_FRAMES.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {},
        }
    ]
    context = make_context(repo)

    monkeypatch.setattr(
        "Pelagia.workers.handlers.ingest_module.ingest_video_file",
        lambda *args, **kwargs: [{"id": 10}, {"id": 11}],
    )

    worker = Worker(
        context=context,
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.EXTRACT_FRAMES]) == 1
    assert repo.completed[0][0] == "job-1"
    assert repo.completed[0][1]["frame_count"] == 2
    assert repo.failures == []
    assert repo.heartbeats == [("pytest-worker", "job-1")]


def test_worker_run_once_marks_frame_stage_failed_for_project_job():
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-fail",
            "project_id": "project-1",
            "stage": PipelineStage.SEGMENT.value,
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"frame_ids": ["frame-1"]},
        }
    ]
    registry = HandlerRegistry()

    def failing_handler(job, context):
        raise RuntimeError("decode failed")

    registry.register(PipelineStage.SEGMENT, failing_handler)
    worker = Worker(
        context=make_context(repo),
        handlers=registry,
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert repo.completed == []
    assert repo.failures[0][0] == "job-fail"
    assert "decode failed" in repo.failures[0][1]
    assert repo.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.SEGMENT.value,
            "status": "failed",
            "job_id": "job-fail",
        }
    ]
    assert repo.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_worker_run_once_stops_when_shutdown_requested():
    repo = FakeRepository()
    repo.shutdown_requested = True
    worker = Worker(
        context=make_context(repo),
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    assert worker.run_once(stages=[PipelineStage.EXTRACT_FRAMES]) == 0
    assert repo.touches[-1]["status"] == "stopped"


def test_worker_shutdown_does_not_start_later_jobs_from_same_claim_batch():
    repo = FakeRepository()
    repo.claimed_jobs = [
        {"id": "job-1", "lease_token": "lease-1", "stage": PipelineStage.SEGMENT.value},
        {"id": "job-2", "lease_token": "lease-2", "stage": PipelineStage.SEGMENT.value},
    ]
    handled = []
    registry = HandlerRegistry()

    def handle(job, _context):
        handled.append(job["id"])
        repo.shutdown_requested = True
        return {"ok": True}

    registry.register(PipelineStage.SEGMENT, handle)
    worker = Worker(context=make_context(repo), handlers=registry, worker_id="pytest-worker")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 2
    assert handled == ["job-1"]
    assert repo.deferred_jobs == [
        ("job-2", {"worker_id": "pytest-worker", "lease_token": "lease-2"}),
    ]
    assert repo.touches[-1]["status"] == "draining"


def test_worker_defers_claims_under_memory_pressure_and_resumes(monkeypatch):
    repo = FakeRepository()
    claims = []
    repo.claim_jobs = lambda *args, **kwargs: claims.append(True) or []
    memory = MemoryAvailability("host", 49, 100)
    monkeypatch.setattr("Pelagia.workers.worker.available_memory", lambda: memory)
    worker = Worker(context=make_context(repo, min_available_memory_fraction=0.50), handlers=default_handler_registry(), worker_id="worker-1")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 0
    assert repo.touches[-1]["status"] == "idle"
    assert claims == []

    memory = MemoryAvailability("host", 50, 100)
    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 0
    assert claims == [True]
    assert worker._memory_pressure_logged is False


def test_worker_defers_claims_when_memory_probe_fails(monkeypatch):
    repo = FakeRepository()
    repo.claim_jobs = lambda *args, **kwargs: pytest.fail("worker must not claim a job")
    def failed_probe():
        raise OSError("unavailable")
    monkeypatch.setattr("Pelagia.workers.worker.available_memory", failed_probe)
    worker = Worker(context=make_context(repo, min_available_memory_fraction=0.50), handlers=default_handler_registry(), worker_id="worker-1")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 0
    assert worker._memory_pressure_logged is True


def test_worker_defers_claim_if_memory_falls_after_claim(monkeypatch):
    repo = FakeRepository()
    repo.claimed_jobs = [{
        "id": "job-1", "lease_token": "lease-1", "stage": PipelineStage.SEGMENT.value,
    }]
    readings = iter((MemoryAvailability("host", 51, 100), MemoryAvailability("host", 49, 100)))
    monkeypatch.setattr("Pelagia.workers.worker.available_memory", lambda: next(readings))
    registry = HandlerRegistry()
    registry.register(PipelineStage.SEGMENT, lambda job, context: pytest.fail("handler must not start"))
    worker = Worker(context=make_context(repo, min_available_memory_fraction=0.50), handlers=registry, worker_id="worker-1")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert repo.deferred_jobs == [
        ("job-1", {"worker_id": "worker-1", "lease_token": "lease-1"}),
    ]
    assert repo.completed == []
    assert repo.failures == []


def test_worker_treats_checkpoint_pause_as_controlled_exit():
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-pause",
            "lease_token": "lease-pause",
            "stage": PipelineStage.SEGMENT.value,
            "payload": {"frame_ids": ["frame-1"]},
        }
    ]
    registry = HandlerRegistry()

    def pausing_handler(job, context):
        repo.job_control = {
            "status": "leased",
            "control_reason": "pause_requested:operator",
        }
        JobProgressReporter(
            job,
            context,
            stage=PipelineStage.SEGMENT.value,
            unit="frames",
            total=1,
        ).checkpoint()
        raise AssertionError("checkpoint must stop the handler")

    registry.register(PipelineStage.SEGMENT, pausing_handler)
    worker = Worker(context=make_context(repo), handlers=registry, worker_id="worker-1")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert repo.paused_jobs[0][0] == "job-pause"
    assert repo.completed == []
    assert repo.failures == []


def test_worker_materializes_successor_dispatch_only_after_parent_completion():
    repo = FakeRepository()
    repo.claimed_jobs = [
        {
            "id": "job-parent",
            "lease_token": "lease-parent",
            "stage": PipelineStage.SEGMENT.value,
            "payload": {},
        }
    ]
    registry = HandlerRegistry()
    registry.register(PipelineStage.SEGMENT, lambda job, context: {"ok": True})
    worker = Worker(context=make_context(repo), handlers=registry, worker_id="worker-1")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert repo.completed[0][0] == "job-parent"
    assert repo.materialized_dispatches == ["job-parent"]
    assert repo.failures == []


def test_worker_run_forever_requeues_and_stops_from_event():
    repo = FakeRepository()
    cleanup_calls = []
    repo.prune_operational_logs = lambda: cleanup_calls.append(True)
    stop_after_one_loop = []

    class StopEvent:
        def is_set(self):
            return bool(stop_after_one_loop)

        def wait(self, _seconds):
            stop_after_one_loop.append(True)

    worker = Worker(
        context=make_context(repo),
        handlers=default_handler_registry(),
        worker_id="pytest-worker",
    )

    worker.run_forever(
        stages=[PipelineStage.EXTRACT_FRAMES],
        idle_sleep_seconds=0,
        requeue_interval_seconds=0,
        stop_event=StopEvent(),
    )

    assert repo.requeued >= 1
    assert cleanup_calls == [True]
    assert repo.touches[0]["status"] == "idle"
    assert repo.touches[-1]["status"] == "stopped"
    assert repo.touches[-1]["shutdown_requested"] is None


def test_workspace_transfer_worker_preserves_preview_and_scope(monkeypatch):
    from Pelagia.services import registry_workspace_transfer
    from Pelagia.workers.stages.registry_transfer import handle_workspace_transfer

    repo = FakeRepository()
    context = make_context(repo)
    seen = {}

    def execute(repository, **kwargs):
        assert repository is repo
        seen.update(kwargs)
        return {"moved_items": 1}

    monkeypatch.setattr(registry_workspace_transfer, "execute_workspace_transfer", execute)
    job = {"id": "transfer-1", "project_id": "project-1", "payload": {
        "owner_username": "curator", "source_workspace_id": "source", "destination_workspace_id": "destination",
        "item_ids": ["roi-1"], "mode": "move", "expected_preview_token": "guard", "duplicate_policy": "skip",
    }}
    result = handle_workspace_transfer(job, context)
    assert result["moved_items"] == 1
    assert seen["operation_id"] == "transfer-1"
    assert seen["expected_preview_token"] == "guard"
    assert seen["project_id"] == "project-1"
    assert seen["owner_username"] == "curator"
    assert PipelineStage.REGISTRY_WORKSPACE_TRANSFER in default_handler_registry()._handlers


def test_queued_classification_supplies_the_refined_mask():
    from types import SimpleNamespace
    from Pelagia.workers.handlers import _classification_target_inputs

    roi = np.arange(12, dtype=np.uint8).reshape(3, 4)
    mask = np.zeros_like(roi)
    mask[1, 2] = 255
    fields = {"encoding": "raw", "format": "raw_ndarray_c_order", "dtype": "|u1", "shape": [3, 4]}
    row = {
        "id": "roi", "bbox_x": 11, "bbox_y": 21, "bbox_w": 2, "bbox_h": 2,
        "crop_bbox_x": 10, "crop_bbox_y": 20, "crop_bbox_w": 4, "crop_bbox_h": 3,
        "roi_payload": roi.tobytes(), "mask_payload": mask.tobytes(),
        **{f"{role}_{key}": value for role in ("roi", "mask") for key, value in fields.items()},
    }
    repository = SimpleNamespace(list_classification_targets=lambda **_: [row])
    [(_, item)] = _classification_target_inputs(
        repository, project_id="survey", command=SimpleNamespace(model_ref="model", evidence_kind="classification"),
        roi_ids=["roi"], capabilities={"required_inputs": ["image", "refined_mask"]},
    )
    np.testing.assert_array_equal(item.inputs["image"], roi[1:3, 1:3])
    np.testing.assert_array_equal(item.inputs["refined_mask"], [[0, 1], [0, 0]])
