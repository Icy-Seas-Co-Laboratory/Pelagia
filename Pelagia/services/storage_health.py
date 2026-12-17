"""Bounded, allowlisted SkerryKV health data for the Status workbench."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..storage.skerrykv import SkerryKVError, SkerryKVHTTPError, SkerryKVStore
from .context import AppContext


_PROBE_TIMEOUT_SECONDS = 2.0
_HEALTH_STATUS = {"running": "available", "write-faulted": "degraded", "stopping": "degraded"}
_DISK_FIELDS = ("physical_bytes", "index_bytes", "payload_bytes")
_CACHE_FIELDS = (
    "entries", "bytes", "retained_bytes", "payload_budget_bytes", "metadata_bytes",
    "metadata_budget_bytes", "hits", "misses", "evictions",
)


def _counters(raw: Any, fields: tuple[str, ...]) -> dict[str, int | None]:
    raw = raw if isinstance(raw, dict) else {}
    return {
        name: value if type(value := raw.get(name)) is int and value >= 0 else None
        for name in fields
    }


def _probe(stores: list[SkerryKVStore], *, include_metrics: bool) -> dict[str, Any]:
    # Two roles may share a service but use different credentials.
    tried = set()
    denied = False
    for store in stores:
        if store.token in tried:
            continue
        tried.add(store.token)
        try:
            status = store.status(
                deep=False, timeout_seconds=min(store.timeout_seconds, _PROBE_TIMEOUT_SECONDS),
            )
            break
        except SkerryKVHTTPError as exc:
            denied |= exc.status_code in (401, 403)
        except (SkerryKVError, KeyError, OSError, ValueError):
            continue
    else:
        return {"status": "restricted" if denied else "unavailable"}

    lifecycle = status.get("lifecycle")
    if lifecycle == "failed":
        return {"status": "unavailable"}
    if lifecycle == "starting":
        return {"status": "starting"}
    reported_health = status.get("health")
    health = _HEALTH_STATUS.get(reported_health, "unknown") if isinstance(reported_health, str) else "unknown"
    result: dict[str, Any] = {
        "status": health,
        "stats_stale": status.get("stats_stale") is True,
    }
    if not include_metrics:
        return result

    disk = _counters(status.get("storage"), _DISK_FIELDS)
    segment_bytes, index_bytes = disk["physical_bytes"], disk["index_bytes"]
    result["disk"] = {
        "segment_bytes": segment_bytes,
        "index_bytes": index_bytes,
        "live_payload_bytes": disk["payload_bytes"],
        "used_bytes": segment_bytes + index_bytes if segment_bytes is not None and index_bytes is not None else None,
    }
    cache = _counters(status.get("cache"), _CACHE_FIELDS)
    result["cache"] = cache if any(value is not None for value in cache.values()) else None
    return result


def storage_health(context: AppContext, *, include_metrics: bool) -> dict[str, Any]:
    """Probe each distinct configured endpoint, independently of queue health."""
    unsupported = []
    services: dict[str, tuple[list[str], list[SkerryKVStore]]] = {}
    for role, store in (("cold", context.kvstore), ("hot", context.hot_storage)):
        if not isinstance(store, SkerryKVStore):
            unsupported.append({"roles": [role], "status": "not_configured" if store is None else "unsupported"})
            continue
        roles, clients = services.setdefault(store.endpoint, ([], []))
        roles.append(role)
        clients.append(store)

    instances = []
    if services:
        with ThreadPoolExecutor(max_workers=len(services)) as pool:
            probes = [
                (roles, pool.submit(_probe, clients, include_metrics=include_metrics))
                for roles, clients in services.values()
            ]
            instances = [{"roles": roles, **probe.result()} for roles, probe in probes]

    used = [(instance.get("disk") or {}).get("used_bytes") for instance in instances]
    total = sum(used) if used and all(value is not None for value in used) else None
    return {
        "metrics_visible": include_metrics,
        "total_disk_used_bytes": total,
        "instances": instances + unsupported,
    }


def dedicated_storage_usage(store: SkerryKVStore) -> dict[str, Any]:
    """Expose disk accounting for a store proven to belong to one project."""
    probe = _probe([store], include_metrics=True)
    return {
        "used_bytes": (probe.get("disk") or {}).get("used_bytes"),
        "stats_stale": probe.get("stats_stale", False),
    }
