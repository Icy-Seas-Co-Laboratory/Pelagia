"""HTTP acceptance coverage for explicit Explorer Oracle evidence."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np

from test_api_v2 import _authorization
from test_explorer_processing_preview_api import (
    _client,
    _counts,
    _preset,
    _register_image,
    _settings,
)
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL fixture


FINGERPRINT = "e" * 64


class _EvidenceOracle:
    def __init__(self) -> None:
        self.calls = 0

    def list_models(self):
        return [{
            "artifact_id": "explorer-classifier", "fingerprint_sha256": FINGERPRINT,
            "name": "Explorer classifier", "task": "classification", "status": "complete",
        }]

    def get_model(self, model_ref):
        return {
            "artifact_id": model_ref, "fingerprint_sha256": FINGERPRINT,
            "name": "Explorer classifier", "task": "classification",
            "capabilities": {
                "model_task": "classification", "request_task": "classification",
                "required_inputs": ["image"],
                "default_outputs": ["class_probabilities", "primary_decision"],
                "output_schema_name": "oracle_builder.inference.v2.image_output",
                "output_schema_version": "1.0.0",
            },
        }

    def prepare_items(self, items, *, request_id):
        del request_id
        return [SimpleNamespace(
            item_id=item.item_id,
            input_sha256=hashlib.sha256(np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest(),
        ) for item in items]

    def predict_batch(self, model_ref, items, *, fingerprint, task, outputs):
        assert model_ref == "explorer-classifier"
        assert fingerprint == FINGERPRINT and task == "classification"
        assert outputs == ["class_probabilities", "primary_decision"]
        self.calls += 1
        attested = self.prepare_items(items, request_id="ignored")
        return [SimpleNamespace(result={
            "item_id": item.item_id, "input_sha256": prepared.input_sha256,
            "status": "ok", "duration_ms": 2.5,
            "model": {"artifact_id": model_ref, "artifact_fingerprint": fingerprint},
            "output": {
                "schema_name": "oracle_builder.inference.v2.image_output",
                "schema_version": "1.0.0", "type": "image_analysis",
                "model_task": "classification",
                "class_probabilities": {"classes": [{
                    "class_index": 0, "label_id": "target-label",
                    "label_name": "target", "probability": 0.95,
                }]},
                "primary_decision": {
                    "class_index": 0, "label_id": "target-label",
                    "label_name": "target", "abstained": False,
                },
                "embedding": None, "embedding_normalized": None, "knn": None,
                "prototype_similarity": None, "secondary_heads": None,
                "cluster_evidence": None,
            },
        }) for item, prepared in zip(items, attested, strict=True)]


def test_explorer_oracle_routes_are_manual_scoped_and_storage_free(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"explorer-evidence-{uuid4().hex}")
    source = tmp_path / "evidence-source.png"
    image = np.full((24, 32), 220, dtype=np.uint8)
    image[7:17, 10:22] = 20
    assert cv2.imwrite(str(source), image)
    asset_id = _register_image(postgres_repo, project["id"], source)
    preset = _preset(postgres_repo, project["id"], _settings())
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)
    oracle = _EvidenceOracle()
    client.app.state.context.oracle = oracle
    before = _counts(postgres_repo, project["id"])

    catalog = client.get("/v2/explorer/oracle-models", headers=viewer)
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["models"][0]["artifact_id"] == "explorer-classifier"
    # Catalog inspection must not warm or run a model.
    assert oracle.calls == 0

    request_id = str(uuid4())
    evidence = client.post("/v2/explorer/oracle-evidence", headers=viewer, json={
        "registered_asset_id": asset_id,
        "frame_index": 0,
        "preset_revision_id": str(preset["current_revision_id"]),
        "model_ref": "explorer-classifier",
        "evidence_request_id": request_id,
    })

    assert evidence.status_code == 200, evidence.text
    payload = evidence.json()
    assert payload["evidence_request_id"] == request_id
    assert payload["status"] == "complete"
    assert payload["counts"]["requested"] == len(payload["refinements"]) > 0
    assert all(row["decision"]["label"] == "target" for row in payload["items"])
    assert all(row["decision"]["label_name"] == "target" for row in payload["items"])
    assert all(row["decision"]["label_id"] == "target-label" for row in payload["items"])
    assert all(row["decision"]["label_source"] == "oracle_output" for row in payload["items"])
    assert all(row["refinement_id"] for row in payload["items"])
    assert payload["provenance"]["registered_asset_id"] == asset_id
    assert payload["provenance"]["settings_hash"]
    assert payload["provenance"]["source_array_hash"]
    assert payload["provenance"]["model_fingerprint_sha256"] == FINGERPRINT
    assert payload["provenance"]["durable_writes"] is False
    assert oracle.calls == 1
    assert _counts(postgres_repo, project["id"]) == before


def test_explorer_oracle_evidence_rejects_client_selected_processing_target():
    # The evidence endpoint owns the ROI-refinement target so a client cannot
    # label evidence from a different processing stage as refined ROI evidence.
    from Pelagia.api.routes.v2_explorer import ExplorerOracleEvidenceRequest
    from pydantic import ValidationError

    try:
        ExplorerOracleEvidenceRequest.model_validate({
            "registered_asset_id": str(uuid4()), "settings_draft": {},
            "model_ref": "model", "evidence_request_id": str(uuid4()),
            "target_stage": "segmentation",
        })
    except ValidationError as exc:
        assert "always targets" in str(exc)
    else:  # pragma: no cover - contract regression
        raise AssertionError("Client-selected Oracle evidence target was accepted")
