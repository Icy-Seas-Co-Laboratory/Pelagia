"""Bundled PCA transport never silently refits corrupt or unidentified models."""

import httpx
import pytest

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
