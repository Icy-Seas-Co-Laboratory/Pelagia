from __future__ import annotations

import inspect
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import quote

import httpx
import numpy as np
from oracle_data_contracts.inference_v2 import (
    ArrayPayload,
    InferenceItem as V2InferenceItem,
    SourceReference,
    V2InferenceRequest,
    V2ResponseOptions,
    decode_v2_inference_result_set,
    encode_v2_inference_request,
)
try:
    from oracle_data_contracts.model_pca import MODEL_PCA_NPZ_MEDIA_TYPE, decode_model_pca_npz
except ImportError:  # Older deployed contract packages support JSON PCA only.
    MODEL_PCA_NPZ_MEDIA_TYPE = None
    decode_model_pca_npz = None

from ..config import OracleConfig
from .detection_refinement import RoiRefinementInput, RoiRefinementPrediction
from .timing import measure_phase, record_phase_duration


NPZ_MEDIA_TYPE = "application/vnd.oracle-builder.inference.v2+npz"
_MAX_RESPONSE_BYTES = 256 * 1024 * 1024
ORACLE_PROTOCOL_MAX_ITEMS = 1024
_REQUEST_SUPPORTS_COMPRESSION_LEVEL = (
    "compresslevel" in inspect.signature(encode_v2_inference_request).parameters
)
_REQUEST_SUPPORTS_PACKED_EVIDENCE = "evidence_format" in inspect.signature(V2ResponseOptions).parameters
_RESULT_SUPPORTS_PACKED_EVIDENCE = "unpack_packed" in inspect.signature(decode_v2_inference_result_set).parameters


