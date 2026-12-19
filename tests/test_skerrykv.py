from __future__ import annotations

import json
import struct
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from Pelagia.storage.skerrykv import SkerryKVBatchError, SkerryKVError, SkerryKVStore


class _Response:
    def __init__(self, body: bytes):
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _BatchResponse:
    status = 200

    def __init__(self, body: bytes):
        self._body = BytesIO(body)

    def read(self, size: int = -1) -> bytes:
        return self._body.read(size)

    def getheader(self, name: str, default=None):
        return "application/vnd.skerry.batch-v1" if name.lower() == "content-type" else default


class _BatchConnection:
    def __init__(self, response: _BatchResponse):
        self.response = response
        self.sent: list[bytes] = []
        self.headers: dict[str, str] = {}

    def putrequest(self, *_args, **_kwargs):
        pass

    def putheader(self, name, value):
        self.headers[name] = value

    def endheaders(self):
        pass

    def send(self, data):
        self.sent.append(data)

    def getresponse(self):
        return self.response

    def close(self):
        pass


def _batch_result(ordinal: int, digest: bytes, status: int = 0) -> bytes:
    return struct.pack("<I4sBBHQ32sQ", 56, b"SKB1", 129, status, 0, ordinal, digest, 0)


def _get_result(ordinal: int, key: str, payload: bytes = b"", *, status: int = 0) -> bytes:
    return struct.pack(
        "<I4sBBHQ32sQ", 56 + len(payload), b"SKB1", 130, status, 0,
        ordinal, bytes.fromhex(key), len(payload),
    ) + payload


def _get_response(body: bytes) -> BytesIO:
    response = BytesIO(body)
    response.headers = Message()
    response.headers["Content-Type"] = "application/vnd.skerry.batch-v1"
    return response


def test_verify_objects_batches_by_count_and_size_and_accepts_unordered_results(monkeypatch):
    requests = []
    keys = [char * 64 for char in "abcde"]
    payloads = dict(zip(keys, (b"a", b"bb", b"ccc", b"dddd", b"e"), strict=True))

    def fake_urlopen(request, timeout):
        assert request.full_url.endswith("/v1/objects/batch-get?ordered=false")
        assert request.get_method() == "POST"
        frames = list(struct.iter_unpack("<I4sBBHQ32sQ", request.data))
        addressed = []
        for index, (length, magic, kind, status, flags, ordinal, digest, size) in enumerate(frames):
            assert (length, magic, kind, status, flags, ordinal, size) == (56, b"SKB1", 2, 0, 0, index, 0)
            addressed.append(digest.hex())
        requests.append(addressed)
        return _get_response(b"".join(
            _get_result(index, key, payloads[key]) for index, key in reversed(list(enumerate(addressed)))
        ))

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test", batch_max_items=2, batch_max_bytes=5)
    assert list(store.verify_objects((key, len(payloads[key])) for key in keys)) == [2, 1, 3, 1, 4]
    assert requests == [keys[:2], keys[2:3], keys[3:]]


@pytest.mark.parametrize(("response", "message"), [
    (_get_result(0, "b" * 64, b"x"), "unexpected batch GET result"),
    (_get_result(0, "a" * 64, b"xx"), "unexpected payload size"),
    (_get_result(0, "a" * 64, status=1), "batch status 1"),
    (_get_result(0, "a" * 64, b"x")[:-1], "incomplete payload"),
    (b"", "before all objects were returned"),
])
def test_verify_objects_rejects_unverified_results(monkeypatch, response, message):
    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", lambda *_args, **_kwargs: _get_response(response))
    with pytest.raises(SkerryKVError, match=message):
        list(SkerryKVStore("http://skerry.test").verify_objects([("a" * 64, 1)]))


def test_verify_objects_falls_back_on_server_without_batch_get(monkeypatch):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request.get_method())
        if request.get_method() == "POST":
            raise HTTPError(request.full_url, 404, "not found", None, None)
        return _Response(b"x")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test", batch_max_items=1)
    assert list(store.verify_objects([("a" * 64, 1), ("b" * 64, 1)])) == [1, 1]
    assert requests == ["POST", "GET", "GET"]


def test_get_many_preserves_order_and_reports_missing_payloads(monkeypatch):
    first, second, third = (char * 64 for char in "abc")
    response = (
        _get_result(2, third, b"cc") + _get_result(1, second, status=1) + _get_result(0, first, b"a")
    )
    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", lambda *_args, **_kwargs: _get_response(response))
    store = SkerryKVStore("http://skerry.test")
    assert list(store.get_many([(first, 1), (second, 1), (third, 2)])) == [b"a", None, b"cc"]


