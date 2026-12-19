from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from types import SimpleNamespace
from threading import Event, get_ident
from time import monotonic
from uuid import uuid4
import hashlib
import numpy as np
import pytest

from Pelagia.services import preset_ml_dispatch
from Pelagia.services.preset_ml_dispatch import PresetMlEvidenceDispatchService
from Pelagia.services.preset_ml_evidence import PreparedPresetMlModel
from Pelagia.storage.skerrykv import SkerryKVStore


@pytest.mark.parametrize("per_checkpoint,budget,expected", [
    (2, 1024 * 1024, [4]),
    (600, 32 * 1024 * 1024, [1024, 176]),
])
def test_grouped_dispatch_batches_multiple_checkpoints(monkeypatch, per_checkpoint, budget, expected):
    image = np.ones((2, 2), dtype=np.uint8)
    payload = image.tobytes()
    calls, packed = [], []
    storage_reads = []
    next_read = Event()
    first_commit = Event()
    check_overlap = len(expected) > 1
    worker_thread = get_ident()

    def predict(_model, items, **_):
        assert get_ident() != worker_thread
        calls.append(list(items))
        if check_overlap and len(calls) == 1:
            assert next_read.wait(5), "second read should start during first prediction"
        if check_overlap and len(calls) == 2:
            assert first_commit.wait(5), "first write should start during second prediction"
        return [SimpleNamespace(result={}) for _ in items]

    def pack(rows):
        packed.extend(row["observation_id"] for row in rows)
        first_commit.set()

    def build_evidence(_row, **kwargs):
        return {"recipe_product_sha256": kwargs["descriptor"]["sha256"]}

    def checkpoint():
        assert get_ident() == worker_thread

    oracle = SimpleNamespace(predict_batch=predict)
    store = SkerryKVStore("http://skerry.test")

    def get_many(objects, **_):
        requests = list(objects)
        storage_reads.append(len(requests))
        if len(storage_reads) > 1:
            next_read.set()
        return iter([payload] * len(requests))

    monkeypatch.setattr(store, "get_many_prefetched", lambda objects, **kw: enumerate(get_many(objects, **kw)))
    read_arrays = preset_ml_dispatch.read_arrays_prefetched

    def reverse_arrivals(*args, **kwargs):
        yield from reversed(list(read_arrays(*args, **kwargs)))

    monkeypatch.setattr(preset_ml_dispatch, "read_arrays_prefetched", reverse_arrivals)
    evidence = SimpleNamespace(
        _client=lambda: (oracle, False), _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
            "sha256": hashlib.sha256(payload).hexdigest()},
        _evidence=build_evidence,
        _classification_inputs=lambda _model, _project, _observation, pixels: ({"image": pixels}, {}),
    )
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(
        oracle=SimpleNamespace(max_items_per_request=1024, max_payload_bytes=budget)))
    service.evidence = evidence
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": str(uuid4())} for _ in range(per_checkpoint)]) for _ in range(2)]
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "task": "classification", "default_outputs": []}, {}, None, 1024)
    service._process_grouped_observations(project_id="project", prepared=prepared, entries=entries,
        spool=SimpleNamespace(write=pack), checkpoint=checkpoint)
    assert [len(batch) for batch in calls] == expected
    assert [item.resource_id for batch in calls for item in batch] == [
        observation["id"] for _, observations in entries for observation in observations
    ]
    assert sum(storage_reads) == 2 * per_checkpoint
    assert max(storage_reads) > 1
    assert packed == [str(observation["id"]) for _, observations in entries for observation in observations]


def test_grouped_dispatch_reads_a_storage_window_independent_of_wire_batches(monkeypatch):
    """A resident batch of one must not force one-object SkerryKV reads."""
    payload = b"\x01\x01\x01\x01"
    digest = hashlib.sha256(payload).hexdigest()
    read_calls, predictions = [], []

    def read_prefetched(_store, descriptors, **kwargs):
        read_calls.append((len(descriptors), kwargs))
        for index in range(len(descriptors)):
            yield index, np.ones((2, 2), dtype=np.uint8)

    monkeypatch.setattr(preset_ml_dispatch, "read_arrays_prefetched", read_prefetched)
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(oracle=SimpleNamespace(
        max_items_per_request=1, max_payload_bytes=1024 * 1024,
        storage_read_window_items=5, storage_read_request_items=3,
        storage_read_request_bytes=4096, storage_read_concurrency=2,
        max_concurrent_batches=1,
    )))
    service.evidence = SimpleNamespace(
        _client=lambda: (SimpleNamespace(predict_batch=lambda _m, rows, **_: (
            predictions.append(rows) or [SimpleNamespace(result={}) for _ in rows]
        )), False),
        _store=lambda: object(),
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4, "sha256": digest},
        _classification_inputs=lambda *_: ({"image": np.ones((2, 2), dtype=np.uint8)}, {}),
        _evidence=lambda _row, **kwargs: {"recipe_product_sha256": kwargs["descriptor"]["sha256"]},
    )
    rows = [{"id": str(uuid4())} for _ in range(6)]
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "task": "classification", "default_outputs": [],
    }, {}, None, effective_max_items=1, max_concurrent_batches=8)

    service._process_grouped_observations(
        project_id="project", prepared=prepared,
        entries=[({"checkpoint_id": str(uuid4())}, rows)],
        spool=SimpleNamespace(write=lambda _: None), checkpoint=None,
    )

    assert [size for size, _ in read_calls] == [5, 1]
    assert all(call["request_max_items"] == 3 for _, call in read_calls)
    assert all(call["request_max_bytes"] == 4096 for _, call in read_calls)
    assert all(call["max_concurrent_requests"] == 2 for _, call in read_calls)
    assert [len(batch) for batch in predictions] == [1] * 6