def oracle_image_admission_bytes(image: np.ndarray, metadata: dict[str, Any]) -> int:
    """Bound decoded input plus NPZ/manifest overhead before assembling a batch.

    The final encoded request still enforces the exact wire limit. Small ROI
    requests need room for their actual metadata and archive headers, rather
    than the former 64 KiB allowance per image that halved 1024-item batches.
    The extra byte per KiB covers worst-case DEFLATE expansion; 8 KiB covers
    array headers, source references and the surrounding manifest/frame.
    """
    metadata_bytes = len(json.dumps(metadata, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    image_bytes = int(image.nbytes)
    return image_bytes + (image_bytes + 1023) // 1024 + metadata_bytes + 8 * 1024


def oracle_inputs_admission_bytes(inputs: dict[str, np.ndarray], metadata: dict[str, Any]) -> int:
    return oracle_image_admission_bytes(inputs["image"], metadata) + sum(
        oracle_image_admission_bytes(value, {}) for role, value in inputs.items() if role != "image"
    )


class OracleInferenceError(RuntimeError):
    """Base error for Oracle Builder inference."""


class OracleUnavailableError(OracleInferenceError):
    """Oracle Builder could not be reached."""


class OracleRejectedError(OracleInferenceError):
    """Oracle Builder rejected a request or its contract."""


class OracleFingerprintMismatchError(OracleRejectedError):
    """The selected sealed artifact has changed."""


@dataclass(frozen=True, slots=True)
class OracleInferenceItem:
    resource_type: str
    resource_id: str
    inputs: dict[str, np.ndarray]
    metadata: dict[str, Any] = field(default_factory=dict)
    item_id: str | None = None


@dataclass(frozen=True, slots=True)
class OracleInferenceResult:
    transport_request_id: str
    result: dict[str, Any]
    batch_parameters: dict[str, Any] = field(default_factory=dict)
    packed_class_catalog: list[dict[str, Any]] | None = None


def _detail(response: httpx.Response) -> str:
    return response.text.strip()[:1000] or "no detail supplied"


def _is_fingerprint_mismatch(payload: bytes) -> bool:
    """Recognize the Oracle contract's exact pinned-identity conflicts."""
    try:
        decoded = json.loads(payload)
    except (TypeError, ValueError):
        decoded = payload.decode("utf-8", errors="replace")
    detail = decoded.get("detail") if isinstance(decoded, dict) else decoded
    code = detail.get("code") if isinstance(detail, dict) else None
    message = detail.get("message") if isinstance(detail, dict) else detail
    normalized = str(message or "").strip().casefold()
    return code in {"artifact_fingerprint_mismatch", "fingerprint_mismatch"} or (
        "fingerprint changed" in normalized or "fingerprint mismatch" in normalized
    )


@dataclass
class OracleInferenceClient:
    """Dependency-light client for catalog-addressed Oracle Builder V2 inference."""

    config: OracleConfig
    _client: httpx.Client | None = field(default=None, init=False, repr=False)
    _effective_item_limits: dict[tuple[str, str], int] = field(
        default_factory=dict, init=False, repr=False,
    )

    def __post_init__(self) -> None:
        if self.config.max_items_per_request < 1:
            raise ValueError("oracle.max_items_per_request must be at least 1")
        if self.config.max_items_per_request > ORACLE_PROTOCOL_MAX_ITEMS:
            raise ValueError(
                f"oracle.max_items_per_request cannot exceed {ORACLE_PROTOCOL_MAX_ITEMS}"
            )
        if self.config.max_payload_bytes < 1:
            raise ValueError("oracle.max_payload_bytes must be at least 1")

    def _http(self) -> httpx.Client:
        if self._client is None:
            headers = {"Accept": f"application/json, {NPZ_MEDIA_TYPE}"}
            if self.config.api_token:
                headers["Authorization"] = f"Bearer {self.config.api_token}"
            self._client = httpx.Client(
                base_url=self.config.base_url,
                headers=headers,
                timeout=httpx.Timeout(
                    connect=self.config.connect_timeout_seconds,
                    read=self.config.read_timeout_seconds,
                    write=self.config.read_timeout_seconds,
                    pool=self.config.connect_timeout_seconds,
                ),
            )
        return self._client

    def _retry_attempts(self) -> int:
        return max(0, int(getattr(self.config, "retry_attempts", 2)))

    def _max_output_bytes(self) -> int:
        return int(getattr(self.config, "max_output_bytes_per_item", 32 * 1024 * 1024))

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Retries transport timeouts and 503 only; inputs are never replayed on 4xx."""
        attempts = self._retry_attempts() + 1
        failure: Exception | None = None
        for attempt in range(attempts):
            try:
                response = self._http().request(method, url, **kwargs)
            except httpx.TimeoutException as exc:
                failure = exc
            except httpx.HTTPError as exc:
                raise OracleUnavailableError(f"Oracle Builder request failed: {exc}") from exc
            else:
                if response.status_code == 409:
                    if _is_fingerprint_mismatch(response.content):
                        raise OracleFingerprintMismatchError(
                            f"Oracle Builder rejected the pinned artifact fingerprint: {_detail(response)}"
                        )
                    raise OracleRejectedError(
                        f"Oracle Builder rejected request (409): {_detail(response)}"
                    )
                if 400 <= response.status_code < 500:
                    raise OracleRejectedError(
                        f"Oracle Builder rejected request ({response.status_code}): {_detail(response)}"
                    )
                if response.status_code < 500:
                    return response
                if response.status_code != 503:
                    try:
                        response.raise_for_status()
                    except httpx.HTTPError as exc:
                        raise OracleUnavailableError(
                            f"Oracle Builder request failed ({response.status_code}): {_detail(response)}"
                        ) from exc
                    return response
                failure = OracleUnavailableError("Oracle Builder resident runtime is unavailable (503)")
            if attempt + 1 == attempts:
                break
        raise OracleUnavailableError(f"Oracle Builder request failed after {attempts} attempts: {failure}")

    def list_models(self, *, task: str | None = None) -> list[dict[str, Any]]:
        if not self.config.enabled:
            return []
        try:
            response = self._request("GET", "/v2/inference/models")
            models = list(response.json().get("models") or [])
        except OracleUnavailableError as exc:
            raise OracleUnavailableError(f"Oracle Builder model catalog is unavailable: {exc}") from exc
        except ValueError as exc:
            raise OracleInferenceError("Oracle Builder returned an invalid model catalog") from exc
        return models if task is None else [model for model in models if model.get("task") == task]

    def get_model(self, model_ref: str) -> dict[str, Any]:
        """Fetch an artifact's fingerprint and capabilities before queueing work."""
        if not model_ref.strip():
            raise ValueError("An Oracle Builder artifact ID is required")
        response = self._request("GET", f"/v2/inference/models/{quote(model_ref, safe='')}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OracleInferenceError("Oracle Builder returned invalid model metadata") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("fingerprint_sha256"), str):
            raise OracleInferenceError("Oracle Builder model metadata lacks fingerprint_sha256")
        return payload

    model_detail = get_model

    def get_pca(self, model_ref: str, fingerprint: str) -> dict[str, Any] | None:
        """Read a sealed PCA basis without loading a resident inference model."""
        return self._model_asset(model_ref, fingerprint, "pca", "pca_unavailable")

    def get_model_labels(self, model_ref: str, fingerprint: str) -> dict[str, Any] | None:
        """Read the complete sealed label catalog, independently of predictions."""
        result = self._model_asset(model_ref, fingerprint, "labels", "labels_unavailable")
        if result is not None and not isinstance(result.get("labels"), list):
            raise OracleInferenceError("Oracle returned an invalid model label catalog")
        return result

    def _model_asset(self, model_ref: str, fingerprint: str, asset: str, unavailable: str) -> dict[str, Any] | None:
        url = f"/v2/inference/models/{quote(model_ref, safe='')}/{asset}"
        headers = {"X-Artifact-Fingerprint": fingerprint}
        if asset == "pca" and MODEL_PCA_NPZ_MEDIA_TYPE is not None:
            headers["Accept"] = f"{MODEL_PCA_NPZ_MEDIA_TYPE}, application/json"
        attempts = self._retry_attempts() + 1
        failure: Exception | None = None
        status = 0
        body = b""
        media_type = ""
        for attempt in range(attempts):
            try:
                with self._http().stream(
                    "GET", url, headers=headers,
                ) as response:
                    status = response.status_code
                    if status == 503:
                        failure = OracleUnavailableError(
                            "Oracle Builder resident runtime is unavailable (503)"
                        )
                    else:
                        media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                        bounded = bytearray()
                        for chunk in response.iter_bytes():
                            if len(bounded) + len(chunk) > 16 * 1024 * 1024:
                                raise OracleInferenceError(
                                    "Oracle model asset response exceeds the bounded read limit"
                                )
                            bounded.extend(chunk)
                        body = bytes(bounded)
            except httpx.TimeoutException as exc:
                failure = exc
            except httpx.HTTPError as exc:
                raise OracleUnavailableError(f"Oracle Builder request failed: {exc}") from exc
            if status != 503 and failure is None:
                break
            if attempt + 1 == attempts:
                raise OracleUnavailableError(
                    f"Oracle Builder request failed after {attempts} attempts: {failure}"
                )
            failure = None

        if status >= 400:
            detail = body[:4000].decode("utf-8", errors="replace").strip()[:1000] or "no detail supplied"
        if status == 409:
            if _is_fingerprint_mismatch(body):
                raise OracleFingerprintMismatchError(
                    f"Oracle Builder rejected the pinned artifact fingerprint: {detail}"
                )
            raise OracleRejectedError(
                f"Oracle Builder rejected request (409): {detail}"
            )
        if 400 <= status < 500 and status != 404:
            raise OracleRejectedError(
                f"Oracle Builder rejected request ({status}): {detail}"
            )
        if status >= 500:
            raise OracleUnavailableError(
                f"Oracle Builder request failed ({status}): {detail}"
            )
        if status == 200 and asset == "pca" and media_type == MODEL_PCA_NPZ_MEDIA_TYPE and decode_model_pca_npz:
            try:
                metadata, arrays = decode_model_pca_npz(body)
            except ValueError as exc:
                raise OracleInferenceError("Oracle returned an invalid binary PCA basis") from exc
            payload = {
                **metadata, **arrays,
                "explained_variance": arrays["explained_variance"].tolist(),
                "explained_variance_ratio": arrays["explained_variance_ratio"].tolist(),
            }
        else:
            try:
                payload = json.loads(body)
            except ValueError as exc:
                raise OracleInferenceError("Oracle model asset response is not valid JSON") from exc
        if status == 404 and isinstance(payload, dict):
            detail = payload.get("detail", {})
            if isinstance(detail, dict) and detail.get("code") == unavailable:
                return None
            raise OracleRejectedError(
                f"Oracle Builder rejected request (404): {body.decode('utf-8', errors='replace')[:1000]}"
            )
        if not isinstance(payload, dict) or payload.get("artifact_id") != model_ref or payload.get("artifact_fingerprint_sha256") != fingerprint:
            raise OracleInferenceError("Oracle model asset identity does not match the frozen model artifact")
        return payload

    def warm_model(self, model_ref: str, fingerprint: str) -> dict[str, Any]:
        response = self._request(
            "POST", f"/v2/inference/models/{quote(model_ref, safe='')}:warm",
            headers={"X-Artifact-Fingerprint": fingerprint},
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise OracleInferenceError("Oracle Builder returned invalid warm response") from exc
        if not isinstance(payload, dict):
            raise OracleInferenceError("Oracle Builder returned invalid warm response")
        self._effective_item_limits[(model_ref, fingerprint)] = resolved_oracle_max_items(
            payload, configured_limit=self.config.max_items_per_request,
        )
        return payload

    def effective_max_items(self, model_ref: str, fingerprint: str) -> int:
        """Return the warmed per-artifact limit, bounded by client policy."""
        return self._effective_item_limits.get(
            (model_ref, fingerprint),
            min(self.config.max_items_per_request, ORACLE_PROTOCOL_MAX_ITEMS),
        )

    def health(self) -> dict[str, Any]:
        if not self.config.enabled:
            return {"enabled": False, "status": "disabled"}
        try:
            response = self._http().get(
                "/health/ready",
                timeout=min(5.0, max(0.1, self.config.connect_timeout_seconds)),
            )
            if not response.is_success:
                return {"enabled": True, "status": "unavailable"}
            payload = response.json()
            ready = isinstance(payload, dict) and payload.get("status") == "ready"
            return {"enabled": True, "status": "ready" if ready else "unavailable"}
        except (httpx.HTTPError, ValueError) as exc:
            return {"enabled": True, "status": "unavailable", "error": str(exc)}

    @staticmethod
    def _v2_item(item: OracleInferenceItem, request_id: str) -> V2InferenceItem:
        try:
            return V2InferenceItem(
                inputs={key: ArrayPayload(np.asarray(value)) for key, value in item.inputs.items()},
                item_id=item.item_id or str(uuid.uuid4()), request_id=request_id,
                source=SourceReference("pelagia", item.resource_type, item.resource_id),
                metadata=dict(item.metadata),
            )
        except (TypeError, ValueError) as exc:
            raise OracleRejectedError(f"Oracle Builder inference item is invalid: {exc}") from exc

    def prepare_items(
        self, inputs: Iterable[OracleInferenceItem], *, request_id: str,
    ) -> list[V2InferenceItem]:
        """Create stable V2 items so a caller can persist IDs and input hashes.

        Pelagia's durable batch ledger should call this before submission and
        retain each item's ``item_id`` and ``input_sha256``. Reusing the same
        request ID and item IDs makes a retry correlate with the original
        evidence reservation.
        """
        if not request_id.strip():
            raise ValueError("An Oracle Builder request ID is required")
        return [self._v2_item(item, request_id) for item in inputs]

    def predict_batch(
        self,
        model_ref: str,
        inputs: list[OracleInferenceItem],
        *,
        fingerprint: str | None = None,
        task: str = "classification",
        outputs: Iterable[str] | None = None,
        request_id: str | None = None,
        prepared_items: list[V2InferenceItem] | None = None,
        retain_packed: bool = False,
    ) -> list[OracleInferenceResult]:
        """Submit bounded V2 frames and return rows in the original item order.

        ``model_ref`` is the sealed public artifact id.  A caller which did not
        pin it earlier can omit ``fingerprint``; the catalog is then consulted
        once. Per-item failures remain result rows so callers can record their
        stable item IDs rather than losing the entire response.

        A reserved request can reuse the items produced by ``prepare_items``
        so the sent inputs have the same attestation as the ledger.
        """
        if not self.config.enabled:
            raise OracleUnavailableError("Oracle Builder inference is disabled")
        if not model_ref.strip():
            raise ValueError("An Oracle Builder artifact ID is required")
        if not inputs:
            return []
        if prepared_items is not None:
            if not request_id or len(prepared_items) != len(inputs) or any(
                prepared.request_id != request_id or prepared.item_id != original.item_id
                for prepared, original in zip(prepared_items, inputs, strict=True)
            ):
                raise OracleRejectedError("Prepared inference items do not match the reserved request")
        fingerprint = fingerprint or str(self.get_model(model_ref)["fingerprint_sha256"])
        response_settings: dict[str, Any] = {
            "outputs": frozenset(outputs) if outputs is not None else None,
            "max_output_bytes": self._max_output_bytes(),
        }
        packed_requested = (task == "classification" and self.config.packed_classification_responses
                            and _REQUEST_SUPPORTS_PACKED_EVIDENCE and _RESULT_SUPPORTS_PACKED_EVIDENCE)
        if packed_requested:
            response_settings["evidence_format"] = "packed_f32_v1"
        options = V2ResponseOptions(**response_settings)
        decode_options = {"unpack_packed": False} if retain_packed and packed_requested else {}
        pending = list(inputs)
        complete: list[OracleInferenceResult] = []
        while pending:
            frame_request_id = request_id or str(uuid.uuid4())
            limit = self.effective_max_items(model_ref, fingerprint)
            if request_id is not None and len(pending) > limit:
                raise OracleRejectedError(
                    "A caller-supplied request_id must fit in one configured V2 frame"
                )
            candidates = prepared_items if prepared_items is not None else [
                self._v2_item(item, frame_request_id) for item in pending[:limit]
            ]

            def encoded_prefix(count: int) -> bytes:
                with measure_phase("oracle_transport.request_encode"):
                    request = V2InferenceRequest(frame_request_id, task, candidates[:count], options)
                    if request_id is not None and _REQUEST_SUPPORTS_COMPRESSION_LEVEL:
                        return encode_v2_inference_request(request, compresslevel=1)
                    return encode_v2_inference_request(request)

            body = encoded_prefix(len(candidates))
            if len(body) <= self.config.max_payload_bytes:
                selected_count = len(candidates)
            elif request_id is not None:
                raise OracleRejectedError(
                    "A caller-supplied request_id must fit in one configured V2 frame"
                )
            else:
                lower, upper = 0, len(candidates)
                while lower + 1 < upper:
                    middle = (lower + upper) // 2
                    encoded = encoded_prefix(middle)
                    if len(encoded) <= self.config.max_payload_bytes:
                        lower, body = middle, encoded
                    else:
                        upper = middle
                selected_count = lower
                if selected_count == 0:
                    raise OracleRejectedError("One inference item exceeds the configured V2 frame limit")
            selected = candidates[:selected_count]
            pending = pending[selected_count:]
            with measure_phase("oracle_transport.http_round_trip"):
                response = self._request(
                    "POST", f"/v2/inference/models/{quote(model_ref, safe='')}:predict",
                    content=body,
                    headers={"Content-Type": NPZ_MEDIA_TYPE, "X-Artifact-Fingerprint": fingerprint},
                )
            for entry in response.headers.get("Server-Timing", "").split(","):
                metric, delimiter, duration = entry.strip().partition(";dur=")
                if not delimiter or metric not in {"oracle_dispatch", "oracle_worker_round_trip", "oracle_worker"}:
                    continue
                try:
                    elapsed = float(duration)
                except ValueError:
                    continue
                if 0 <= elapsed <= 1_000_000:
                    record_phase_duration(f"oracle_resident.{metric.removeprefix('oracle_')}", elapsed)
            with measure_phase("oracle_transport.response_decode"):
                try:
                    result_set = decode_v2_inference_result_set(
                        response.content, max_payload_bytes=_MAX_RESPONSE_BYTES, **decode_options,
                    )
                except (TypeError, ValueError) as exc:
                    raise OracleInferenceError("Oracle Builder returned an invalid V2 result") from exc
            rows = result_set.get("results")
            if not isinstance(rows, list):
                raise OracleInferenceError("Oracle Builder result is missing result rows")
            expected = {item.item_id for item in selected}
            indexed: dict[str, dict[str, Any]] = {}
            for row in rows:
                if not isinstance(row, dict):
                    raise OracleInferenceError("Oracle Builder result row is invalid")
                item_id = row.get("item_id")
                if row.get("request_id") != frame_request_id or not isinstance(item_id, str) or item_id not in expected:
                    raise OracleInferenceError("Oracle Builder result does not match the submitted request")
                if item_id in indexed:
                    raise OracleInferenceError("Oracle Builder returned duplicate item results")
                model = row.get("model") or {}
                if model.get("artifact_id") != model_ref or model.get("artifact_fingerprint") != fingerprint:
                    raise OracleInferenceError("Oracle Builder result does not match the pinned artifact")
                indexed[item_id] = row
            if set(indexed) != expected:
                raise OracleInferenceError("Oracle Builder returned incomplete item results")
            parameters = result_set.get("parameters") or {}
            # Keep operational batch timing separate from per-ROI scientific
            # evidence. Resident timings can cover multiple merged requests.
            batch_parameters = {key: parameters[key] for key in (
                "resident_batch_item_count", "resident_batch_request_count",
                "resident_scheduling", "batch_diagnostics",
            ) if key in parameters}
            diagnostics = batch_parameters.get("batch_diagnostics")
            phase_times = diagnostics.get("phase_timings_ms") if isinstance(diagnostics, dict) else None
            if isinstance(phase_times, dict):
                for phase in ("prepare", "model", "evidence", "gpu_queue", "postprocess_queue"):
                    elapsed = phase_times.get(phase)
                    if type(elapsed) in {int, float} and 0 <= elapsed <= 1_000_000:
                        record_phase_duration(f"oracle_resident.{phase}", elapsed)
            catalogs = result_set.get("classification_class_catalogs") or {}
            for item in selected:
                row = indexed[item.item_id]
                packed = (row.get("output") or {}).get("packed_classification")
                catalog = None
                if packed is not None:
                    catalog = catalogs.get(packed.get("class_catalog_id")) if isinstance(packed, dict) else None
                    if not isinstance(catalog, list):
                        raise OracleInferenceError("Oracle Builder packed result is missing its class catalog")
                complete.append(OracleInferenceResult(frame_request_id, row, batch_parameters, catalog))
        return complete

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


def resolved_oracle_max_items(
    warm_response: dict[str, Any], *, configured_limit: int,
) -> int:
    """Read the runtime's OOM-resolved lane limit with old-server fallback."""
    candidate = warm_response.get("effective_max_batch_size")
    if candidate is None:
        runtime = warm_response.get("runtime")
        if isinstance(runtime, dict):
            diagnostics = runtime.get("runtime")
            if isinstance(diagnostics, dict):
                candidate = diagnostics.get("max_batch_size")
    if isinstance(candidate, bool) or not isinstance(candidate, int) or candidate < 1:
        candidate = configured_limit
    return min(int(configured_limit), ORACLE_PROTOCOL_MAX_ITEMS, candidate)


@dataclass(slots=True)
class OracleRoiRefinementBackend:
    client: OracleInferenceClient
    model_ref: str
    fingerprint: str | None = None

    @property
    def method_name(self) -> str:
        return f"oracle_builder:{self.model_ref}"

    def refine_batch(self, inputs: list[RoiRefinementInput]) -> list[RoiRefinementPrediction]:
        results = self.client.predict_batch(
            self.model_ref,
            [OracleInferenceItem("candidate_detection", item.detection_id,
                {"image": item.image, "candidate_mask": item.candidate_mask}, dict(item.metadata)) for item in inputs],
            task="mask_refinement", fingerprint=self.fingerprint,
        )
        predictions: list[RoiRefinementPrediction] = []
        for response in results:
            row, output = response.result, response.result.get("output") or {}
            mask = output.get("mask")
            if row.get("status") != "ok" or not isinstance(mask, np.ndarray):
                raise OracleInferenceError(f"Oracle Builder refinement failed: {row.get('error') or 'missing mask'}")
            predictions.append(RoiRefinementPrediction(
                mask=np.asarray(mask), probability_map=output.get("probability_map"), metadata={
                    "oracle_request_id": response.transport_request_id,
                    "oracle_result_id": row.get("result_id"), "oracle_result_set_id": row.get("result_set_id"),
                    "oracle_model": row.get("model"), "oracle_input_sha256": row.get("input_sha256"),
                    "oracle_execution": row.get("execution"), "oracle_threshold": output.get("threshold"),
                    "oracle_transform": output.get("transform"), "oracle_logits_source": output.get("logits_source"),
                },
            ))
        return predictions
