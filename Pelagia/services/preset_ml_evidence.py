"""Pinned Oracle evidence stage for durable preset-recipe observations."""

from __future__ import annotations

import math
import hashlib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..processing.classification import CLASSIFICATION_CROP_POLICY, refined_bbox_classification_crop
from ..processing.frame_codec import decode_array_payload, encode_array_payload
from ..processing.oracle_client import (
    ORACLE_PROTOCOL_MAX_ITEMS,
    OracleInferenceClient,
    OracleInferenceError,
    OracleInferenceItem,
    OracleUnavailableError,
    oracle_inputs_admission_bytes,
    resolved_oracle_max_items,
)
from ..processing.oracle_evidence import json_image_output, normalize_image_output
from ..services.scientific_array_io import StoredArray, read_array
from ..storage.preset_ml_evidence import PresetMlEvidenceRepository
from .context import AppContext
from .oracle_feature_inputs import resolve_model_features
from .explorer_oracle_evidence import (
    ExplorerOracleEvidenceError,
    ExplorerOracleEvidenceService,
    _readable_class_row,
    _sealed_label_catalog,
)


class PresetMlEvidenceError(RuntimeError):
    """The durable ML stage cannot complete without weakening provenance."""


class PresetMlEvidenceUnavailable(PresetMlEvidenceError):
    """The pinned Oracle service or artifact is unavailable."""


ORACLE_PROTOCOL_MAX_INPUT_BYTES = 32 * 1024 * 1024
# A host-local guardrail.  The configured value can lower the aggregate
# resident credits reported by Oracle Builder without changing its admission
# policy or assuming one process per GPU.
MAX_CONCURRENT_ML_BATCHES = 8


@dataclass(frozen=True, slots=True)
class PreparedPresetMlModel:
    project_id: str
    job_id: str
    run_id: str
    model: dict[str, Any]
    detail: dict[str, Any]
    label_catalog: Any
    effective_max_items: int = ORACLE_PROTOCOL_MAX_ITEMS
    max_concurrent_batches: int = 1


def _embedding_summary(value: np.ndarray | None, normalized: bool | None) -> dict[str, Any] | None:
    if value is None:
        return None
    vector = np.asarray(value)
    return {
        "dimension": int(vector.size),
        "dtype": str(vector.dtype),
        "normalized": normalized,
        "l2_norm": float(np.linalg.norm(vector)),
    }