def test_grouped_dispatch_refills_oracle_capacity_after_any_response(monkeypatch):
    started = Queue()
    expected = [str(uuid4()) for _ in range(10)]
    finish = {roi_id: Event() for roi_id in expected}
    committed = []
    payload = b"\x01\x01\x01\x01"
    store = SkerryKVStore("http://skerry.test")
    monkeypatch.setattr(store, "get_many_prefetched", lambda objects, **_: enumerate(payload for _ in objects))

    def predict(_model, items, **_):
        (item,) = items
        started.put(item.resource_id)
        assert finish[item.resource_id].wait(5)
        return [SimpleNamespace(result={"source": item.resource_id})]

    def pack(rows):
        for result in rows:
            assert result["observation_id"] == result["evidence_packet"]["decision"]["source"]
            committed.append(result["observation_id"])

    digest = hashlib.sha256(payload).hexdigest()
    oracle = SimpleNamespace(
        predict_batch=predict,
    )
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(
        oracle=SimpleNamespace(max_items_per_request=1, max_payload_bytes=1024 * 1024),
    ))
    service.evidence = SimpleNamespace(
        _client=lambda: (oracle, False), _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4, "sha256": digest},
        _classification_inputs=lambda _m, _p, _o, pixels: ({"image": pixels}, {}),
        _evidence=lambda row, **_: {"decision": row},
    )
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "default_outputs": [],
    }, {}, None, effective_max_items=1, max_concurrent_batches=8)
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": roi_id} for roi_id in expected])]
    with ThreadPoolExecutor(max_workers=1) as claim:
        work = claim.submit(service._process_grouped_observations,
                            project_id="project", prepared=prepared, entries=entries,
                            spool=SimpleNamespace(write=pack), checkpoint=None)
        try:
            assert {started.get(timeout=3) for _ in range(8)} == set(expected[:8])
            assert started.empty()
            finish[expected[7]].set()
            assert started.get(timeout=3) == expected[8]
            assert not finish[expected[0]].is_set()
        finally:
            for event in finish.values():
                event.set()
        work.result(timeout=3)
    assert sorted(committed) == sorted(expected)


def test_grouped_dispatch_stops_bounded_lookahead_after_prediction_failure(monkeypatch):
    image = np.ones((2, 2), dtype=np.uint8)
    payload = image.tobytes()
    store = SkerryKVStore("http://skerry.test")

    producer_waiting = Event()
    reads = 0

    def read(objects, **_):
        nonlocal reads
        reads += 1
        if reads == 4:
            producer_waiting.set()
        return iter([payload] * len(list(objects)))

    def fail_prediction(*_args, **_kwargs):
        assert producer_waiting.wait(2)
        raise RuntimeError("inference unavailable")

    monkeypatch.setattr(store, "get_many_prefetched", lambda objects, **kw: enumerate(read(objects, **kw)))
    oracle = SimpleNamespace(
        predict_batch=fail_prediction,
    )
    evidence = SimpleNamespace(
        _client=lambda: (oracle, False), _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
            "sha256": hashlib.sha256(payload).hexdigest()},
        _classification_inputs=lambda _model, _project, _observation, pixels: ({"image": pixels}, {}),
    )
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(
        oracle=SimpleNamespace(max_items_per_request=1, max_payload_bytes=1024 * 1024, storage_read_window_items=1)))
    service.evidence = evidence
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": str(uuid4())} for _ in range(64)])]
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "task": "classification", "default_outputs": []}, {}, None, 1)

    started = monotonic()
    with pytest.raises(RuntimeError, match="inference unavailable"):
        service._process_grouped_observations(
            project_id="project", prepared=prepared, entries=entries,
            spool=SimpleNamespace(write=lambda _: pytest.fail("failed request yielded output")), checkpoint=None,
        )
    assert monotonic() - started < 1
    assert reads == 4
