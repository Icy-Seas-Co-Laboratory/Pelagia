from __future__ import annotations

import hashlib
import io
import json
import uuid

import httpx
import numpy as np
import pytest
from oracle_data_contracts.inference_v2 import (
    V2InferenceRequest, V2ResponseOptions, encode_v2_inference_request,
)

from Pelagia.config import OracleConfig
from Pelagia.processing.detection_refinement import RoiRefinementInput
from Pelagia.processing.oracle_client import (
    NPZ_MEDIA_TYPE,
    OracleFingerprintMismatchError,
    OracleInferenceError,
    OracleInferenceClient,
    OracleInferenceItem,
    OracleRejectedError,
    OracleRoiRefinementBackend,
    OracleUnavailableError,
    oracle_image_admission_bytes,
)


@pytest.mark.parametrize("shape", [(1, 1), (110, 110), (1024, 1024)])
def test_roi_admission_covers_encoded_request_bytes(shape):
    image = np.random.default_rng(12).integers(0, 256, size=shape, dtype=np.uint8)
    metadata = {"source": "a" * 12000, "recipe_checkpoint_id": str(uuid.uuid4())}
    item = OracleInferenceItem("versioned_refined_roi", str(uuid.uuid4()), {"image": image}, metadata)
    client = OracleInferenceClient(OracleConfig())
    request_id = str(uuid.uuid4())
    encoded = encode_v2_inference_request(V2InferenceRequest(
        request_id, "classification", client.prepare_items([item], request_id=request_id),
        V2ResponseOptions(),
    ))
    assert len(encoded) < oracle_image_admission_bytes(image, metadata)


def test_small_roi_admission_allows_full_1024_item_request():
    image = np.zeros((110, 110), dtype=np.uint8)
    assert 1024 * oracle_image_admission_bytes(image, {}) < 32 * 1024 * 1024


def _array_description(values: np.ndarray, key: str) -> dict[str, object]:
    encoded = io.BytesIO()
    np.save(encoded, values, allow_pickle=False)
    return {"transport_key": key, "asset_id": str(uuid.uuid4()),
            "sha256": hashlib.sha256(encoded.getvalue()).hexdigest(),
            "shape": list(values.shape), "dtype": str(values.dtype),
            "media_type": "application/x-npy"}


def _response_payload(rows: list[dict[str, object]], arrays: dict[str, np.ndarray], parameters=None) -> bytes:
    manifest = {"schema_name": "oracle_builder.inference.v2.result_set", "schema_version": "2.0.0", "results": rows}
    if parameters is not None: manifest["parameters"] = parameters
    buffer = io.BytesIO()
    np.savez_compressed(buffer, manifest=np.frombuffer(json.dumps(manifest).encode(), dtype=np.uint8), **arrays)
    return buffer.getvalue()


def _row(request_id: str, item_id: str, artifact_id: str, fingerprint: str, mask: np.ndarray) -> dict[str, object]:
    return {"request_id": request_id, "item_id": item_id, "status": "ok", "input_sha256": "input-hash",
            "result_id": str(uuid.uuid4()), "result_set_id": str(uuid.uuid4()),
            "model": {"artifact_id": artifact_id, "artifact_fingerprint": fingerprint, "task": "segmentation"},
            "output": {"type": "mask_refinement", "mask": _array_description(mask, f"mask_{item_id}")}}


def _client(handler) -> OracleInferenceClient:
    config = OracleConfig(base_url="http://oracle.test", default_mask_model="artifact-1")
    client = OracleInferenceClient(config)
    client._client = httpx.Client(base_url=config.base_url, transport=httpx.MockTransport(handler))
    return client


def _request_manifest(request: httpx.Request) -> dict[str, object]:
    with np.load(io.BytesIO(request.content), allow_pickle=False) as archive:
        return json.loads(np.asarray(archive["manifest"], dtype=np.uint8).tobytes().decode())


