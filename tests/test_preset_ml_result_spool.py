from __future__ import annotations

import json
from copy import deepcopy

import pytest
import zstandard

from Pelagia.storage.preset_ml_result_spool import (
    HISTORICAL_RAW_ARCHIVE_FORMAT,
    PresetMlResultSpool,
    _unpack_rows,
    pack_historical_rows,
    restore_raw_results,
    unpack_historical_rows,
)


def _row(probabilities: tuple[float, float], *, embedding: list[float] | None = None) -> dict:
    classes = [
        {"class_index": 0, "label_id": "copepod", "label_name": "Copepod", "probability": probabilities[0]},
        {"class_index": 1, "label_id": "krill", "label_name": "Krill", "probability": probabilities[1]},
    ]
    return {
        "predicted_class": 0, "prototype_class": 0,
        "probabilities": [
            {**classes[0], "label": "Copepod", "label_source": "oracle_output"},
            {**classes[1], "label": "Krill", "label_source": "oracle_output"},
        ],
        "oracle_result": {"input_sha256": "a" * 64, "output": {
            "class_probabilities": {"classes": deepcopy(classes)},
            "embedding": None if embedding is None else {"dtype": "float32", "values": embedding},
            "diagnostics": {"class_logits": [1.25, -3.5]},
            "prototype_similarity": {"similarities": {"0": 0.125, "1": -0.75}},
        }},
    }


def test_spool_factors_metadata_and_hydrates_float32_vectors():
    rows = [_row((0.9, 0.1), embedding=[0.25, -0.5]), _row((0.7, 0.3), embedding=[0.5, -1.0])]
    expected = deepcopy(rows)
    with PresetMlResultSpool() as spool:
        spool.write(rows)
        _chunk, raw_size, compressed = next(spool.archives())
        packet = zstandard.ZstdDecompressor().decompress(compressed, max_output_size=raw_size)
        assert packet.startswith(b"PELAGIA_ML_ARCHIVE_V3\0")
        restored = _unpack_rows(packet)
        # Values are deliberately float32, hence approximate after round trip.
        restored_classes = restored[0]["oracle_result"]["output"]["class_probabilities"]["classes"]
        expected_classes = expected[0]["oracle_result"]["output"]["class_probabilities"]["classes"]
        assert [{key: value for key, value in row.items() if key != "probability"} for row in restored_classes] == [
            {key: value for key, value in row.items() if key != "probability"} for row in expected_classes]
        assert [row["probability"] for row in restored_classes] == pytest.approx([0.9, 0.1], rel=1e-6)
        assert restored[1]["probabilities"][1]["label"] == "Krill"
        assert restored[0]["oracle_result"]["output"]["embedding"]["values"] == pytest.approx([0.25, -0.5])
        assert restored[0]["oracle_result"]["output"]["diagnostics"]["class_logits"] == pytest.approx([1.25, -3.5])
        assert restored[0]["oracle_result"]["output"]["prototype_similarity"]["similarities"] == pytest.approx({"0": 0.125, "1": -0.75})
        # The persisted projection is intentionally only the Review-facing top-k.
        projected = list(spool.rows())
        assert len(projected[0]["probabilities"]) == 2


def test_spool_hydrates_pre_0083_json_archive():
    legacy = [{"oracle_result": {"output": {"class_probabilities": {"classes": []}}}, "probabilities": []}]
    assert _unpack_rows(json.dumps(legacy).encode()) == legacy


def test_historical_archive_preserves_json_float_values_and_full_evidence_packet():
    rows = [{
        "oracle_result": {"output": {"diagnostics": {"score": 0.10000000000000003}}},
        "probabilities": [{"class_index": 0, "probability": 0.30000000000000004}],
        "evidence_packet": {"evidence": {"prototype": {"similarities": {"0": 0.1}}}},
    }]

    restored = unpack_historical_rows(pack_historical_rows(rows))

    assert restored == rows
    assert json.loads(pack_historical_rows(rows))["format"] == HISTORICAL_RAW_ARCHIVE_FORMAT


def test_restore_historical_archive_hydrates_full_row_without_claim_id():
    source = [{
        "oracle_result": {"output": {"score": 0.10000000000000003}},
        "probabilities": [{"class_index": 0, "probability": 0.30000000000000004}],
        "evidence_packet": {"evidence": {"prototype": {"similarities": {"0": 0.1}}}},
    }]
    packet = pack_historical_rows(source)

    class Cursor:
        def execute(self, *_args):
            return None

        def fetchone(self):
            return {"raw_bytes": len(packet), "payload_zstd": zstandard.ZstdCompressor().compress(packet)}

    row = {
        "oracle_result": {"pelagia_historical_raw_archive": {
            "archive_id": "archive", "index": 0, "format": HISTORICAL_RAW_ARCHIVE_FORMAT,
        }},
        "probabilities": [], "evidence_packet": {},
    }
    restore_raw_results(Cursor(), "pelagia_test", "project", [row])

    assert row == source[0]