def test_get_many_can_report_actual_size_after_a_batch_conflict(monkeypatch):
    key = "a" * 64
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request.get_method())
        if request.get_method() == "POST":
            return _get_response(_get_result(0, key, b"actual"))
        return _Response(b"actual")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test")
    assert list(store.get_many([(key, 1)], allow_size_mismatch=True)) == [b"actual"]
    assert requests == ["POST", "GET"]


def test_get_many_prefetched_bounds_requests_and_reports_input_indexes(monkeypatch):
    keys = [character * 64 for character in "abcdef"]
    calls = []
    store = SkerryKVStore("http://skerry.test")

    def batch_get(objects, **_):
        batch = list(objects)
        calls.append(batch)
        yield from enumerate(key[:1].encode() for key, _ in batch)

    monkeypatch.setattr(store, "_batch_get", batch_get)
    results = list(store.get_many_prefetched(
        ((key, 3) for key in keys), request_max_items=2,
        request_max_bytes=5, max_concurrent_requests=2,
    ))

    assert sorted(results) == list(enumerate([key[:1].encode() for key in keys]))
    assert [len(batch) for batch in calls] == [1, 1, 1, 1, 1, 1]


def test_get_many_prefetched_preserves_requested_batch_limit(monkeypatch):
    """The inner reader must not silently fall back to the store's 250 cap."""
    keys = [f"{index:064x}" for index in range(251)]
    calls = []
    store = SkerryKVStore("http://skerry.test")

    def batch_get(objects, **_):
        batch = list(objects)
        calls.append(batch)
        yield from enumerate(b"x" for _ in batch)

    monkeypatch.setattr(store, "_batch_get", batch_get)
    results = list(store.get_many_prefetched(
        ((key, 1) for key in keys), request_max_items=251,
        request_max_bytes=1024, max_concurrent_requests=1,
    ))

    assert len(results) == 251
    assert [len(batch) for batch in calls] == [251]


def test_get_many_prefetched_yields_before_the_batch_finishes(monkeypatch):
    from contextlib import closing
    from threading import Event

    store = SkerryKVStore("http://skerry.test")
    finish = Event()

    def batch_get(objects, **_):
        yield 1, b"b"
        assert finish.wait(timeout=2), "prefetch buffered the entire response"
        yield 0, b"a"

    monkeypatch.setattr(store, "_batch_get", batch_get)
    with closing(store.get_many_prefetched([("a" * 64, 1), ("b" * 64, 1)])) as payloads:
        assert next(payloads) == (1, b"b")
        finish.set()
        assert list(payloads) == [(0, b"a")]


def test_get_many_prefetched_rejects_unbounded_request_concurrency():
    store = SkerryKVStore("http://skerry.test")
    with pytest.raises(ValueError, match="between 1 and 4"):
        list(store.get_many_prefetched([], max_concurrent_requests=5))


def test_put_and_get_use_skerry_object_protocol(monkeypatch):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, request.get_method(), request.data, request.headers, timeout))
        if request.get_method() == "PUT":
            return _Response(json.dumps({"hash": "a" * 64, "duplicate": False}).encode())
        return _Response(b"payload")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test/", token="secret", timeout_seconds=12)

    key = store.put_store(b"payload")
    assert key == "a" * 64
    assert store.get_store(key) == b"payload"
    assert requests[0][0] == "http://skerry.test/v1/objects"
    assert requests[0][1:3] == ("PUT", b"payload")
    assert requests[0][3]["Authorization"] == "Bearer secret"


@pytest.mark.parametrize("key", ["../x", "A" * 64, "a" * 63])
def test_rejects_non_skerry_hashes(key):
    store = SkerryKVStore("http://skerry.test")
    with pytest.raises(ValueError, match="64 lowercase"):
        store.get_store(key)


def test_missing_object_is_key_error(monkeypatch):
    def fake_urlopen(request, timeout):
        raise HTTPError(request.full_url, 404, "not found", None, None)

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    with pytest.raises(KeyError):
        SkerryKVStore("http://skerry.test").get_store("a" * 64)


def test_immutable_read_retries_transport_timeouts(monkeypatch):
    outcomes = iter((URLError(TimeoutError("connect")), TimeoutError("read"), _Response(b"payload")))
    delays = []

    def fake_urlopen(request, timeout):
        assert request.get_method() == "GET"
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    monkeypatch.setattr("Pelagia.storage.skerrykv.time.sleep", delays.append)
    assert SkerryKVStore("http://skerry.test").get_store("a" * 64) == b"payload"
    assert delays == [0.25, 0.5]


