from types import SimpleNamespace
from uuid import uuid4
import hashlib
import numpy as np
import pytest

from Pelagia.services.preset_ml_dispatch import PresetMlEvidenceDispatchService
from Pelagia.services.preset_ml_evidence import PreparedPresetMlModel


@pytest.mark.parametrize("per_checkpoint,budget,expected", [
    (2, 1024 * 1024, [4]),
    (600, 32 * 1024 * 1024, [1024, 176]),
])
def test_grouped_dispatch_batches_multiple_checkpoints(monkeypatch, per_checkpoint, budget, expected):
    import Pelagia.services.preset_ml_dispatch as module
    image = np.ones((2, 2), dtype=np.uint8)
    payload = image.tobytes()
    calls, reserved = [], []
    storage_reads = []
    oracle = SimpleNamespace(
        prepare_items=lambda items, **_: [SimpleNamespace(input_sha256=hashlib.sha256(
            np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest()) for item in items],
        predict_batch=lambda _model, items, **_: calls.append(list(items)) or [SimpleNamespace(result={}) for _ in items],
    )
    storage = SimpleNamespace(
        completed_observation_ids=lambda **_: set(),
        reserve_cross_checkpoint_batch=lambda **kwargs: reserved.append(kwargs),
        commit_observation_batch=lambda **_: None,
    )
    from Pelagia.storage.skerrykv import SkerryKVStore
    store = SkerryKVStore("http://skerry.test")

    def get_many(objects, **_):
        requests = list(objects)
        storage_reads.append(len(requests))
        return iter([payload] * len(requests))

    monkeypatch.setattr(store, "get_many", get_many)
    evidence = SimpleNamespace(
        _client=lambda: (oracle, False), storage=storage, _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
            "sha256": hashlib.sha256(payload).hexdigest()}, _validate_array=lambda *_: None,
        _evidence=lambda _row, **kwargs: {"recipe_product_sha256": kwargs["descriptor"]["sha256"]},
    )
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(
        oracle=SimpleNamespace(max_items_per_request=1024, max_payload_bytes=budget)))
    service.evidence = evidence
    monkeypatch.setattr(module, "refined_bbox_classification_crop",
                        lambda *_args: SimpleNamespace(image=image, metadata={}))
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": str(uuid4())} for _ in range(per_checkpoint)]) for _ in range(2)]
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "task": "classification", "default_outputs": []}, {}, None, 1024)
    service._process_grouped_observations(project_id="project", prepared=prepared, entries=entries,
        worker_id="worker", lease_token=str(uuid4()), checkpoint=None)
    assert [len(batch) for batch in calls] == expected
    assert sum(storage_reads) == 2 * per_checkpoint
    assert max(storage_reads) > 1
    assert len(reserved) == len(expected)
    assert {row["checkpoint_id"] for batch in reserved for row in batch["items"]} == {row[0]["checkpoint_id"] for row in entries}
