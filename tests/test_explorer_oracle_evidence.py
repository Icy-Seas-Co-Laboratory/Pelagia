"""Focused contract tests for RAM-only Explorer Oracle evidence."""

from __future__ import annotations

import base64
import hashlib
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from Pelagia.config import CoreConfig
from Pelagia.services.context import AppContext
from Pelagia.services.explorer_oracle_evidence import (
    ExplorerOracleEvidenceError,
    ExplorerOracleEvidenceService,
)


FINGERPRINT = "f" * 64


def _png_data_url(image: np.ndarray) -> str:
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return "data:image/png;base64," + base64.b64encode(encoded.tobytes()).decode("ascii")


def _preview() -> tuple[dict, dict]:
    roi = np.arange(30, dtype=np.uint8).reshape(5, 6)
    return ({
        "source": {
            "registered_asset_id": "asset-1", "frame_index": 4,
            "checksum": "sha256:" + "a" * 64,
        },
        "preview": {"refinements": [{
            "refinement_id": "refinement:candidate-1", "candidate_id": "candidate-1",
            "roi_index": 7,
            "bbox": {"x": 11, "y": 21, "w": 3, "h": 2},
            "crop_bbox": {"x": 10, "y": 20, "w": 6, "h": 5},
            "roi_data_url": _png_data_url(roi),
        }]},
    }, {
        "source_array_hash": "b" * 64, "source_revision": {"revision": 3},
        "settings_hash": "c" * 64, "preset_revision_id": "preset-revision-1",
        "draft": False,
    })