def test_health_reports_status_and_connection_failures(monkeypatch):
    store = SkerryKVStore("http://skerry.test")

    def healthy_urlopen(request, timeout):
        assert request.full_url == "http://skerry.test/v1/status"
        return _Response(b'{"objects": 3}')

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", healthy_urlopen)
    assert store.check_health() == {
        "healthy": True,
        "errors": [],
        "warnings": [],
        "endpoint": "http://skerry.test",
        "status": {"initialized": True, "root_path": "http://skerry.test", "objects": 3},
    }

    def unavailable_urlopen(request, timeout):
        raise HTTPError(request.full_url, 503, "unavailable", None, BytesIO(b"offline"))

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", unavailable_urlopen)
    health = store.check_health()
    assert health["healthy"] is False
    assert "503" in health["errors"][0]



def test_delete_and_gc_use_admin_protocol(monkeypatch):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, request.get_method(), request.headers))
        return _Response(b'{"state":"complete"}' if request.get_method() == "POST" else b"")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test", token="secret")
    store.delete_object("a" * 64)
    assert store.collect_garbage(force=True) == {"state": "complete"}
    assert requests[0] == (f"http://skerry.test/v1/objects/{'a' * 64}", "DELETE", {"Accept": "application/json", "Authorization": "Bearer secret"})
    assert requests[1][0:2] == ("http://skerry.test/v1/admin/gc?force=true", "POST")
    assert requests[1][2]["Authorization"] == "Bearer secret"
    with pytest.raises(ValueError):
        store.delete_object("../bad")


def test_gc_defaults_to_non_forced_and_rejects_invalid_responses(monkeypatch):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, request.get_method(), request.headers))
        return _Response(b"not json")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    store = SkerryKVStore("http://skerry.test", token="secret")

    with pytest.raises(SkerryKVError, match="invalid garbage collection response"):
        store.collect_garbage()
    assert requests == [
        (
            "http://skerry.test/v1/admin/gc?force=false",
            "POST",
            {"Accept": "application/json", "Authorization": "Bearer secret"},
        )
    ]

    def non_object_urlopen(request, timeout):
        return _Response(b"[]")

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", non_object_urlopen)
    with pytest.raises(SkerryKVError, match="non-object garbage collection response"):
        store.collect_garbage()


def test_delete_surfaces_v1_conflict(monkeypatch):
    def fake_urlopen(request, timeout):
        raise HTTPError(request.full_url, 409, "conflict", None, BytesIO(b"upgrade required"))

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", fake_urlopen)
    with pytest.raises(SkerryKVError, match="409.*upgrade required"):
        SkerryKVStore("http://skerry.test", token="secret").delete_object("a" * 64)


def test_put_many_uses_streamed_batch_protocol(monkeypatch):
    connection = _BatchConnection(_BatchResponse(
        _batch_result(0, bytes.fromhex("a" * 64)) + _batch_result(1, bytes.fromhex("b" * 64))
    ))
    store = SkerryKVStore("http://skerry.test", token="secret")
    monkeypatch.setattr(store, "_open_batch_connection", lambda: (connection, "/v1/objects/batch-put"))

    assert store.put_many([b"first", b"second"]) == ["a" * 64, "b" * 64]
    assert connection.headers["Content-Type"] == "application/vnd.skerry.batch-v1"
    assert connection.headers["Transfer-Encoding"] == "chunked"
    assert connection.headers["Authorization"] == "Bearer secret"
    assert b"SKB1" in connection.sent[0]
    assert connection.sent[-1] == b"0\r\n\r\n"


def test_put_many_caps_requests_and_exposes_partial_result_indexes(monkeypatch):
    connections = iter([
        _BatchConnection(_BatchResponse(
            _batch_result(0, bytes.fromhex("a" * 64)) + _batch_result(1, bytes.fromhex("b" * 64))
        )),
        _BatchConnection(_BatchResponse(_batch_result(0, bytes(32), status=6))),
    ])
    store = SkerryKVStore("http://skerry.test", batch_max_items=2)
    monkeypatch.setattr(store, "_open_batch_connection", lambda: (next(connections), "/v1/objects/batch-put"))

    with pytest.raises(SkerryKVBatchError) as raised:
        store.put_many([b"one", b"two", b"three"])

    assert raised.value.completed == {0: "a" * 64, 1: "b" * 64}
    assert raised.value.failed == {2: 6}


