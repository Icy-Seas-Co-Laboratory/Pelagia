from types import SimpleNamespace

import numpy as np
import pytest

from scripts.benchmark_ml_batching import (
    BenchmarkItem, _compare_signatures, _plan, _rpc_plan, _signature,
)
from Pelagia.processing.oracle_client import OracleInferenceItem


def item(job, checkpoint, observation, size=2):
    return BenchmarkItem(job, checkpoint, observation, "pixels", size,
                         OracleInferenceItem("versioned_refined_roi", observation,
                                             {"image": np.zeros((2, 2), dtype=np.uint8)},
                                             item_id=observation))


def test_staging_plans_preserve_population_and_separate_job_windows():
    rows = [item(job, f"{job}-{i}", f"{job}-{i}") for job in ("a", "b") for i in range(3)]
    current = _plan(rows, byte_limit=100, checkpoint_limit=2,
                    reset_at_checkpoint_window=True, reset_at_job_boundary=True)
    assert [len(group) for group in current] == [2, 1, 2, 1]
    assert all(len({row.job_id for row in group}) == 1 for group in current)
    combined = _plan(rows, byte_limit=8, checkpoint_limit=256,
                     reset_at_checkpoint_window=False)
    assert [len(group) for group in combined] == [4, 2]
    assert [row.observation_id for group in combined for row in group] == [row.observation_id for row in rows]
    assert all(sum(row.bytes for row in group) <= 8 for group in combined)


def test_staging_rejects_single_roi_over_budget():
    with pytest.raises(RuntimeError, match="staging work budget"):
        _plan([item("a", "c", "o", size=101)], byte_limit=100,
              checkpoint_limit=64, reset_at_checkpoint_window=True)


@pytest.mark.parametrize("failure", [None, "failed", "wrong_hash"])
def test_rpc_counts_actual_wire_requests_and_rejects_invalid_results(monkeypatch, failure):
    import scripts.benchmark_ml_batching as module
    monkeypatch.setattr(module, "_runtime_rss_mib", lambda: None)
    rows = [item("a", "c", str(i)) for i in range(2)]

    def predict(_model, inputs, **_kwargs):
        return [SimpleNamespace(
            transport_request_id=f"wire-{i}", batch_parameters={},
            result={"item_id": value.item_id, "input_sha256": "wrong" if failure == "wrong_hash" else value.item_id,
                    "status": "failed" if failure == "failed" else "ok", "output": {
                        "primary_decision": {"class_index": 3},
                        "embedding": {"values": np.array([0.1, 0.2], dtype=np.float32)},
                    }},
        ) for i, value in enumerate(inputs)]

    client = SimpleNamespace(
        prepare_items=lambda values, **_: [SimpleNamespace(item_id=value.item_id, input_sha256=value.item_id) for value in values],
        predict_batch=predict,
    )
    args = SimpleNamespace(model_ref="model", fingerprint="a" * 64)
    if failure:
        with pytest.raises(RuntimeError, match="provenance"):
            _rpc_plan(client, args, [rows], ())
    else:
        result, signatures = _rpc_plan(client, args, [rows], ())
        assert result["outer_request_count"] == 1
        assert result["wire_request_count"] == 2
        assert result["items"] == 2
        assert set(signatures) == {"0", "1"}


def test_comparison_includes_primary_class_and_embedding_values():
    original = _signature({"output": {"primary_decision": {"class_index": 2},
                                      "embedding": {"values": np.array([0.1, 0.2])}}})
    changed = _signature({"output": {"primary_decision": {"class_index": 3},
                                     "embedding": {"values": np.array([0.1, 0.8])}}})
    comparison = _compare_signatures({"roi": original}, {"roi": changed})
    assert comparison["categorical_disagreements"] == 1
    assert comparison["max_numeric_delta"] >= 0.6


@pytest.mark.parametrize("value", [float("nan"), np.array([0.1, float("inf")])])
def test_comparison_rejects_nonfinite_outputs(value):
    with pytest.raises(RuntimeError, match="non-finite"):
        _signature({"output": {"embedding": {"values": value}}})