@pytest.mark.parametrize("enabled", [True, False])
def test_classification_negotiates_packed_evidence_and_accepts_legacy_response(enabled):
    fingerprint = "a" * 64
    probabilities = {"classes": [{"class_index": 0, "label_name": "A", "probability": 0.75}]}

    def handler(request: httpx.Request) -> httpx.Response:
        manifest = _request_manifest(request)
        assert (manifest["response_options"].get("evidence_format") == "packed_f32_v1") is enabled
        item = manifest["items"][0]
        row = {
            "status": "ok", "request_id": manifest["request_id"], "item_id": item["item_id"],
            "model": {"artifact_id": "artifact-1", "artifact_fingerprint": fingerprint, "task": "classification"},
            "output": {
                "schema_name": "oracle_builder.inference.v2.image_output", "schema_version": "1.0.0",
                "type": "image_analysis", "model_task": "classification", "class_probabilities": probabilities,
                "primary_decision": {"class_index": 0}, "embedding": None, "embedding_normalized": None,
                "knn": None, "prototype_similarity": None, "secondary_heads": None, "cluster_evidence": None,
                "diagnostics": None,
            },
        }
        return httpx.Response(200, content=_response_payload([row], {}))

    client = _client(handler)
    client.config.packed_classification_responses = enabled
    [reply] = client.predict_batch("artifact-1", [
        OracleInferenceItem("roi", "one", {"image": np.ones((2, 2), dtype=np.uint8)}),
    ], fingerprint=fingerprint)
    assert reply.result["output"]["class_probabilities"] == probabilities


def test_v2_predict_uses_pinned_artifact_and_correlates_out_of_order_rows():
    seen: dict[str, object] = {}
    fingerprint = "a" * 64

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/inference/models/artifact-1":
            return httpx.Response(200, json={"artifact_id": "artifact-1", "fingerprint_sha256": fingerprint})
        seen.update(path=request.url.path, content_type=request.headers["content-type"],
                    fingerprint=request.headers["x-artifact-fingerprint"])
        manifest = _request_manifest(request)
        seen["task"] = manifest["task"]
        items = manifest["items"]
        assert isinstance(items, list)
        mask = np.ones((2, 2), dtype=np.uint8)
        rows = [_row(manifest["request_id"], item["item_id"], "artifact-1", fingerprint, mask) for item in reversed(items)]
        arrays = {row["output"]["mask"]["transport_key"]: mask for row in rows}
        return httpx.Response(200, content=_response_payload(rows, arrays), headers={"Content-Type": NPZ_MEDIA_TYPE})

    results = _client(handler).predict_batch("artifact-1", [
        OracleInferenceItem("roi", "one", {"image": np.ones((2, 2), dtype=np.uint8)}),
        OracleInferenceItem("roi", "two", {"image": np.zeros((2, 2), dtype=np.uint8)}),
    ], task="mask_refinement")

    assert seen == {"path": "/v2/inference/models/artifact-1:predict", "content_type": NPZ_MEDIA_TYPE,
                    "fingerprint": fingerprint, "task": "mask_refinement"}
    assert len(results) == 2
    assert results[0].result["output"]["mask"].shape == (2, 2)


def test_v2_refinement_backend_preserves_provenance():
    fingerprint = "b" * 64

    def handler(request: httpx.Request) -> httpx.Response:
        manifest = _request_manifest(request)
        item = manifest["items"][0]
        mask = np.array([[0, 1], [1, 0]], dtype=np.uint8)
        row = _row(manifest["request_id"], item["item_id"], "artifact-1", fingerprint, mask)
        return httpx.Response(200, content=_response_payload([row], {row["output"]["mask"]["transport_key"]: mask}))

    backend = OracleRoiRefinementBackend(_client(handler), "artifact-1", fingerprint=fingerprint)
    prediction = backend.refine_batch([RoiRefinementInput("detection-1", np.zeros((2, 2), dtype=np.uint8), np.ones((2, 2), dtype=np.uint8))])[0]

    assert prediction.metadata["oracle_model"]["artifact_id"] == "artifact-1"
    assert int(np.count_nonzero(prediction.mask)) == 2


def test_v2_fingerprint_conflict_has_specific_error():
    client = _client(lambda request: httpx.Response(
        409, json={"detail": "Model artifact fingerprint changed"},
    ))
    try:
        client.warm_model("artifact-1", "c" * 64)
    except OracleFingerprintMismatchError:
        pass
    else:
        raise AssertionError("expected fingerprint mismatch")


