"""Dedicated Oracle evidence consumer for immutable recipe checkpoints."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from itertools import batched
from queue import Empty, Full, Queue
from threading import Event
from typing import Any
import uuid

from ..processing.oracle_client import (
    ORACLE_PROTOCOL_MAX_ITEMS,
    OracleInferenceClient,
    OracleInferenceItem,
    OracleInferenceResult,
    oracle_inputs_admission_bytes,
)
from ..services.scientific_array_io import StoredArray, read_arrays_prefetched

from ..processing.classification import CLASSIFICATION_CROP_POLICY
from ..processing.timing import collect_result_timings, measure_phase
from ..storage.preset_ml_handoffs import (
    ML_ZERO_UNIT_WAIT_DETAIL,
    PresetMlHandoffRepository,
)
from ..storage.preset_ml_evidence import PresetMlEvidenceRepository
from ..storage.preset_ml_result_spool import PresetMlResultSpool
from .context import AppContext
from .preset_ml_evidence import (
    PreparedPresetMlModel,
    PresetMlEvidenceError,
    PresetMlEvidenceService,
)

CHECKPOINT_QUERY_BATCH = 64
_PreparedRoi = tuple[str, dict[str, Any], dict[str, Any], Any, dict[str, Any]]
_PreparedRoiBatch = list[_PreparedRoi]
_EvidenceInput = tuple[str, str, dict[str, Any], dict[str, Any], OracleInferenceResult]


class PresetMlEvidenceDispatchService:
    """Consume bounded handoff units under the ML consumer's own lease."""

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Preset ML dispatch requires PostgreSQL.")
        self.context = context
        self.handoffs = PresetMlHandoffRepository(context.repository)
        self.evidence = PresetMlEvidenceService(context)

    @staticmethod
    def _payload(payload: Mapping[str, Any]) -> tuple[str, str, str]:
        if payload.get("kind") != "preset_ml_evidence":
            raise ValueError("Invalid preset ML dispatch payload kind.")
        values = tuple(str(payload.get(key) or "") for key in (
            "handoff_id", "producer_job_id", "request_job_id"))
        if not all(values):
            raise ValueError("Preset ML dispatch payload lacks a pinned identity.")
        return values

    @staticmethod
    def _verify_target(unit: Mapping[str, Any], prepared: PreparedPresetMlModel) -> None:
        target = dict(unit.get("pinned_target") or {})
        if not target or target.get("crop_policy") != CLASSIFICATION_CROP_POLICY:
            raise PresetMlEvidenceError("ML handoff target contract is missing or drifted.")
        if (target.get("model_ref") != prepared.model.get("artifact_id")
                or target.get("model_fingerprint_sha256") != prepared.model.get("fingerprint_sha256")):
            raise PresetMlEvidenceError("ML handoff model differs from its pinned target.")

    @collect_result_timings(
        result_key="pipeline_timings", unit_count_key="units_completed", phases_overlap=True,
    )
    def execute(
        self, *, project_id: str, consumer_job_id: str, payload: Mapping[str, Any],
        worker_id: str, lease_token: str, checkpoint: Callable[[], None] | None = None,
        unit_limit: int | None = None,
    ) -> dict[str, Any]:
        handoff_id, payload_producer, request_job_id = self._payload(payload)
        settings = self.context.config.oracle
        if unit_limit is None:
            unit_limit = settings.max_checkpoints_per_ml_claim or None
        with measure_phase("ml_database.claim_units"):
            units = self.handoffs.claim_units(
                project_id=project_id, handoff_id=handoff_id, consumer_job_id=consumer_job_id,
                worker_id=worker_id, lease_token=lease_token, limit=unit_limit,
                roi_limit=settings.max_rois_per_ml_claim,
            )
        claimed = [str(value["id"]) for value in units]
        completed: list[str] = []
        committed_rois = 0
        prepared: PreparedPresetMlModel | None = None
        zero_unit_ids: set[str] = set()
        zero_run_id: str | None = None
        try:
            nonempty: list[tuple[Mapping[str, Any], list[dict[str, Any]]]] = []

            def read_units() -> Iterator[tuple[Mapping[str, Any], list[dict[str, Any]]]]:
                for group in batched(units, CHECKPOINT_QUERY_BATCH):
                    if checkpoint is not None:
                        checkpoint()
                    with measure_phase("ml_database.read_checkpoint_observations"):
                        observations = self.evidence.storage.observations_by_checkpoint(
                            project_id=project_id, checkpoint_ids=[str(unit["checkpoint_id"]) for unit in group],
                        )
                    for unit in group:
                        yield unit, observations[str(unit["checkpoint_id"])]

            for unit, observations in read_units():
                if checkpoint is not None:
                    checkpoint()
                producer = str(unit["producer_job_id"])
                if producer != payload_producer or str(unit.get("request_job_id") or "") != request_job_id:
                    raise PresetMlEvidenceError("ML handoff unit differs from its pinned consumer payload.")
                if len(observations) != int(unit["observation_count"]):
                    raise PresetMlEvidenceError("ML claim differs from its frozen observation population.")
                if not observations:
                    # Do not warm or contact Oracle for empty checkpoints.
                    zero_unit_ids.add(str(unit["id"]))
                else:
                    if prepared is None:
                        with measure_phase("ml_oracle.prepare_claim"):
                            prepared = self.evidence.prepare_job(
                                project_id=project_id, job_id=consumer_job_id, source_job_id=producer,
                                settings_job_id=request_job_id,
                                existing_run_id=None if unit.get("inference_run_id") is None
                                else str(unit["inference_run_id"]),
                            )
                    self._verify_target(unit, prepared)
                    nonempty.append((unit, observations))
            if prepared is not None and nonempty:
                claim_id = str(units[0]["claim_group_id"])
                if any(str(unit["claim_group_id"]) != claim_id for unit in units):
                    raise PresetMlEvidenceError("ML claim contains checkpoints from different retry groups.")
                expected_count = sum(len(observations) for _, observations in nonempty)
                with PresetMlResultSpool() as spool:
                    self._process_grouped_observations(
                        project_id=project_id, prepared=prepared, entries=nonempty,
                        spool=spool, checkpoint=checkpoint,
                    )
                    if checkpoint is not None:
                        checkpoint()

                    def publish(cursor: Any) -> None:
                        self.evidence.storage.publish_claim_results(
                            cursor, project_id=project_id, inference_run_id=prepared.run_id,
                            claim_id=claim_id, spool=spool, expected_count=expected_count,
                        )

                    with measure_phase("ml_database.publish_claim"):
                        self.handoffs.complete_units(
                            project_id=project_id, handoff_id=handoff_id, unit_ids=claimed,
                            inference_run_id=prepared.run_id, consumer_job_id=consumer_job_id,
                            worker_id=worker_id, lease_token=lease_token, publish=publish,
                        )
                completed.extend(claimed)
                committed_rois = expected_count
                zero_unit_ids.clear()
            if zero_unit_ids and prepared is None:
                existing_run_id = next(
                    (str(unit["inference_run_id"]) for unit in units
                     if unit.get("inference_run_id") is not None),
                    None,
                )
                producer_closed = bool(units) and all(
                    bool(unit.get("producer_closed")) for unit in units
                )
                source = None
                if existing_run_id is not None:
                    zero_run_id = existing_run_id
                elif producer_closed:
                    with self.context.repository.connect() as connection, connection.cursor() as cursor:
                        cursor.execute(
                            f"SELECT result FROM {self.context.repository.schema}.processing_jobs "
                            "WHERE id=%s AND project_id=%s", (payload_producer, project_id),
                        )
                        source = cursor.fetchone()
                    if source is None:
                        raise PresetMlEvidenceError(
                            "ML handoff producer disappeared before zero completion."
                        )
                    if source.get("result"):
                        zero_run_id = str(self.evidence.complete_zero_job(
                            project_id=project_id, job_id=consumer_job_id,
                            source_job_id=payload_producer, settings_job_id=request_job_id,
                            handoff_id=handoff_id,
                            result_proof=dict(source["result"]), worker_id=worker_id,
                            lease_token=lease_token,
                        )["id"])
                if zero_run_id is None:
                    deferred_zero_ids = set(zero_unit_ids)
                    self.handoffs.release_units(
                        project_id=project_id, handoff_id=handoff_id,
                        unit_ids=sorted(deferred_zero_ids), consumer_job_id=consumer_job_id,
                        worker_id=worker_id, lease_token=lease_token,
                        error_detail=ML_ZERO_UNIT_WAIT_DETAIL,
                    )
                    claimed = [value for value in claimed if value not in deferred_zero_ids]
                    zero_unit_ids.clear()
            if zero_unit_ids and (prepared is not None or zero_run_id is not None):
                self.handoffs.complete_units(
                    project_id=project_id, handoff_id=handoff_id, unit_ids=sorted(zero_unit_ids),
                    inference_run_id=prepared.run_id if prepared is not None else zero_run_id,
                    consumer_job_id=consumer_job_id, worker_id=worker_id,
                    lease_token=lease_token,
                )
                completed.extend(sorted(zero_unit_ids))
        except Exception as exc:
            remaining = [value for value in claimed if value not in completed]
            if remaining:
                self.handoffs.release_units(
                    project_id=project_id, handoff_id=handoff_id, unit_ids=remaining,
                    consumer_job_id=consumer_job_id, worker_id=worker_id, lease_token=lease_token,
                    error_detail=str(exc),
                )
            raise
        state = self.handoffs.completion_state(
            project_id=project_id, handoff_id=handoff_id,
        )
        exact = (
            state.get("status") in {"closed", "complete"}
            and int(state.get("checkpoint_count") or 0) == int(state.get("completed_checkpoint_count") or 0)
            == int(state.get("expected_checkpoint_count") or 0)
            and int(state.get("observation_count") or 0) == int(state.get("completed_observation_count") or 0)
            == int(state.get("expected_observation_count") or 0)
        )
        if exact:
            if prepared is None and int(state.get("expected_observation_count") or 0) == 0:
                # A valid zero-output CPU result does not contact Oracle, but
                # still needs a consumer-owned, explicitly proved evidence run.
                with self.context.repository.connect() as connection, connection.cursor() as cursor:
                    cursor.execute(
                        f"SELECT result FROM {self.context.repository.schema}.processing_jobs "
                        "WHERE id=%s AND project_id=%s", (payload_producer, project_id),
                    )
                    source = cursor.fetchone()
                if source is None:
                    raise PresetMlEvidenceError("ML handoff producer disappeared before zero completion.")
                if not source.get("result"):
                    return {
                        "status": "pending", "handoff_id": handoff_id,
                        "units_completed": len(completed), "committed_rois": committed_rois, "completion": dict(state),
                    }
                zero = self.evidence.complete_zero_job(
                    project_id=project_id, job_id=consumer_job_id,
                    source_job_id=payload_producer, settings_job_id=request_job_id,
                    handoff_id=handoff_id,
                    result_proof=dict(source["result"]),
                    worker_id=worker_id, lease_token=lease_token,
                )
                run_id = str(zero["id"])
            else:
                run_id = str(state.get("inference_run_id") or (prepared.run_id if prepared else zero_run_id or ""))
            if not run_id:
                raise PresetMlEvidenceError("Completed ML handoff has no inference run.")
            self.evidence.storage.complete_run(
                project_id=project_id, job_id=consumer_job_id,
                metadata={"recipe_ml_evidence": {"complete": True, "handoff_id": handoff_id,
                    "producer_job_id": payload_producer, "request_job_id": request_job_id,
                    "inference_run_id": run_id, "handoff": dict(state)}},
                worker_id=worker_id, lease_token=lease_token,
            )
            self.handoffs.complete_handoff(
                project_id=project_id, handoff_id=handoff_id, inference_run_id=run_id,
                consumer_job_id=consumer_job_id, worker_id=worker_id, lease_token=lease_token,
            )
            return {"status": "complete", "handoff_id": handoff_id, "inference_run_id": run_id,
                    "units_completed": len(completed), "committed_rois": committed_rois, "completion": dict(state)}
        return {"status": "waiting_for_producer" if not state.get("producer_closed_at") else "pending",
                "handoff_id": handoff_id, "units_completed": len(completed), "committed_rois": committed_rois, "completion": dict(state)}

    def close(self) -> None:
        self.evidence.close()

    def _process_grouped_observations(
        self, *, project_id: str, prepared: PreparedPresetMlModel,
        entries: list[tuple[Mapping[str, Any], list[dict[str, Any]]]],
        spool: PresetMlResultSpool, checkpoint: Callable[[], None] | None,
    ) -> None:
        """Fill Oracle requests across checkpoints and pack successful replies."""
        client, _owned = self.evidence._client()
        settings = self.context.config.oracle
        max_items = min(int(settings.max_items_per_request),
                        ORACLE_PROTOCOL_MAX_ITEMS, prepared.effective_max_items)
        max_bytes = int(settings.max_payload_bytes)
        # Keep storage retrieval independent from the transport batch.  The
        # reader is still backpressured by ``ready`` below, so this never
        # materializes a whole claim merely because a resident prefers 32 ROI
        # wire frames.
        read_window_items = max(max_items, int(getattr(settings, "storage_read_window_items", max_items)))
        read_request_items = int(getattr(settings, "storage_read_request_items", 64))
        read_request_bytes = int(getattr(settings, "storage_read_request_bytes", 8 * 1024 * 1024))
        read_concurrency = int(getattr(settings, "storage_read_concurrency", 4))
        stopping = Event()
        def predict(batch: _PreparedRoiBatch) -> list[_EvidenceInput]:
            key = ":".join(f"{checkpoint_id}:{observation['id']}" for checkpoint_id, observation, *_ in batch)
            request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"pelagia:recipe-ml-group:{prepared.run_id}:{key}"))
            items = [OracleInferenceItem(
                "versioned_refined_roi", str(observation["id"]), inputs,
                {"project_id": project_id, "recipe_checkpoint_id": checkpoint_id,
                 "recipe_product_sha256": descriptor["sha256"], "classification_input": metadata,
                 **{key: metadata[key] for key in ("feature_values", "feature_provenance") if key in metadata}},
                item_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"pelagia:recipe-ml-item:{prepared.run_id}:{request_id}:{observation['id']}")),
            ) for checkpoint_id, observation, descriptor, inputs, metadata in batch]
            transport_options = {"retain_packed": True} if isinstance(client, OracleInferenceClient) else {}
            replies = client.predict_batch(prepared.model["artifact_id"], items,
                fingerprint=prepared.model["fingerprint_sha256"], task="classification",
                outputs=prepared.model["default_outputs"], request_id=request_id, **transport_options)
            if len(replies) != len(items):
                raise PresetMlEvidenceError("Oracle returned an incomplete grouped evidence batch.")
            return [
                (item.resource_id, str(item.item_id), descriptor, item.metadata["classification_input"], reply)
                for (_, _, descriptor, _, _), item, reply in zip(batch, items, replies, strict=True)
            ]

        def pack(reply_rows: list[_EvidenceInput]) -> None:
            rows = []
            normalized_catalogs: dict[int, list[dict[str, Any]]] = {}
            with measure_phase("ml_evidence.prepare_outcomes"):
                for observation_id, item_id, descriptor, input_metadata, reply in reply_rows:
                    identity = dict(
                        observation_id=observation_id, item_id=item_id,
                        input_sha256=None, model=prepared.model, label_catalog=prepared.label_catalog,
                        descriptor=descriptor, batch_parameters=getattr(reply, "batch_parameters", None),
                        input_metadata=input_metadata,
                    )
                    catalog = getattr(reply, "packed_class_catalog", None)
                    evidence = (self.evidence._evidence(reply.result, **identity) if catalog is None
                                else self.evidence._packed_evidence(reply.result, catalog, **identity))
                    if evidence is None:
                        raise PresetMlEvidenceError(f"Oracle failed to classify observation {observation_id}.")
                    staged = PresetMlEvidenceRepository._evidence_row(observation_id, evidence)
                    if catalog is not None:
                        if id(catalog) not in normalized_catalogs:
                            normalized_catalogs[id(catalog)] = self.evidence._normalize_packed_catalog(
                                catalog, prepared.label_catalog,
                            )
                        staged["_packed_archive"] = {
                            "output": reply.result["output"]["packed_classification"],
                            "catalog": catalog, "normalized_catalog": normalized_catalogs[id(catalog)],
                        }
                    rows.append(staged)
            with measure_phase("ml_evidence.pack_chunk"):
                spool.write(rows)

        def pending() -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
            for unit, observations in entries:
                for observation in observations:
                    yield str(unit["checkpoint_id"]), observation, self.evidence._descriptor(observation)

        def crops() -> Iterator[_PreparedRoi]:
            for group in batched(pending(), read_window_items):
                descriptors = [StoredArray.from_dict(descriptor) for _, _, descriptor in group]
                # Decode whichever chunk arrives first, but keep Oracle batches
                # in source order so a retry constructs the same request IDs.
                prepared_inputs: dict[int, _PreparedRoi] = {}
                next_index = 0
                with closing(read_arrays_prefetched(
                    self.evidence._store(), descriptors, trusted_metadata=True,
                    request_max_items=read_request_items,
                    request_max_bytes=read_request_bytes,
                    max_concurrent_requests=read_concurrency,
                )) as images:
                    for _ in group:
                        with measure_phase("ml_input.read_decode_crop"):
                            index, image = next(images)
                            checkpoint_id, observation, descriptor = group[index]
                            inputs, metadata = self.evidence._classification_inputs(
                                prepared.model, project_id, observation, image,
                            )
                        prepared_inputs[index] = (checkpoint_id, observation, descriptor, inputs, metadata)
                        while next_index in prepared_inputs:
                            yield prepared_inputs.pop(next_index)
                            next_index += 1

        def batches() -> Iterator[_PreparedRoiBatch]:
            batch: _PreparedRoiBatch = []
            used = 0
            for entry in crops():
                admitted = oracle_inputs_admission_bytes(entry[3], entry[4])
                if admitted > max_bytes:
                    raise PresetMlEvidenceError("One ROI exceeds the configured Oracle request budget.")
                if batch and used + admitted > max_bytes:
                    yield batch
                    batch, used = [], 0
                batch.append(entry)
                used += admitted
                if len(batch) == max_items:
                    yield batch
                    batch, used = [], 0
            if batch:
                yield batch

        # Keep prefetch bounded independently of the number of Oracle requests.
        # The coordinator owns lease checks while requests and local packing overlap.
        iterator = batches()
        ready: Queue[_PreparedRoiBatch | object] = Queue(maxsize=2)
        completed_reading = object()
        activity = Event()
        reader_error: list[BaseException] = []

        def publish(batch: _PreparedRoiBatch | object) -> bool:
            while not stopping.is_set():
                try:
                    ready.put(batch, timeout=0.1)
                    activity.set()
                    return True
                except Full:
                    continue
            return False

        def fill_ready_batches() -> None:
            try:
                with closing(iterator):
                    for next_batch in iterator:
                        if not publish(next_batch):
                            break
            except BaseException as exc:
                reader_error.append(exc)
            finally:
                publish(completed_reading)

        # Oracle advertises usable aggregate resident credits.  Pelagia can
        # lower that number for a constrained host but must not silently reduce
        # it because the transport batch size happens to be small.
        capacity = min(
            prepared.max_concurrent_batches,
            int(getattr(settings, "max_concurrent_batches", prepared.max_concurrent_batches)),
        )
        with (
            ThreadPoolExecutor(max_workers=2, thread_name_prefix="pelagia-ml") as pipeline,
            ThreadPoolExecutor(max_workers=capacity, thread_name_prefix="pelagia-oracle") as requests,
        ):
            reading = pipeline.submit(copy_context().run, fill_ready_batches)
            predictions: list[Future[list[_EvidenceInput]]] = []
            writing: Future[None] | None = None
            read_complete = False
            try:
                while not read_complete or predictions or writing is not None:
                    activity.clear()
                    if checkpoint:
                        checkpoint()
                    if writing is not None and writing.done():
                        writing.result()
                        writing = None
                    for prediction in predictions:
                        if prediction.done() and prediction.exception() is not None:
                            prediction.result()
                    if writing is None:
                        completed = next((prediction for prediction in predictions if prediction.done()), None)
                        if completed is not None:
                            predictions.remove(completed)
                            reply_rows = completed.result()
                            writing = pipeline.submit(copy_context().run, pack, reply_rows)
                            writing.add_done_callback(lambda _: activity.set())

                    if not read_complete and len(predictions) < capacity:
                        try:
                            batch = ready.get_nowait()
                        except Empty:
                            with measure_phase("ml_input.wait_for_ready_batch"):
                                activity.wait(timeout=0.25)
                        else:
                            if batch is completed_reading:
                                read_complete = True
                            else:
                                assert isinstance(batch, list)
                                prediction = requests.submit(copy_context().run, predict, batch)
                                prediction.add_done_callback(lambda _: activity.set())
                                predictions.append(prediction)
                            continue
                    elif predictions or writing is not None:
                        activity.wait(timeout=0.25)
                if reader_error:
                    raise reader_error[0]
            finally:
                stopping.set()
                for prediction in predictions:
                    prediction.cancel()
                reading.result()