class PresetMlEvidenceService:
    """Execute and verify one immutable ML stage after Review projection.

    Oracle requests are bounded by both item count and input bytes.  This keeps
    request memory and retry correlation bounded independently of ROI size; the
    service never accumulates a full asset's decoded population.
    """

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Preset ML evidence requires a PostgreSQL repository.")
        self.context = context
        self.storage = PresetMlEvidenceRepository(context.repository)
        self._owned_client: Any | None = None

    def process_checkpoint(
        self, *, project_id: str, checkpoint_id: str,
        consumer_job_id: str | None = None,
        source_job_id: str | None = None,
        execution_job_id: str | None = None,
        ml_stage: Mapping[str, Any] | None = None,
        in_memory_rois: Mapping[str, np.ndarray] | None = None,
        in_memory_roi_payloads: Mapping[str, bytes] | None = None,
        worker_id: str | None = None, lease_token: str | None = None,
        checkpoint: Callable[[], None] | None = None,
        prepared_model: PreparedPresetMlModel | None = None,
    ) -> dict[str, Any]:
        saved = self.storage.checkpoint(
            project_id=project_id, checkpoint_id=checkpoint_id,
            # A dedicated ML consumer is authorized by its own job lease, but
            # its immutable inputs belong to the producing recipe job.  The
            # handoff service validates that binding before reaching here;
            # this lookup deliberately reads the source checkpoint directly.
            consumer_job_id=consumer_job_id if source_job_id is None else None,
        )
        producer_job_id = str(saved.get("producer_job_id") or saved["job_id"])
        if source_job_id is not None and producer_job_id != str(source_job_id):
            raise PresetMlEvidenceError(
                "ML handoff checkpoint does not belong to its pinned producer job."
            )
        execution_job_id = str(execution_job_id or consumer_job_id or saved["job_id"])
        preset = dict(((saved.get("job_payload") or {}).get("registered_preset_recipe") or {}).get("preset") or {})
        settings = dict(preset.get("settings") or {})
        stage = dict(ml_stage or settings.get("ml_evidence") or {"enabled": False})
        if not stage.get("enabled"):
            raise PresetMlEvidenceError("This preset revision has no enabled ML evidence stage.")
        observations = self.storage.observations(project_id=project_id, checkpoint_id=checkpoint_id)
        if len(observations) != int(saved["observation_count"]):
            raise PresetMlEvidenceError("Review projection cardinality differs from its checkpoint marker.")
        supplied = {str(key): np.asarray(value) for key, value in (in_memory_rois or {}).items()}
        supplied_payloads: dict[str, bytes] = {}
        for key, value in (in_memory_roi_payloads or {}).items():
            if not isinstance(value, (bytes, bytearray, memoryview)):
                raise PresetMlEvidenceError("In-memory ROI payloads must be encoded bytes.")
            supplied_payloads[str(key)] = bytes(value)
        observation_ids = {str(row["id"]) for row in observations}
        unknown = sorted((set(supplied) | set(supplied_payloads)) - observation_ids)
        if unknown:
            raise PresetMlEvidenceError("In-memory ROI inputs contain observations outside this checkpoint.")

        # Valid zero-output checkpoints never submit inference. The durable
        # marker distinguishes this from an interrupted stage; catalog access
        # is skipped too when the caller supplies the job-level attestation.
        if not observations:
            client = None
            try:
                if prepared_model is None:
                    client, _owned = self._client()
                    prepared = self.prepare_job(
                        project_id=project_id, job_id=execution_job_id,
                        source_job_id=producer_job_id, client=client,
                    )
                else:
                    prepared = prepared_model
                self._validate_prepared(prepared, project_id, execution_job_id, stage)
                model, run = prepared.model, {"id": prepared.run_id}
                self.storage.complete_zero_checkpoint(
                    project_id=project_id, inference_run_id=str(run["id"]),
                    checkpoint_id=checkpoint_id, worker_id=worker_id, lease_token=lease_token,
                )
            except PresetMlEvidenceError:
                raise
            except OracleUnavailableError as exc:
                raise PresetMlEvidenceUnavailable(
                    f"Oracle Builder ML evidence is unavailable: {exc}"
                ) from exc
            except (ExplorerOracleEvidenceError, OracleInferenceError, OSError, ValueError) as exc:
                raise PresetMlEvidenceError(f"Oracle Builder ML evidence is invalid: {exc}") from exc
            return {
                "status": "completed_zero", "checkpoint_id": checkpoint_id,
                "inference_run_id": str(run["id"]),
                "counts": {"requested": 0, "succeeded": 0, "failed": 0},
            }

        client, _owned = self._client()
        try:
            prepared = prepared_model or self.prepare_job(
                project_id=project_id, job_id=execution_job_id,
                source_job_id=producer_job_id, client=client,
            )
            self._validate_prepared(prepared, project_id, execution_job_id, stage)
            model, label_catalog = prepared.model, prepared.label_catalog
            run = {"id": prepared.run_id}
            succeeded = failed = stored_reloads = 0
            completed_observations = self.storage.completed_observation_ids(
                project_id=project_id, inference_run_id=str(run["id"]),
                checkpoint_id=checkpoint_id,
                observation_ids=[str(observation["id"]) for observation in observations],
            )
            max_items = min(
                int(self.context.config.oracle.max_items_per_request),
                ORACLE_PROTOCOL_MAX_ITEMS,
                prepared.effective_max_items,
            )
            max_input_bytes = min(
                int(self.context.config.oracle.max_payload_bytes), ORACLE_PROTOCOL_MAX_INPUT_BYTES,
            )
            batch: list[tuple[dict[str, Any], dict[str, Any], dict[str, np.ndarray], dict[str, Any]]] = []
            batch_bytes = 0

            def flush() -> tuple[int, int]:
                nonlocal batch, batch_bytes
                if not batch:
                    return 0, 0
                observation_keys = [str(value[0]["id"]) for value in batch]
                request_id = str(uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"pelagia:recipe-ml-request:{run['id']}:{':'.join(observation_keys)}",
                ))
                items: list[OracleInferenceItem] = []
                for observation, descriptor, inputs, crop_metadata in batch:
                    observation_id = str(observation["id"])
                    item_id = str(uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"pelagia:recipe-ml-item:{run['id']}:{request_id}:{observation_id}",
                    ))
                    items.append(OracleInferenceItem(
                        "versioned_refined_roi", observation_id, inputs,
                        {
                            "project_id": project_id,
                            "recipe_checkpoint_id": checkpoint_id,
                            "recipe_product_sha256": descriptor["sha256"],
                            "classification_input": crop_metadata,
                            **{key: crop_metadata[key] for key in ("feature_values", "feature_provenance") if key in crop_metadata},
                        }, item_id=item_id,
                    ))
                attested = client.prepare_items(items, request_id=request_id)
                self.storage.reserve_observation_batch(
                    project_id=project_id, inference_run_id=str(run["id"]),
                    checkpoint_id=checkpoint_id, request_id=request_id,
                    items=[{
                        "observation_id": item.resource_id,
                        "item_id": item.item_id,
                        "input_sha256": str(prepared_item.input_sha256),
                    } for item, prepared_item in zip(items, attested, strict=True)],
                    worker_id=worker_id, lease_token=lease_token,
                )
                if checkpoint is not None:
                    checkpoint()
                responses = client.predict_batch(
                    model["artifact_id"], items, fingerprint=model["fingerprint_sha256"],
                    task="classification", outputs=model["default_outputs"], request_id=request_id,
                )
                if len(responses) != len(items):
                    raise PresetMlEvidenceError("Oracle returned an incomplete ML evidence batch.")
                if checkpoint is not None:
                    checkpoint()
                outcomes = []
                ok = bad = 0
                for (observation, descriptor, _crop_image, _crop_metadata), item, prepared_item, response in zip(
                    batch, items, attested, responses, strict=True,
                ):
                    row = response.result
                    evidence = self._evidence(
                        row, observation_id=str(observation["id"]), item_id=item.item_id,
                        input_sha256=str(prepared_item.input_sha256), model=model,
                        label_catalog=label_catalog, descriptor=descriptor,
                        batch_parameters=getattr(response, "batch_parameters", None),
                        input_metadata=item.metadata["classification_input"],
                    )
                    status = "succeeded" if evidence is not None else "failed"
                    outcomes.append({
                        "observation_id": str(observation["id"]),
                        "item_id": item.item_id,
                        "input_sha256": str(prepared_item.input_sha256),
                        "status": status,
                        "detail": dict(row.get("error") or {}) if evidence is None else {},
                        "evidence": evidence,
                    })
                    ok += status == "succeeded"
                    bad += status == "failed"
                self.storage.commit_observation_batch(
                    project_id=project_id, inference_run_id=str(run["id"]),
                    request_id=request_id, results=outcomes,
                    worker_id=worker_id, lease_token=lease_token,
                )
                batch, batch_bytes = [], 0
                return ok, bad

            for observation in observations:
                if checkpoint is not None:
                    checkpoint()
                observation_id = str(observation["id"])
                if observation_id in completed_observations:
                    succeeded += 1
                    continue
                descriptor = self._descriptor(observation)
                payload = supplied_payloads.get(observation_id)
                fresh = supplied.get(observation_id)
                image = None
                if payload is not None:
                    image = self._canonical_payload_input(payload, descriptor, observation_id)
                elif fresh is not None:
                    self._validate_array(fresh, descriptor, observation_id)
                    image = self._canonical_memory_input(fresh, descriptor)
                # Oracle always consumes the canonical retained decode. On the
                # fresh path we reproduce and decode the just-published bytes in
                # RAM; nondeterministic codec output falls back to the verified
                # stored payload rather than changing retry pixels.
                if image is None:
                    image = read_array(
                        self._store(), StoredArray.from_dict(descriptor), trusted_metadata=True,
                    )
                    stored_reloads += 1
                self._validate_array(image, descriptor, observation_id)
                inputs, metadata = self._classification_inputs(model, project_id, observation, image)
                admitted = oracle_inputs_admission_bytes(inputs, metadata)
                if batch and (len(batch) >= max_items or batch_bytes + admitted > max_input_bytes):
                    ok, bad = flush()
                    succeeded += ok
                    failed += bad
                if admitted > max_input_bytes:
                    raise PresetMlEvidenceError("One ROI exceeds the configured Oracle request budget.")
                batch.append((observation, descriptor, inputs, metadata))
                batch_bytes += admitted
            ok, bad = flush()
            succeeded += ok
            failed += bad
        except PresetMlEvidenceError:
            raise
        except OracleUnavailableError as exc:
            raise PresetMlEvidenceUnavailable(f"Oracle Builder ML evidence is unavailable: {exc}") from exc
        except (ExplorerOracleEvidenceError, OracleInferenceError, OSError, ValueError) as exc:
            raise PresetMlEvidenceError(f"Oracle Builder ML evidence is invalid: {exc}") from exc
        return {
            "status": "complete" if not failed else "partial",
            "checkpoint_id": checkpoint_id,
            "inference_run_id": str(run["id"]),
            "counts": {"requested": len(observations), "succeeded": succeeded, "failed": failed,
                       "stored_reloads": stored_reloads},
        }

    def verify_checkpoint(
        self, *, project_id: str, checkpoint_id: str,
        inference_run_id: str | None = None,
    ) -> dict[str, Any]:
        return self.storage.checkpoint_status(
            project_id=project_id, checkpoint_id=checkpoint_id,
            inference_run_id=inference_run_id,
        )

    def prepare_job(
        self, *, project_id: str, job_id: str, source_job_id: str | None = None,
        settings_job_id: str | None = None,
        existing_run_id: str | None = None,
        client: Any | None = None,
    ) -> PreparedPresetMlModel:
        """Attest a model for an execution job using a pinned recipe source.

        ``job_id`` owns the inference-run ledger and lease fence. Normally it
        is also the source recipe job; asynchronous ML handoffs instead use a
        distinct consumer job and pass the immutable producer as
        ``source_job_id``. Keeping those identities separate prevents a
        completed CPU producer from granting a later ML worker publication
        authority.
        """
        source_job_id = str(source_job_id or job_id)
        settings_job_id = str(settings_job_id or source_job_id)
        with self.context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT payload FROM {self.context.repository.schema}.processing_jobs
                    WHERE id = %s AND project_id = %s""", (settings_job_id, project_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise KeyError(job_id)
        preset = dict(((row.get("payload") or {}).get("registered_preset_recipe") or {}).get("preset") or {})
        stage = dict((preset.get("settings") or {}).get("ml_evidence") or {"enabled": False})
        if not stage.get("enabled"):
            raise PresetMlEvidenceError("This preset job has no enabled ML evidence stage.")
        if client is None:
            client, _owned = self._client()
        try:
            detail = client.get_model(stage["model_ref"])
            model = ExplorerOracleEvidenceService._validated_model(detail, stage["model_ref"])
            if model["fingerprint_sha256"] != stage["model_fingerprint_sha256"]:
                raise PresetMlEvidenceError(
                    "Oracle model fingerprint changed after preset revision was saved."
                )
            warm = client.warm_model(model["artifact_id"], model["fingerprint_sha256"])
            # ``fleet_max_concurrent_batches`` is the aggregate capacity of
            # the compatible resident GPU fleet.  Older Oracle deployments
            # expose only the single-resident value, which remains a safe
            # compatibility fallback.
            batch_capacity = (
                warm.get("fleet_max_concurrent_batches", warm.get("max_concurrent_batches"))
                if isinstance(warm, Mapping) else None
            )
            configured_batch_cap = int(getattr(
                self.context.config.oracle, "max_concurrent_batches", MAX_CONCURRENT_ML_BATCHES,
            ))
            max_concurrent_batches = (
                min(batch_capacity, MAX_CONCURRENT_ML_BATCHES, configured_batch_cap)
                if type(batch_capacity) is int and batch_capacity > 0 else 1
            )
            effective_max_items = (
                client.effective_max_items(model["artifact_id"], model["fingerprint_sha256"])
                if callable(getattr(client, "effective_max_items", None))
                else resolved_oracle_max_items(
                    warm,
                    configured_limit=int(self.context.config.oracle.max_items_per_request),
                )
            )
            parameters = self._job_parameters(preset, stage, model_task=model["task"])
            if existing_run_id is None:
                run = self.storage.create_run(
                    project_id=project_id, job_id=job_id,
                    model_ref=model["artifact_id"], fingerprint=model["fingerprint_sha256"],
                    model_task=model["task"], parameters=parameters,
                )
            else:
                with self.context.repository.connect() as connection, connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT * FROM {self.context.repository.schema}.classification_inference_runs
                            WHERE id=%s AND project_id=%s AND job_id=%s FOR SHARE""",
                        (existing_run_id, project_id, job_id),
                    )
                    run = cursor.fetchone()
                if run is None or (
                    str(run.get("oracle_artifact_id") or run.get("model_selector")) != model["artifact_id"]
                    or str(run.get("oracle_artifact_fingerprint_sha256") or "") != model["fingerprint_sha256"]
                ):
                    raise PresetMlEvidenceError("Adopted ML run differs from its pinned model.")
            artifact_model = {
                **dict(detail), "artifact_id": model["artifact_id"],
                "artifact_fingerprint": model["fingerprint_sha256"], "task": model["task"],
            }
            capabilities = detail.get("capabilities")
            sealed_labels = None
            if model["task"] in {"classification", "embedding"} and isinstance(
                capabilities, Mapping,
            ):
                candidate_labels = capabilities.get("labels")
                if model["task"] == "classification" or candidate_labels:
                    sealed_labels = candidate_labels
            self.storage.ensure_model_artifact(
                project_id=project_id, inference_run_id=str(run["id"]),
                model=artifact_model, labels=sealed_labels,
            )
            return PreparedPresetMlModel(
                project_id=project_id, job_id=job_id, run_id=str(run["id"]),
                model=model, detail=dict(detail),
                label_catalog=_sealed_label_catalog(detail["capabilities"]),
                effective_max_items=effective_max_items,
                max_concurrent_batches=max_concurrent_batches,
            )
        except PresetMlEvidenceError:
            raise
        except OracleUnavailableError as exc:
            raise PresetMlEvidenceUnavailable(
                f"Oracle Builder ML evidence is unavailable: {exc}"
            ) from exc
        except (ExplorerOracleEvidenceError, OracleInferenceError, OSError, ValueError) as exc:
            raise PresetMlEvidenceError(f"Oracle Builder ML evidence is invalid: {exc}") from exc

    def verify_job(self, *, project_id: str, job_id: str) -> dict[str, Any]:
        with self.context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT producer_job_id,status,inference_run_id
                    FROM {self.context.repository.schema}.preset_ml_handoffs
                    WHERE project_id=%s AND consumer_job_id=%s FOR SHARE""",
                (project_id, job_id),
            )
            handoff = cursor.fetchone()
            cursor.execute(
                f"""SELECT reuse.producer_job_id
                    FROM {self.context.repository.schema}.recipe_analysis_reuse_consumers reuse
                    JOIN {self.context.repository.schema}.processing_jobs consumer
                      ON consumer.id=reuse.consumer_job_id AND consumer.project_id=reuse.project_id
                    WHERE reuse.project_id=%s AND reuse.consumer_job_id=%s
                      AND consumer.payload #>> '{{registered_preset_recipe,reuse,mode}}' = 'ml_only'""",
                (project_id, job_id),
            )
            binding = cursor.fetchone()
            checkpoint_job_id = str(
                handoff["producer_job_id"] if handoff else binding["producer_job_id"] if binding else job_id
            )
            cursor.execute(
                f"""SELECT id FROM {self.context.repository.schema}.processing_recipe_checkpoints
                    WHERE project_id = %s AND job_id = %s ORDER BY completed_at, id""",
                (project_id, checkpoint_job_id),
            )
            checkpoint_ids = [str(row["id"]) for row in cursor.fetchall()]
            cursor.execute(
                f"""SELECT id, status, metadata FROM {self.context.repository.schema}.classification_inference_runs
                    WHERE project_id=%s AND job_id=%s AND oracle_artifact_id IS NOT NULL""",
                (project_id, job_id),
            )
            run = cursor.fetchone()
        statuses = [
            self.verify_checkpoint(
                project_id=project_id, checkpoint_id=value,
                inference_run_id=None if run is None else str(run["id"]),
            )
            for value in checkpoint_ids
        ]
        zero_job = dict(((run or {}).get("metadata") or {}).get("recipe_ml_evidence") or {})
        completed_zero_job = (
            not statuses and (run or {}).get("status") == "complete"
            and zero_job.get("complete") is True and zero_job.get("completed_zero") is True
        )
        complete = completed_zero_job or (bool(statuses) and all(row["complete"] for row in statuses))
        if handoff is not None:
            complete = complete and handoff.get("status") == "complete" and (
                handoff.get("inference_run_id") is None
                or run is not None and str(handoff["inference_run_id"]) == str(run["id"])
            )
        return {
            "job_id": job_id,
            "checkpoint_count": len(statuses),
            "expected": sum(row["expected"] for row in statuses),
            "succeeded": sum(row["succeeded"] for row in statuses),
            "failed": sum(row["failed"] for row in statuses),
            "completed_zero_checkpoints": sum(row["completed_zero"] for row in statuses),
            "completed_zero_job": completed_zero_job,
            "complete": complete,
            "checkpoints": statuses,
        }

    def complete_run(
        self, *, project_id: str, job_id: str,
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        verified = self.verify_job(project_id=project_id, job_id=job_id)
        if not verified["complete"]:
            incomplete = [row for row in verified["checkpoints"] if not row["complete"]]
            raise PresetMlEvidenceError(
                "ML evidence ledger is incomplete for this recipe job: "
                f"{verified['succeeded']} of {verified['expected']} observations have succeeded; "
                f"incomplete checkpoints: {incomplete[:5]}."
            )
        return self.storage.complete_run(
            project_id=project_id, job_id=job_id,
            metadata={"recipe_ml_evidence": verified},
            worker_id=worker_id, lease_token=lease_token,
        )

    def complete_zero_job(
        self, *, project_id: str, job_id: str,
        result_proof: Mapping[str, Any], worker_id: str | None = None,
        lease_token: str | None = None,
        prepared_model: PreparedPresetMlModel | None = None,
        source_job_id: str | None = None,
        settings_job_id: str | None = None,
        handoff_id: str | None = None,
    ) -> dict[str, Any]:
        if handoff_id is None:
            if (
                result_proof.get("completion") != "completed_with_warning_no_valid_outputs"
                or result_proof.get("valid_output_population") != 0
                or result_proof.get("frame_count") != 0
                or result_proof.get("product_count") != 0
                or not result_proof.get("warnings")
            ):
                raise PresetMlEvidenceError(
                    "Zero-output ML completion requires explicit recipe result proof."
                )
        else:
            from ..storage.preset_ml_handoffs import PresetMlHandoffRepository

            handoff = PresetMlHandoffRepository(
                self.context.repository
            ).completion_state(project_id=project_id, handoff_id=handoff_id)
            if (
                str(handoff.get("producer_job_id")) != str(source_job_id)
                or handoff.get("producer_closed_at") is None
                or int(handoff.get("expected_observation_count") or 0) != 0
                or int(handoff.get("observation_count") or 0) != 0
                or int(handoff.get("expected_checkpoint_count") or 0)
                   != int(handoff.get("checkpoint_count") or 0)
                or int(result_proof.get("frame_count", -1))
                   != int(handoff.get("checkpoint_count") or 0)
            ):
                raise PresetMlEvidenceError(
                    "Zero-observation ML completion differs from its closed handoff proof."
                )
        with self.context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT payload FROM {self.context.repository.schema}.processing_jobs
                    WHERE id=%s AND project_id=%s""",
                (settings_job_id or source_job_id or job_id, project_id),
            )
            job = cursor.fetchone()
        if job is None:
            raise KeyError(job_id)
        preset = dict(((job.get("payload") or {}).get("registered_preset_recipe") or {}).get("preset") or {})
        stage = dict((preset.get("settings") or {}).get("ml_evidence") or {})
        if not stage.get("enabled"):
            raise PresetMlEvidenceError("This preset job has no enabled ML evidence stage.")
        if prepared_model is not None:
            self._validate_prepared(prepared_model, project_id, job_id, stage)
            run = {"id": prepared_model.run_id}
        else:
            run = self.storage.create_run(
                project_id=project_id, job_id=job_id,
                model_ref=stage["model_ref"], fingerprint=stage["model_fingerprint_sha256"],
                model_task="unattested_zero",
                parameters=self._job_parameters(preset, stage, model_task=None),
            )
        return self.storage.complete_run(
            project_id=project_id, job_id=job_id,
            metadata={"recipe_ml_evidence": {"complete": True, "completed_zero": True,
                                               "result_proof": dict(result_proof),
                                               "handoff_id": handoff_id}},
            worker_id=worker_id, lease_token=lease_token,
        )

    def _client(self) -> tuple[Any, bool]:
        if self.context.oracle is not None and all(
            hasattr(self.context.oracle, name)
            for name in ("get_model", "warm_model", "prepare_items", "predict_batch")
        ):
            return self.context.oracle, False
        if not self.context.config.oracle.enabled:
            raise PresetMlEvidenceUnavailable("Oracle Builder inference is disabled.")
        if self._owned_client is None:
            self._owned_client = OracleInferenceClient(self.context.config.oracle)
        return self._owned_client, True

    def close(self) -> None:
        """Close only the HTTP client constructed by this service instance."""
        client, self._owned_client = self._owned_client, None
        if client is not None and hasattr(client, "close"):
            client.close()

    def _classification_inputs(
        self, model: Mapping[str, Any], project_id: str,
        observation: Mapping[str, Any], image: np.ndarray,
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        required = model.get("required_inputs") or []
        mask = None
        if "refined_mask" in [*required, *(model.get("optional_inputs") or [])]:
            descriptor = (observation.get("metadata") or {}).get("recipe_product_descriptors", {}).get("mask")
            if descriptor:
                mask = read_array(self._store(), StoredArray.from_dict(descriptor), trusted_metadata=True)
                self._validate_array(mask, descriptor, str(observation["id"]))
            elif "refined_mask" in required:
                raise PresetMlEvidenceError("The selected artifact requires a retained refined mask.")
        crop = refined_bbox_classification_crop(image, observation, refined_mask=mask)
        repository = self.context.repository
        features = resolve_model_features(
            repository, project_id, model,
            lambda: repository.get_frame(str(observation["frame_id"]), project_id=project_id),
        )
        return crop.inputs, crop.metadata | features

    def _store(self) -> Any:
        store = getattr(self.context.repository, "hot_store", None) or getattr(self.context, "hot_storage", None)
        if store is None:
            raise PresetMlEvidenceError("Hot scientific array storage is unavailable.")
        return store

    @staticmethod
    def _descriptor(observation: Mapping[str, Any]) -> dict[str, Any]:
        metadata = dict(observation.get("metadata") or {})
        descriptor = dict((metadata.get("recipe_product_descriptors") or {}).get("roi") or {})
        if not descriptor:
            raise PresetMlEvidenceError("Projected observation has no frozen recipe ROI descriptor.")
        return descriptor

    @staticmethod
    def _validate_array(image: np.ndarray, descriptor: Mapping[str, Any], observation_id: str) -> None:
        value = np.asarray(image)
        if (
            value.dtype.str != descriptor.get("dtype")
            or list(value.shape) != list(descriptor.get("shape") or [])
            or value.nbytes != descriptor.get("byte_count")
        ):
            raise PresetMlEvidenceError(
                f"In-memory ROI {observation_id} differs from its frozen product descriptor."
            )

    @staticmethod
    def _canonical_memory_input(
        image: np.ndarray, descriptor: Mapping[str, Any],
    ) -> np.ndarray | None:
        try:
            payload, actual_encoding, actual_format = encode_array_payload(
                np.asarray(image), str(descriptor["encoding"]), quality=descriptor.get("quality"),
            )
        except Exception:
            return None
        if (
            actual_encoding != descriptor.get("encoding")
            or actual_format != descriptor.get("format")
            or hashlib.sha256(payload).hexdigest() != descriptor.get("sha256")
            or (
                descriptor.get("payload_byte_count") is not None
                and len(payload) != descriptor.get("payload_byte_count")
            )
        ):
            return None
        try:
            return np.asarray(decode_array_payload(payload, {
                "kvstore_encoding": descriptor["encoding"],
                "kvstore_format": descriptor["format"],
                "dtype": descriptor["dtype"],
                "shape": list(descriptor["shape"]),
            }))
        except Exception as exc:
            raise PresetMlEvidenceError(
                f"Fresh retained ROI bytes could not be decoded for inference: {exc}"
            ) from exc

    @staticmethod
    def _canonical_payload_input(
        payload: bytes, descriptor: Mapping[str, Any], observation_id: str,
    ) -> np.ndarray:
        """Verify and decode the exact acknowledged product bytes for inference."""
        expected_length = descriptor.get("payload_byte_count")
        if (
            expected_length is not None and len(payload) != expected_length
        ) or hashlib.sha256(payload).hexdigest() != descriptor.get("sha256"):
            raise PresetMlEvidenceError(
                f"In-memory ROI payload {observation_id} does not match its frozen product descriptor."
            )
        try:
            return np.asarray(decode_array_payload(payload, {
                "kvstore_encoding": descriptor["encoding"],
                "kvstore_format": descriptor["format"],
                "dtype": descriptor["dtype"],
                "shape": list(descriptor["shape"]),
            }))
        except Exception as exc:
            raise PresetMlEvidenceError(
                f"Fresh retained ROI payload {observation_id} could not be decoded for inference: {exc}"
            ) from exc

    @staticmethod
    def _job_parameters(
        preset: Mapping[str, Any], stage: Mapping[str, Any], *,
        model_task: str | None,
    ) -> dict[str, Any]:
        return {
            "preset_ml_evidence": True,
            "preset_revision_id": preset.get("preset_revision_id"),
            "recipe_hash": preset.get("config_hash"),
            "model_ref": stage["model_ref"],
            "model_fingerprint_sha256": stage["model_fingerprint_sha256"],
            "model_task": model_task,
            "input_crop_policy": CLASSIFICATION_CROP_POLICY,
        }

    @staticmethod
    def _validate_prepared(
        prepared: PreparedPresetMlModel, project_id: str, job_id: str,
        stage: Mapping[str, Any],
    ) -> None:
        if (
            prepared.project_id != project_id or prepared.job_id != job_id
            or prepared.model.get("artifact_id") != stage.get("model_ref")
            or prepared.model.get("fingerprint_sha256") != stage.get("model_fingerprint_sha256")
        ):
            raise PresetMlEvidenceError("Prepared ML model does not match this immutable recipe job.")

    @staticmethod
    def _packed_evidence(
        row: dict[str, Any], catalog: list[dict[str, Any]], **identity: Any,
    ) -> dict[str, Any] | None:
        """Project a typed reply without expanding its full vectors into JSON."""
        packed = row["output"]["packed_classification"]
        output = dict(packed["fields"])
        scores = packed["class_probabilities"]
        prototype = packed.get("prototype_similarity_meta") or output.get("prototype_similarity")
        selected = {candidate for candidate in (
            (output.get("primary_decision") or {}).get("class_index"),
            (prototype or {}).get("predicted_class"),
        ) if isinstance(candidate, int) and 0 <= candidate < len(scores)}
        order = np.argsort(-scores, kind="stable").tolist()
        selected.update(order[:5])
        embedding = packed.get("embedding_meta")
        if embedding is not None:
            embedding = {**embedding, "values": packed["embedding_values"]}
        output.update(
            class_probabilities={
                **packed["class_probabilities_meta"],
                "classes": [{**catalog[index], "probability": float(scores[index])}
                            for index in order if index in selected],
            },
            prototype_similarity=prototype,
            embedding=embedding,
        )
        return PresetMlEvidenceService._evidence({**row, "output": output}, include_raw_output=False, **identity)

    @staticmethod
    def _normalize_packed_catalog(catalog: list[dict[str, Any]], label_catalog: Any) -> list[dict[str, Any]]:
        return [_readable_class_row(value, label_catalog) for value in catalog]

    @staticmethod
    def _evidence(
        row: Any, *, observation_id: str, item_id: str, input_sha256: str | None,
        model: Mapping[str, Any], label_catalog: Any, descriptor: Mapping[str, Any],
        batch_parameters: Mapping[str, Any] | None = None,
        input_metadata: Mapping[str, Any] | None = None,
        include_raw_output: bool = True,
    ) -> dict[str, Any] | None:
        if not isinstance(row, dict) or row.get("item_id") != item_id:
            raise PresetMlEvidenceError("Oracle returned evidence for a different observation.")
        if input_sha256 is not None and row.get("input_sha256") != input_sha256:
            raise PresetMlEvidenceError("Oracle returned evidence for different ROI pixels.")
        returned_model = dict(row.get("model") or {})
        if (
            returned_model.get("artifact_id") != model["artifact_id"]
            or returned_model.get("artifact_fingerprint") != model["fingerprint_sha256"]
        ):
            raise PresetMlEvidenceError("Oracle returned evidence from a different model artifact.")
        if row.get("status") != "ok":
            return None
        output = row.get("output")
        if not isinstance(output, dict):
            raise PresetMlEvidenceError("Oracle returned an empty evidence output.")
        normalized = normalize_image_output(output, expected_task=str(model["task"]))
        probabilities = [
            _readable_class_row(json_image_output(value), label_catalog)
            for value in normalized["probabilities"]
        ]
        probabilities.sort(
            key=lambda value: float(value.get("probability", value.get("score", 0.0)))
            if isinstance(value, dict) else 0.0,
            reverse=True,
        )
        decision = json_image_output(normalized["decision"])
        if model["task"] == "classification":
            decision = _readable_class_row(decision, label_catalog)
        duration = row.get("duration_ms", (row.get("execution") or {}).get("duration_ms"))
        duration_ms = float(duration) if isinstance(duration, (int, float)) and math.isfinite(duration) else None
        oracle_result = json_image_output(row if include_raw_output else {
            key: value for key, value in row.items() if key != "output"
        })
        if input_metadata is not None:
            oracle_result["pelagia_classification_input"] = json_image_output(input_metadata)
        diagnostics = dict((batch_parameters or {}).get("batch_diagnostics") or {})
        policy = {key: diagnostics[key] for key in (
            "identity_evidence_algorithm", "identity_evidence_tie_resolution",
            "identity_evidence_support_tie_resolution",
        ) if key in diagnostics}
        if policy:
            # These parameters belong to the response envelope, not each item.
            # Preserve the small scientific policy with the immutable evidence
            # instead of discarding it or duplicating all batch timing data.
            oracle_result["pelagia_batch_evidence_policy"] = json_image_output(policy)
        return {
            "observation_id": observation_id,
            "input_sha256": input_sha256,
            "recipe_product_sha256": descriptor["sha256"],
            "model_task": model["task"],
            "duration_ms": duration_ms,
            "decision": decision,
            "probabilities": probabilities,
            "embedding": _embedding_summary(normalized["embedding"], normalized["embedding_normalized"]),
            "evidence": json_image_output(normalized["evidence"]),
            "clustering_evidence": json_image_output(normalized["clustering_evidence"]),
            "oracle_result": oracle_result,
        }