def test_v2_non_identity_conflict_is_semantic_rejection():
    client = _client(lambda request: httpx.Response(
        409, json={"detail": {"code": "pca_integrity_failure"}},
    ))
    with pytest.raises(OracleRejectedError) as rejected:
        client.warm_model("artifact-1", "c" * 64)
    assert type(rejected.value) is OracleRejectedError


def test_v2_semantic_4xx_is_rejected_not_dependency_unavailable():
    client = _client(lambda request: httpx.Response(401, text="invalid token"))
    with pytest.raises(OracleRejectedError, match="401"):
        client.get_model("artifact-1")


def test_health_requires_oracle_ready_payload_not_only_http_success():
    unavailable = _client(lambda request: httpx.Response(200, json={"status": "starting"}))
    ready = _client(lambda request: httpx.Response(200, json={"status": "ready"}))

    assert unavailable.health()["status"] == "unavailable"
    assert ready.health()["status"] == "ready"


def test_model_asset_transport_errors_remain_typed_dependency_outages():
    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(OracleUnavailableError, match="connection refused"):
        _client(unavailable).get_model_labels("artifact-1", "a" * 64)


def test_model_asset_semantic_404_remains_rejected():
    client = _client(lambda request: httpx.Response(404, json={"detail": "unknown artifact"}))
    with pytest.raises(OracleRejectedError, match="404"):
        client.get_model_labels("artifact-1", "a" * 64)


def test_model_asset_stream_stops_at_bounded_read_limit():
    class OversizedStream(httpx.SyncByteStream):
        chunks_read = 0

        def __iter__(self):
            for _ in range(32):
                self.chunks_read += 1
                yield b"x" * (1024 * 1024)

    stream = OversizedStream()
    client = _client(lambda request: httpx.Response(200, stream=stream))
    with pytest.raises(OracleInferenceError, match="bounded read limit"):
        client.get_model_labels("artifact-1", "a" * 64)
    assert stream.chunks_read == 17


def test_v2_retries_a_temporary_runtime_unavailable_response():
    fingerprint = "d" * 64
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, text="warming")
        manifest = _request_manifest(request)
        item = manifest["items"][0]
        mask = np.ones((1, 1), dtype=np.uint8)
        row = _row(manifest["request_id"], item["item_id"], "artifact-1", fingerprint, mask)
        return httpx.Response(200, content=_response_payload([row], {row["output"]["mask"]["transport_key"]: mask}))

    result = _client(handler).predict_batch(
        "artifact-1", [OracleInferenceItem("roi", "one", {"image": np.ones((1, 1), dtype=np.uint8)})],
        task="mask_refinement", fingerprint=fingerprint,
    )

    assert attempts == 2
    assert result[0].result["status"] == "ok"


def test_v2_predict_splits_frames_before_the_configured_byte_limit():
    fingerprint = "e" * 64
    calls = []
    image = np.random.default_rng(7).integers(0, 256, (128, 128), dtype=np.uint8)
    inputs = [OracleInferenceItem("roi", str(index), {"image": image}) for index in range(2)]

    def handler(request: httpx.Request) -> httpx.Response:
        manifest = _request_manifest(request)
        calls.append(manifest)
        mask = np.ones((1, 1), dtype=np.uint8)
        rows = [_row(manifest["request_id"], item["item_id"], "artifact-1", fingerprint, mask)
                for item in manifest["items"]]
        return httpx.Response(200, content=_response_payload(rows, {
            row["output"]["mask"]["transport_key"]: mask for row in rows
        }))

    client = _client(handler)
    prepared = client.prepare_items(inputs, request_id="size-check")
    single_size = len(encode_v2_inference_request(V2InferenceRequest(
        "size-check", "mask_refinement", prepared[:1], V2ResponseOptions(),
    )))
    client.config.max_payload_bytes = single_size + 1024
    results = client.predict_batch("artifact-1", inputs, fingerprint=fingerprint,
                                   task="mask_refinement")

    assert len(results) == 2
    assert [len(call["items"]) for call in calls] == [1, 1]


