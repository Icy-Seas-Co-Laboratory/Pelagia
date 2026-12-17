"""Bundled PCA transport never silently refits corrupt or unidentified models."""

import httpx
import numpy as np
import pytest
from oracle_data_contracts.model_pca import MODEL_PCA_NPZ_MEDIA_TYPE, encode_model_pca_npz

from Pelagia.config import OracleConfig
from Pelagia.processing.oracle_client import (
    OracleInferenceClient,
    OracleInferenceError,
    OracleRejectedError,
)


def test_pca_transport_pins_identity_and_only_absence_allows_fallback():
    def handler(request):
        assert request.headers["X-Artifact-Fingerprint"] == "a" * 64
        if request.url.path.endswith("missing/pca"):
            return httpx.Response(404, json={"detail": {"code": "pca_unavailable"}})
        if request.url.path.endswith("corrupt/pca"):
            return httpx.Response(409, json={"detail": {"code": "pca_integrity_failure"}})
        return httpx.Response(200, json={"artifact_id": "model", "artifact_fingerprint_sha256": "a" * 64})

    client = OracleInferenceClient(OracleConfig())
    client._client = httpx.Client(base_url="http://oracle.test", transport=httpx.MockTransport(handler))
    try:
        assert client.get_pca("model", "a" * 64)["artifact_id"] == "model"
        assert client.get_pca("missing", "a" * 64) is None
        with pytest.raises(OracleRejectedError) as rejected:
            client.get_pca("corrupt", "a" * 64)
        assert type(rejected.value) is OracleRejectedError
        with pytest.raises(OracleInferenceError, match="identity"):
            client.get_pca("other", "a" * 64)
    finally:
        client.close()


def test_pca_prefers_bounded_binary_float32_and_checks_pinned_identity():
    fingerprint = "a" * 64
    mean = np.arange(64, dtype=np.float32)
    components = np.eye(32, 64, dtype=np.float32)
    variance = np.ones(32, dtype=np.float32)
    encoded = encode_model_pca_npz(
        {"schema": "oracle_builder_embedding_pca/v1", "artifact_id": "model",
         "artifact_fingerprint_sha256": fingerprint, "input_dimension": 64,
         "component_count": 32, "components_returned": 32},
        mean=mean, components=components, explained_variance=variance,
        explained_variance_ratio=variance,
    )

    def handler(request):
        assert MODEL_PCA_NPZ_MEDIA_TYPE in request.headers["Accept"]
        body = encoded if "broken" not in request.url.path else b"not an NPZ archive"
        return httpx.Response(200, content=body, headers={"Content-Type": MODEL_PCA_NPZ_MEDIA_TYPE})

    client = OracleInferenceClient(OracleConfig())
    client._client = httpx.Client(base_url="http://oracle.test", transport=httpx.MockTransport(handler))
    try:
        result = client.get_pca("model", fingerprint)
        assert result["mean"].dtype == np.float32
        np.testing.assert_array_equal(result["mean"], mean)
        np.testing.assert_array_equal(result["components"], components)
        assert result["explained_variance"] == variance.tolist()
        with pytest.raises(OracleInferenceError, match="identity"):
            client.get_pca("other", fingerprint)
        with pytest.raises(OracleInferenceError, match="invalid binary PCA"):
            client.get_pca("broken", fingerprint)
    finally:
        client.close()