def test_put_many_rejects_duplicate_or_payload_bearing_results(monkeypatch):
    duplicate = _BatchConnection(_BatchResponse(
        _batch_result(0, bytes.fromhex("a" * 64)) + _batch_result(0, bytes.fromhex("a" * 64))
    ))
    store = SkerryKVStore("http://skerry.test")
    monkeypatch.setattr(store, "_open_batch_connection", lambda: (duplicate, "/v1/objects/batch-put"))
    with pytest.raises(SkerryKVError, match="duplicate"):
        store.put_many([b"one"])

    payload_bearing = struct.pack("<I4sBBHQ32sQ", 57, b"SKB1", 129, 0, 0, 0, bytes(32), 1) + b"x"
    monkeypatch.setattr(store, "_open_batch_connection", lambda: (_BatchConnection(_BatchResponse(payload_bearing)), "/v1/objects/batch-put"))
    with pytest.raises(SkerryKVError, match="unexpected"):
        store.put_many([b"one"])


def test_batch_defaults_use_250_items_and_64_mib():
    store = SkerryKVStore("http://skerry.test")
    assert store.batch_max_items == 250
    assert store.batch_max_bytes == 64 * 1024 * 1024
    assert [len(batch) for batch in store._put_batches([b"x"] * 501)] == [250, 250, 1]


def test_put_many_matches_out_of_order_responses_by_ordinal(monkeypatch):
    connection = _BatchConnection(_BatchResponse(
        _batch_result(2, bytes.fromhex("c" * 64))
        + _batch_result(0, bytes.fromhex("a" * 64))
        + _batch_result(1, bytes.fromhex("b" * 64))
    ))
    store = SkerryKVStore("http://skerry.test")
    monkeypatch.setattr(store, "_open_batch_connection", lambda: (connection, "/v1/objects/batch-put"))
    assert store.put_many([b"first", b"second", b"third"]) == ["a" * 64, "b" * 64, "c" * 64]


def test_storage_health_keeps_other_endpoint_results_when_a_store_is_unavailable(monkeypatch):
    from Pelagia.config import CoreConfig
    from Pelagia.services.context import AppContext
    from Pelagia.services.storage_health import storage_health

    cold = SkerryKVStore("https://cold.example", timeout_seconds=1.0)
    hot = SkerryKVStore("https://hot.example")
    context = AppContext(config=CoreConfig(), kvstore=cold, hot_storage=hot)

    def status(self, *, deep, timeout_seconds):
        assert not deep
        if self is hot:
            assert timeout_seconds == 2.0
            raise TimeoutError("upstream details")
        assert timeout_seconds == 1.0
        return {
            "health": "write-faulted", "stats_stale": True,
            "storage": {"physical_bytes": 1024, "index_bytes": 512, "payload_bytes": -1},
            "cache": {"hits": 0, "misses": 0, "entries": True},
        }

    monkeypatch.setattr(SkerryKVStore, "status", status)
    snapshot = storage_health(context, include_metrics=True)
    assert snapshot["total_disk_used_bytes"] is None
    cold_health, hot_health = snapshot["instances"]
    assert hot_health == {"roles": ["hot"], "status": "unavailable"}
    assert cold_health["status"] == "degraded"
    assert cold_health["stats_stale"] is True
    assert cold_health["disk"]["used_bytes"] == 1536
    assert cold_health["disk"]["live_payload_bytes"] is None
    assert cold_health["cache"]["hits"] == 0
    assert cold_health["cache"]["entries"] is None


def test_storage_health_distinguishes_denied_status_and_startup(monkeypatch):
    from Pelagia.config import CoreConfig
    from Pelagia.services.context import AppContext
    from Pelagia.services.storage_health import storage_health

    def status(request, timeout):
        if "cold.example" in request.full_url:
            raise HTTPError(request.full_url, 403, "forbidden", {}, BytesIO(b"private"))
        return _Response(b'{"lifecycle":"starting","startup":{"path":"private"}}')

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", status)
    result = storage_health(AppContext(
        config=CoreConfig(),
        kvstore=SkerryKVStore("https://cold.example"),
        hot_storage=SkerryKVStore("https://hot.example"),
    ), include_metrics=True)
    assert result["total_disk_used_bytes"] is None
    assert result["instances"] == [
        {"roles": ["cold"], "status": "restricted"},
        {"roles": ["hot"], "status": "starting"},
    ]