def test_reserved_prediction_reuses_prepared_items(monkeypatch):
    from oracle_data_contracts.inference_v2 import decode_v2_inference_request

    fingerprint = "f" * 64
    request_id, item_id = str(uuid.uuid4()), str(uuid.uuid4())
    image = np.arange(16, dtype=np.uint8).reshape(4, 4)
    item = OracleInferenceItem("roi", "one", {"image": image}, item_id=item_id)

    def handler(request: httpx.Request) -> httpx.Response:
        received = decode_v2_inference_request(request.content)
        assert received.request_id == request_id
        assert received.items[0].input_sha256 == prepared[0].input_sha256
        np.testing.assert_array_equal(received.items[0].inputs["image"].values, image)
        mask = np.ones((1, 1), dtype=np.uint8)
        row = _row(request_id, item_id, "artifact-1", fingerprint, mask)
        return httpx.Response(200, content=_response_payload(
            [row], {row["output"]["mask"]["transport_key"]: mask},
        ))

    client = _client(handler)
    prepared = client.prepare_items([item], request_id=request_id)

    def unexpected_rebuild(*_):
        pytest.fail("prediction rebuilt the input that was already attested")

    monkeypatch.setattr(client, "_v2_item", unexpected_rebuild)
    result = client.predict_batch("artifact-1", [item], fingerprint=fingerprint, task="mask_refinement",
                                  request_id=request_id, prepared_items=prepared)
    assert result[0].transport_request_id == request_id
    with pytest.raises(OracleRejectedError, match="do not match"):
        client.predict_batch("artifact-1", [item], fingerprint=fingerprint, task="mask_refinement",
                             request_id=str(uuid.uuid4()), prepared_items=prepared)


def test_warmed_oom_resolved_limit_controls_following_request_frames():
    fingerprint = "f" * 64
    request_sizes = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":warm"):
            return httpx.Response(200, json={
                "effective_max_batch_size": 32,
                "runtime": {"runtime": {"max_batch_size": 32}},
            })
        manifest = _request_manifest(request)
        request_sizes.append(len(manifest["items"]))
        mask = np.ones((1, 1), dtype=np.uint8)
        rows = [
            _row(manifest["request_id"], item["item_id"], "artifact-1", fingerprint, mask)
            for item in manifest["items"]
        ]
        return httpx.Response(200, content=_response_payload(rows, {
            row["output"]["mask"]["transport_key"]: mask for row in rows
        }))

    client = _client(handler)
    client.warm_model("artifact-1", fingerprint)
    results = client.predict_batch(
        "artifact-1",
        [OracleInferenceItem("roi", str(index), {"image": np.ones((1, 1), dtype=np.uint8)})
         for index in range(65)],
        task="mask_refinement", fingerprint=fingerprint,
    )

    assert len(results) == 65
    assert request_sizes == [32, 32, 1]


def test_predict_preserves_batch_diagnostics_without_duplicating_them_into_roi_evidence():
    parameters={"resident_batch_item_count":1,"resident_batch_request_count":1,
        "batch_diagnostics":{"scope":"resident_batch","phase_timings_ms":{"prepare":1.,"model":2.,"evidence":3.}},
        "unrelated":"excluded"}
    def handler(request):
        manifest=_request_manifest(request)
        mask=np.ones((2,2),dtype=np.uint8)
        row=_row(manifest['request_id'],manifest['items'][0]['item_id'],'artifact-1','a'*64,mask)
        return httpx.Response(200,content=_response_payload([row],{row['output']['mask']['transport_key']:mask},parameters))
    client=_client(handler)
    try:
        [response]=client.predict_batch('artifact-1',[OracleInferenceItem('roi','one',{'image':np.ones((2,2),dtype=np.uint8),'candidate_mask':np.ones((2,2),dtype=np.uint8)})],fingerprint='a'*64,task='mask_refinement')
        assert response.batch_parameters['batch_diagnostics']==parameters['batch_diagnostics']
        assert 'unrelated' not in response.batch_parameters
        assert 'batch_diagnostics' not in response.result
    finally:client.close()
