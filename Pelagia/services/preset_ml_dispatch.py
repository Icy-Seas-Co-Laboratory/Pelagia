"""Dedicated Oracle evidence consumer for immutable recipe checkpoints."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from itertools import batched
from typing import Any
import uuid

from ..processing.oracle_client import ORACLE_PROTOCOL_MAX_ITEMS, OracleInferenceItem, oracle_image_admission_bytes
from ..services.scientific_array_io import StoredArray, read_arrays

from ..processing.classification import CLASSIFICATION_CROP_POLICY, refined_bbox_classification_crop
from ..storage.preset_ml_handoffs import (
    ML_ZERO_UNIT_WAIT_DETAIL,
    PresetMlHandoffRepository,
)
from .context import AppContext
from .preset_ml_evidence import (
    PreparedPresetMlModel,
    PresetMlEvidenceError,
    PresetMlEvidenceService,
)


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

    def execute(
        self, *, project_id: str, consumer_job_id: str, payload: Mapping[str, Any],
        worker_id: str, lease_token: str, checkpoint: Callable[[], None] | None = None,
        unit_limit: int | None = None,
    ) -> dict[str, Any]:
        handoff_id, payload_producer, request_job_id = self._payload(payload)
        settings = self.context.config.oracle
        if unit_limit is None:
            unit_limit = settings.max_checkpoints_per_ml_claim or None
        units = self.handoffs.claim_units(
            project_id=project_id, handoff_id=handoff_id, consumer_job_id=consumer_job_id,
            worker_id=worker_id, lease_token=lease_token, limit=unit_limit,
            roi_limit=settings.max_rois_per_ml_claim,
        )
        claimed = [str(value["id"]) for value in units]
        completed: list[str] = []
        prepared: PreparedPresetMlModel | None = None
        zero_unit_ids: set[str] = set()
        zero_run_id: str | None = None
        deferred_zero_ids: set[str] = set()
        try:
            nonempty: list[tuple[Mapping[str, Any], list[dict[str, Any]]]] = []
            for unit in units:
                if checkpoint is not None:
                    checkpoint()
                producer = str(unit["producer_job_id"])
                if producer != payload_producer or str(unit.get("request_job_id") or "") != request_job_id:
                    raise PresetMlEvidenceError("ML handoff unit differs from its pinned consumer payload.")
                observations = self.evidence.storage.observations(
                    project_id=project_id, checkpoint_id=str(unit["checkpoint_id"]),
                )
                if not observations:
                    # Do not warm or contact Oracle for empty checkpoints.
                    zero_unit_ids.add(str(unit["id"]))
                else:
                    if prepared is None:
                        prepared = self.evidence.prepare_job(
                            project_id=project_id, job_id=consumer_job_id, source_job_id=producer,
                            settings_job_id=request_job_id,
                            existing_run_id=None if unit.get("inference_run_id") is None
                            else str(unit["inference_run_id"]),
                        )
                    self._verify_target(unit, prepared)
                    nonempty.append((unit, observations))
            if prepared is not None and nonempty:
                self._process_grouped_observations(
                    project_id=project_id, prepared=prepared, entries=nonempty,
                    worker_id=worker_id, lease_token=lease_token, checkpoint=checkpoint,
                )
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
            for unit in units:
                if str(unit["id"]) in zero_unit_ids or str(unit["id"]) in deferred_zero_ids:
                    # Zero-output population is proved at handoff completion;
                    # no Oracle ledger marker is needed for an empty unit.
                    continue
                status = self.evidence.verify_checkpoint(
                    project_id=project_id, checkpoint_id=str(unit["checkpoint_id"]),
                    inference_run_id=prepared.run_id,
                )
                if not status["complete"]:
                    raise PresetMlEvidenceError(
                        "ML evidence remains incomplete after checkpoint inference."
                    )
                self.handoffs.complete_units(
                    project_id=project_id, handoff_id=handoff_id, unit_ids=[str(unit["id"])],
                    inference_run_id=prepared.run_id, consumer_job_id=consumer_job_id,
                    worker_id=worker_id, lease_token=lease_token,
                )
                completed.append(str(unit["id"]))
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
                        "units_completed": len(completed), "completion": dict(state),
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
                    "units_completed": len(completed), "completion": dict(state)}
        return {"status": "waiting_for_producer" if not state.get("producer_closed_at") else "pending",
                "handoff_id": handoff_id, "units_completed": len(completed), "completion": dict(state)}

    def close(self) -> None:
        self.evidence.close()

    def _process_grouped_observations(
        self, *, project_id: str, prepared: PreparedPresetMlModel,
        entries: list[tuple[Mapping[str, Any], list[dict[str, Any]]]], worker_id: str,
        lease_token: str, checkpoint: Callable[[], None] | None,
    ) -> None:
        """Fill Oracle requests across checkpoint units without losing provenance."""
        client, _owned = self.evidence._client()
        max_items = min(int(self.context.config.oracle.max_items_per_request),
                        ORACLE_PROTOCOL_MAX_ITEMS, prepared.effective_max_items)
        max_bytes = int(self.context.config.oracle.max_payload_bytes)
        batch: list[tuple[str, dict[str, Any], dict[str, Any], Any, dict[str, Any]]] = []
        used = 0

        def flush() -> None:
            nonlocal batch, used
            if not batch:
                return
            key = ":".join(f"{checkpoint_id}:{observation['id']}" for checkpoint_id, observation, *_ in batch)
            request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"pelagia:recipe-ml-group:{prepared.run_id}:{key}"))
            items = [OracleInferenceItem(
                "versioned_refined_roi", str(observation["id"]), {"image": crop},
                {"project_id": project_id, "recipe_checkpoint_id": checkpoint_id,
                 "recipe_product_sha256": descriptor["sha256"], "classification_input": metadata},
                item_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"pelagia:recipe-ml-item:{prepared.run_id}:{request_id}:{observation['id']}")),
            ) for checkpoint_id, observation, descriptor, crop, metadata in batch]
            attested = client.prepare_items(items, request_id=request_id)
            self.evidence.storage.reserve_cross_checkpoint_batch(
                project_id=project_id, inference_run_id=prepared.run_id, request_id=request_id,
                items=[{"checkpoint_id": checkpoint_id, "observation_id": item.resource_id,
                        "item_id": item.item_id, "input_sha256": str(att.input_sha256)}
                       for (checkpoint_id, *_), item, att in zip(batch, items, attested, strict=True)],
                worker_id=worker_id, lease_token=lease_token,
            )
            if checkpoint:
                checkpoint()
            replies = client.predict_batch(prepared.model["artifact_id"], items,
                fingerprint=prepared.model["fingerprint_sha256"], task=prepared.model["task"],
                outputs=prepared.model["default_outputs"], request_id=request_id)
            if len(replies) != len(items):
                raise PresetMlEvidenceError("Oracle returned an incomplete grouped evidence batch.")
            outcomes = []
            for (_checkpoint_id, observation, descriptor, _crop, _metadata), item, att, reply in zip(batch, items, attested, replies, strict=True):
                evidence = self.evidence._evidence(reply.result, observation_id=str(observation["id"]),
                    item_id=item.item_id, input_sha256=str(att.input_sha256), model=prepared.model,
                    label_catalog=prepared.label_catalog, descriptor=descriptor,
                    batch_parameters=getattr(reply, "batch_parameters", None))
                outcomes.append({"observation_id": str(observation["id"]), "item_id": item.item_id,
                    "input_sha256": str(att.input_sha256), "status": "succeeded" if evidence else "failed",
                    "detail": {} if evidence else dict(reply.result.get("error") or {}), "evidence": evidence})
            self.evidence.storage.commit_observation_batch(project_id=project_id,
                inference_run_id=prepared.run_id, request_id=request_id, results=outcomes,
                worker_id=worker_id, lease_token=lease_token)
            batch, used = [], 0

        def pending() -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
            for unit, observations in entries:
                checkpoint_id = str(unit["checkpoint_id"])
                done = self.evidence.storage.completed_observation_ids(
                    project_id=project_id, inference_run_id=prepared.run_id,
                    checkpoint_id=checkpoint_id, observation_ids=[str(row["id"]) for row in observations],
                )
                for observation in observations:
                    if str(observation["id"]) not in done:
                        yield checkpoint_id, observation, self.evidence._descriptor(observation)

        for group in batched(pending(), max_items):
            if checkpoint:
                checkpoint()
            descriptors = [StoredArray.from_dict(descriptor) for _, _, descriptor in group]
            images = read_arrays(self.evidence._store(), descriptors, trusted_metadata=True)
            for (checkpoint_id, observation, descriptor), image in zip(group, images, strict=True):
                self.evidence._validate_array(image, descriptor, str(observation["id"]))
                crop = refined_bbox_classification_crop(image, observation)
                entry = (checkpoint_id, observation, descriptor, crop.image, crop.metadata)
                admitted = oracle_image_admission_bytes(crop.image, crop.metadata)
                if batch and (len(batch) >= max_items or used + admitted > max_bytes):
                    flush()
                if admitted > max_bytes:
                    raise PresetMlEvidenceError("One ROI exceeds the configured Oracle request budget.")
                batch.append(entry)
                used += admitted
        flush()
