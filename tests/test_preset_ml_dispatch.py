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
    calls, reserved = [], []
    storage_reads = []
    next_read = Event()
    first_commit = Event()
    first_evidence = Event()
    next_reservation = Event()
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

    def reserve(**kwargs):
        reserved.append(kwargs)
        if check_overlap and len(reserved) == 2:
            next_reservation.set()
            assert first_evidence.wait(5), "previous evidence should be prepared during reservation"
            assert not first_commit.wait(0.3), "reservation and commit must serialize their transactions"

    def commit(**kwargs):
        if check_overlap and kwargs["request_id"] == reserved[0]["request_id"]:
            first_commit.set()

    def build_evidence(_row, **kwargs):
        if check_overlap and not first_evidence.is_set():
            assert next_reservation.wait(5)
            first_evidence.set()
        return {"recipe_product_sha256": kwargs["descriptor"]["sha256"]}

    def checkpoint():
        assert get_ident() == worker_thread

    oracle = SimpleNamespace(
        prepare_items=lambda items, **_: [SimpleNamespace(input_sha256=hashlib.sha256(
            np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest()) for item in items],
        predict_batch=predict,
    )
    storage = SimpleNamespace(
        completed_observations_by_checkpoint=lambda observation_ids_by_checkpoint, **_: {
            checkpoint_id: set() for checkpoint_id in observation_ids_by_checkpoint
        },
        reserve_cross_checkpoint_batch=reserve,
        commit_observation_batch=commit,
    )
    store = SkerryKVStore("http://skerry.test")

    def get_many(objects, **_):
        requests = list(objects)
        storage_reads.append(len(requests))
        if len(storage_reads) > 1:
            next_read.set()
        return iter([payload] * len(requests))

    monkeypatch.setattr(store, "get_many", get_many)
    read_arrays = preset_ml_dispatch.read_arrays_prefetched

    def reverse_arrivals(*args, **kwargs):
        yield from reversed(list(read_arrays(*args, **kwargs)))

    monkeypatch.setattr(preset_ml_dispatch, "read_arrays_prefetched", reverse_arrivals)
    evidence = SimpleNamespace(
        _client=lambda: (oracle, False), storage=storage, _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
            "sha256": hashlib.sha256(payload).hexdigest()}, _validate_array=lambda *_: None,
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
        worker_id="worker", lease_token=str(uuid4()), checkpoint=checkpoint)
    assert [len(batch) for batch in calls] == expected
    assert [item.resource_id for batch in calls for item in batch] == [
        observation["id"] for _, observations in entries for observation in observations
    ]
    assert sum(storage_reads) == 2 * per_checkpoint
    assert max(storage_reads) > 1
    assert len(reserved) == len(expected)
    assert {row["checkpoint_id"] for batch in reserved for row in batch["items"]} == {row[0]["checkpoint_id"] for row in entries}


def test_grouped_dispatch_refills_oracle_capacity_after_any_response(monkeypatch):
    started = Queue()
    expected = [str(uuid4()) for _ in range(10)]
    finish = {roi_id: Event() for roi_id in expected}
    committed = []
    payload = b"\x01\x01\x01\x01"
    store = SkerryKVStore("http://skerry.test")
    monkeypatch.setattr(store, "get_many", lambda objects, **_: iter([payload] * len(list(objects))))

    def predict(_model, items, **_):
        (item,) = items
        started.put(item.resource_id)
        assert finish[item.resource_id].wait(5)
        return [SimpleNamespace(result={"source": item.resource_id})]

    def commit(*, results, **_):
        for result in results:
            assert result["observation_id"] == result["evidence"]["source"]
            committed.append(result["observation_id"])

    digest = hashlib.sha256(payload).hexdigest()
    oracle = SimpleNamespace(
        prepare_items=lambda items, **_: [SimpleNamespace(input_sha256=digest) for _ in items],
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
        _validate_array=lambda *_: None,
        _classification_inputs=lambda _m, _p, _o, pixels: ({"image": pixels}, {}),
        _evidence=lambda row, **_: row,
        storage=SimpleNamespace(
            completed_observations_by_checkpoint=lambda observation_ids_by_checkpoint, **_: {
                key: set() for key in observation_ids_by_checkpoint
            },
            reserve_cross_checkpoint_batch=lambda **_: None,
            commit_observation_batch=commit,
        ),
    )
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "default_outputs": [],
    }, {}, None, effective_max_items=1, max_concurrent_batches=8)
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": roi_id} for roi_id in expected])]
    with ThreadPoolExecutor(max_workers=1) as claim:
        work = claim.submit(service._process_grouped_observations,
                            project_id="project", prepared=prepared, entries=entries,
                            worker_id="worker", lease_token=str(uuid4()), checkpoint=None)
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

    monkeypatch.setattr(store, "get_many", read)
    oracle = SimpleNamespace(
        prepare_items=lambda items, **_: [SimpleNamespace(input_sha256=hashlib.sha256(
            np.ascontiguousarray(item.inputs["image"]).tobytes()).hexdigest()) for item in items],
        predict_batch=fail_prediction,
    )
    evidence = SimpleNamespace(
        _client=lambda: (oracle, False), _store=lambda: store,
        _descriptor=lambda _: {"payload_ref": "b" * 64, "encoding": "raw", "format": "raw_ndarray_c_order",
            "dtype": "|u1", "shape": [2, 2], "byte_count": 4, "payload_byte_count": 4,
            "sha256": hashlib.sha256(payload).hexdigest()},
        _validate_array=lambda *_: None,
        _classification_inputs=lambda _model, _project, _observation, pixels: ({"image": pixels}, {}),
        storage=SimpleNamespace(
            completed_observations_by_checkpoint=lambda observation_ids_by_checkpoint, **_: {
                checkpoint_id: set() for checkpoint_id in observation_ids_by_checkpoint
            },
            reserve_cross_checkpoint_batch=lambda **_: None,
        ),
    )
    service = object.__new__(PresetMlEvidenceDispatchService)
    service.context = SimpleNamespace(config=SimpleNamespace(
        oracle=SimpleNamespace(max_items_per_request=1, max_payload_bytes=1024 * 1024)))
    service.evidence = evidence
    entries = [({"checkpoint_id": str(uuid4())}, [{"id": str(uuid4())} for _ in range(64)])]
    prepared = PreparedPresetMlModel("project", "consumer", str(uuid4()), {
        "artifact_id": "model", "fingerprint_sha256": "b" * 64, "task": "classification", "default_outputs": []}, {}, None, 1)

    started = monotonic()
    with pytest.raises(RuntimeError, match="inference unavailable"):
        service._process_grouped_observations(
            project_id="project", prepared=prepared, entries=entries,
            worker_id="worker", lease_token=str(uuid4()), checkpoint=None,
        )
    assert monotonic() - started < 1
    assert reads == 4