class _FakeOracle:
    def __init__(
        self,
        *,
        task: str = "classification",
        emit_label_names: bool = True,
        emit_legacy_class_names: bool = False,
        label_catalog: list[dict] | None = None,
    ) -> None:
        self.task = task
        self.emit_label_names = emit_label_names
        self.emit_legacy_class_names = emit_legacy_class_names
        self.label_catalog = label_catalog
        self.submitted: list = []

    def list_models(self):
        return [
            {"artifact_id": "classifier", "fingerprint_sha256": FINGERPRINT,
             "name": "Plankton classifier", "task": "classification", "status": "complete"},
            {"artifact_id": "refiner", "fingerprint_sha256": FINGERPRINT,
             "name": "Mask refiner", "task": "segmentation", "status": "complete"},
            {"artifact_id": "draft", "fingerprint_sha256": "bad", "task": "embedding"},
        ]

    def get_model(self, model_ref):
        outputs = (
            ["class_probabilities", "primary_decision"]
            if self.task == "classification" else ["embedding", "embedding_normalized"]
        )
        detail = {
            "artifact_id": model_ref, "fingerprint_sha256": FINGERPRINT,
            "name": "Selected model", "task": self.task,
            "capabilities": {
                "model_task": self.task, "request_task": "classification",
                "required_inputs": ["image"], "default_outputs": outputs,
                "output_schema_name": "oracle_builder.inference.v2.image_output",
                "output_schema_version": "1.0.0",
            },
        }
        if self.label_catalog is not None:
            detail["capabilities"]["labels"] = self.label_catalog
        return detail

    def prepare_items(self, items, *, request_id):
        del request_id
        return [SimpleNamespace(
            item_id=item.item_id,
            input_sha256=hashlib.sha256(np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest(),
        ) for item in items]

    def predict_batch(self, model_ref, items, *, fingerprint, task, outputs):
        assert model_ref == "classifier"
        assert fingerprint == FINGERPRINT and task == "classification"
        assert outputs
        self.submitted = items
        prepared = self.prepare_items(items, request_id="ignored")
        rows = []
        for item, attested in zip(items, prepared, strict=True):
            output = {
                "schema_name": "oracle_builder.inference.v2.image_output",
                "schema_version": "1.0.0", "type": "image_analysis",
                "model_task": self.task,
                "class_probabilities": {"classes": [
                    {
                        "class_index": 0, "label_id": "label-copepod",
                        "label_name": "copepod" if self.emit_label_names else None,
                        **({"class_name": "legacy copepod"} if self.emit_legacy_class_names else {}),
                        "probability": 0.9,
                    },
                    {
                        "class_index": 1, "label_id": "label-other",
                        "label_name": "other" if self.emit_label_names else None,
                        **({"class_name": "legacy other"} if self.emit_legacy_class_names else {}),
                        "probability": 0.1,
                    },
                ]} if self.task == "classification" else None,
                "primary_decision": {
                    "class_index": 0, "label_id": "label-copepod",
                    "label_name": "copepod" if self.emit_label_names else None,
                    **({"class_name": "legacy copepod"} if self.emit_legacy_class_names else {}),
                    "abstained": False,
                } if self.task == "classification" else None,
                "embedding": {"values": np.asarray([0.6, 0.8], dtype=np.float32),
                              "dtype": "float32", "dimension": 2, "normalized": True}
                if self.task != "classification" else None,
                "embedding_normalized": True if self.task != "classification" else None,
                "knn": None, "prototype_similarity": None, "secondary_heads": None,
                "cluster_evidence": None,
            }
            rows.append(SimpleNamespace(result={
                "item_id": item.item_id, "input_sha256": attested.input_sha256,
                "status": "ok", "duration_ms": 4.25,
                "model": {"artifact_id": model_ref, "artifact_fingerprint": fingerprint},
                "output": output,
            }))
        return rows


def _context(oracle) -> AppContext:
    return AppContext(config=CoreConfig(), oracle=oracle)


def test_catalog_only_exposes_sealed_supported_image_evidence_models():
    result = ExplorerOracleEvidenceService().list_models(_context(_FakeOracle()))

    assert result["status"] == "ready"
    assert [row["artifact_id"] for row in result["models"]] == ["classifier"]
    assert result["supported_tasks"] == ["classification", "clustering", "embedding"]


@pytest.mark.parametrize("task", ["classification", "embedding"])
def test_evidence_uses_production_bbox_crop_and_returns_pinned_ram_only_provenance(task):
    oracle = _FakeOracle(task=task)
    preview, provenance = _preview()

    result = ExplorerOracleEvidenceService().run(
        _context(oracle), model_ref="classifier", preview=preview,
        preview_provenance=provenance,
    )

    assert result["status"] == "complete"
    assert result["counts"] == {"requested": 1, "succeeded": 1, "failed": 0}
    assert oracle.submitted[0].inputs["image"].shape == (2, 3)
    np.testing.assert_array_equal(
        oracle.submitted[0].inputs["image"], np.arange(30, dtype=np.uint8).reshape(5, 6)[1:3, 1:4],
    )
    item = result["items"][0]
    assert item["refinement_id"] == "refinement:candidate-1"
    assert item["crop"]["policy"] == "refined_detection_bbox_v1"
    if task == "classification":
        assert item["decision"]["label"] == "copepod"
        assert item["decision"]["label_name"] == "copepod"
        assert item["decision"]["label_id"] == "label-copepod"
        assert item["decision"]["class_index"] == 0
        assert item["decision"]["label_source"] == "oracle_output"
        assert item["probabilities"][0]["probability"] == 0.9
        assert item["probabilities"][0]["label"] == "copepod"
        assert item["embedding"] is None
    else:
        assert item["probabilities"] == []
        assert item["embedding"] == {
            "dimension": 2, "dtype": "float32", "normalized": True, "l2_norm": 1.0,
        }
    assert result["provenance"]["registered_asset_id"] == "asset-1"
    assert result["provenance"]["source_array_hash"] == "b" * 64
    assert result["provenance"]["settings_hash"] == "c" * 64
    assert result["provenance"]["model_fingerprint_sha256"] == FINGERPRINT
    assert result["provenance"]["input_crop_policy"] == "refined_detection_bbox_v1"
    assert result["provenance"]["durable_writes"] is False


def test_missing_oracle_label_name_uses_exact_sealed_model_label_mapping():
    oracle = _FakeOracle(
        emit_label_names=False,
        label_catalog=[
            {"class_index": 0, "label_id": "label-copepod", "name": "Calanoid copepod"},
            {"class_index": 1, "label_id": "label-other", "name": "Other"},
        ],
    )
    preview, provenance = _preview()

    result = ExplorerOracleEvidenceService().run(
        _context(oracle), model_ref="classifier", preview=preview,
        preview_provenance=provenance,
    )

    decision = result["items"][0]["decision"]
    assert decision["label"] == "Calanoid copepod"
    assert decision["label_source"] == "sealed_model_metadata"
    assert decision["label_name"] is None
    assert decision["label_id"] == "label-copepod"
    assert decision["class_index"] == 0


def test_missing_oracle_label_name_remains_explicitly_unresolved_without_guessing_taxon():
    oracle = _FakeOracle(emit_label_names=False)
    preview, provenance = _preview()

    result = ExplorerOracleEvidenceService().run(
        _context(oracle), model_ref="classifier", preview=preview,
        preview_provenance=provenance,
    )

    decision = result["items"][0]["decision"]
    assert decision["label"] == "Unresolved class 0"
    assert decision["label_source"] == "unresolved"
    assert decision["label_name"] is None
    assert decision["label_id"] == "label-copepod"
    assert decision["class_index"] == 0


def test_legacy_oracle_class_name_remains_readable_without_replacing_identifiers():
    oracle = _FakeOracle(emit_label_names=False, emit_legacy_class_names=True)
    preview, provenance = _preview()

    result = ExplorerOracleEvidenceService().run(
        _context(oracle), model_ref="classifier", preview=preview,
        preview_provenance=provenance,
    )

    decision = result["items"][0]["decision"]
    assert decision["label"] == "legacy copepod"
    assert decision["label_source"] == "legacy_oracle_output"
    assert decision["class_name"] == "legacy copepod"
    assert decision["label_name"] is None
    assert decision["label_id"] == "label-copepod"
    assert decision["class_index"] == 0


def test_missing_lossless_roi_is_rejected_instead_of_running_partial_evidence():
    preview, provenance = _preview()
    preview["preview"]["refinements"][0]["roi_data_url"] = None

    with pytest.raises(ExplorerOracleEvidenceError, match="no lossless"):
        ExplorerOracleEvidenceService().run(
            _context(_FakeOracle()), model_ref="classifier", preview=preview,
            preview_provenance=provenance,
        )


def test_zero_refinement_population_is_truthful_and_still_pins_the_model():
    preview, provenance = _preview()
    preview["preview"]["refinements"] = []

    result = ExplorerOracleEvidenceService().run(
        _context(_FakeOracle()), model_ref="classifier", preview=preview,
        preview_provenance=provenance,
    )

    assert result["status"] == "completed_zero"
    assert result["items"] == []
    assert result["model"]["fingerprint_sha256"] == FINGERPRINT
    assert result["provenance"]["model_fingerprint_sha256"] == FINGERPRINT
    assert result["provenance"]["durable_writes"] is False


def test_artifact_selected_refined_mask_and_frame_telemetry_reach_classification(monkeypatch):
    from oracle_data_contracts.inference_v2 import V2InferenceRequest, decode_v2_inference_request, encode_v2_inference_request
    from Pelagia.processing.oracle_client import OracleInferenceClient
    from Pelagia.services import oracle_feature_inputs

    class MaskOracle(_FakeOracle):
        def get_model(self, model_ref):
            detail = super().get_model(model_ref)
            detail["capabilities"].update(
                required_inputs=["image", "refined_mask"],
                auxiliary_inputs=[{"name": "depth", "source": "metadata.telemetry.depth", "unit": "m"}],
            )
            return detail

        def prepare_items(self, items, *, request_id):
            return [OracleInferenceClient._v2_item(item, request_id) for item in items]

    preview, provenance = _preview()
    mask = np.zeros((5, 6), dtype=np.uint8)
    mask[1, 2] = 255
    preview["preview"]["refinements"][0]["mask_data_url"] = _png_data_url(mask)
    frame = {"id": "source-frame"}
    oracle = MaskOracle()
    context = _context(oracle)
    context.repository = SimpleNamespace(get_frame_by_asset_index=lambda *_args, **_kwargs: frame)

    def frame_telemetry(_repository, *, project_id, frame, parameters, include_events):
        assert project_id == "survey" and frame["id"] == "source-frame"
        assert parameters == ["depth"] and not include_events
        return {"telemetry": {"depth": {"unit": "m", "value": 31.0, "stream_id": "depth-stream"}}}

    monkeypatch.setattr(oracle_feature_inputs, "frame_context", frame_telemetry)
    ExplorerOracleEvidenceService().run(
        context, model_ref="classifier", preview=preview, preview_provenance=provenance, project_id="survey",
    )
    [wire_item] = oracle.prepare_items(oracle.submitted, request_id="round-trip")
    [decoded] = decode_v2_inference_request(
        encode_v2_inference_request(V2InferenceRequest("round-trip", "classification", [wire_item]))
    ).items
    np.testing.assert_array_equal(decoded.inputs["refined_mask"].values, [[0, 1, 0], [0, 0, 0]])
    assert decoded.metadata["feature_values"] == {"depth": 31.0}
    assert decoded.metadata["feature_provenance"]["depth"]["stream_id"] == "depth-stream"
