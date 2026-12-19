"""End-user dashboard read model built only from durable project records."""

from __future__ import annotations

import base64
import json
import math
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from ..domain import PipelineStage
from ..storage.dashboard import DASHBOARD_SOURCE_METADATA_FIELDS, DashboardRepository
from .queue_status import QueueStatusService, normalize_job
from .asset_media import asset_media_summary
from ..storage.preset_ml_status import PresetMlStatusRepository
from ..storage.refinement_generations import RefinementGenerationRepository


LOGICAL_RECIPE_STAGES = ("preprocessing", "segmentation", "roi_refinement")
_METADATA_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_RESERVED_METADATA_KEYS = frozenset({
    "asset_archive", "checksum", "collections", "filename", "kind",
    "line_scan_geometry", "media_count", "path", "size_bytes",
    "source_foreground_polarity", "source_scan_mode",
})
_ASSET_COLUMNS = (
    {"id": "asset.filename", "field": "filename", "label": "Asset", "type": "text", "editable": False, "sort_key": "name"},
    {"id": "asset.kind", "field": "kind", "label": "Type", "type": "text", "editable": False, "sort_key": None},
    {"id": "asset.frame_count", "field": "registered_frame_count", "label": "Frames", "type": "integer", "editable": False, "sort_key": None},
    {"id": "asset.size_bytes", "field": "size_bytes", "label": "Source size", "type": "bytes", "editable": False, "sort_key": None},
    {"id": "collections", "field": "collections", "label": "Collections", "type": "chips", "editable": True, "sort_key": None},
    {"id": "acquisition.instrument", "field": "instrument", "label": "Instrument", "type": "text", "editable": False, "sort_key": None},
    {"id": "acquisition.scan_mode", "field": "source_scan_mode", "label": "Scan type", "type": "text", "editable": False, "sort_key": None},
    {"id": "acquisition.polarity", "field": "source_foreground_polarity", "label": "Polarity", "type": "text", "editable": False, "sort_key": None},
    {"id": "acquisition.line_scan_axis", "field": "line_scan_axis", "label": "Scan axis", "type": "text", "editable": False, "sort_key": None},
    {"id": "storage.checksum", "field": "checksum", "label": "Checksum", "type": "text", "editable": False, "sort_key": None},
    {"id": "asset.created_at", "field": "created_at", "label": "Registered", "type": "datetime", "editable": False, "sort_key": None},
)
_EVENT_PAYLOAD_FIELDS = frozenset(
    {
        "reason",
        "actor_user_id",
        "actor_username",
        "previous_status",
        "next_status",
        "failure_category",
        "error_message",
        "attempt_count",
        "max_attempts",
        "stage",
        "finalized",
    }
)


def _encode_cursor(kind: str, value: Mapping[str, Any]) -> str:
    payload = json.dumps({"v": 1, "kind": kind, **value}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str | None, kind: str) -> dict[str, Any]:
    if not cursor:
        return {}
    try:
        decoded = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload = json.loads(decoded)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid dashboard cursor.") from exc
    if not isinstance(payload, dict) or payload.get("v") != 1 or payload.get("kind") != kind:
        raise ValueError("Dashboard cursor does not match this result set.")
    return payload


def _iso(value: Any) -> str:
    if not isinstance(value, datetime):
        raise ValueError("Dashboard cursor timestamp is invalid.")
    resolved = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return resolved.astimezone(timezone.utc).isoformat()


def _cursor_json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return _iso(value)
    # PostgreSQL returns the computed progress sort key as Decimal.  Preserve
    # its value exactly through the opaque cursor; PostgreSQL will coerce the
    # string parameter back to numeric for the following keyset comparison.
    return str(value) if isinstance(value, Decimal) else value


def _state(row: Mapping[str, Any]) -> str:
    populated = [
        status
        for status in (
            "queued",
            "leased",
            "working",
            "paused",
            "succeeded",
            "failed",
            "cancelled",
            "dead_lettered",
        )
        if int(row.get(status) or 0) > 0
    ]
    return populated[0] if len(populated) == 1 else "mixed"


def _stage_view(row: Mapping[str, Any]) -> dict[str, Any]:
    unknown_totals = int(row.get("unknown_total_assets") or 0)
    completed = int(row.get("completed_units") or 0)
    total_raw = row.get("total_units")
    total = None if total_raw is None else int(total_raw)
    wrapper_state = _state(row)
    evidence_source = str(row.get("evidence_source"))
    progress_unit = str(row.get("progress_unit") or "unknown")
    unit_count = int(row.get("unit_count") or 0)
    denominator_final = bool(row.get("denominator_final"))
    submission_unit_known = (
        evidence_source != "submission_jobs"
        or (unit_count == 1 and progress_unit != "unknown")
    )
    known = (
        unknown_totals == 0
        and total is not None
        and denominator_final
        and submission_unit_known
    )
    if evidence_source in {"recipe_checkpoint", "submission_jobs"} and wrapper_state == "succeeded":
        state = "succeeded" if known and total is not None and completed >= total else "incomplete"
    elif evidence_source in {"latest_job", "submission_jobs_shared"} and wrapper_state == "succeeded":
        state = "unknown"
    else:
        state = wrapper_state
    if not known:
        if evidence_source == "submission_jobs" and not denominator_final:
            reason = "submission_planning_incomplete"
        elif evidence_source == "submission_jobs" and unit_count > 1:
            reason = "mixed_units"
        elif evidence_source == "submission_jobs" and progress_unit == "unknown":
            reason = "unknown_unit"
        else:
            reason = {
                "recipe_checkpoint": "source_frame_count_unknown",
                "latest_job": "latest_job_not_stage_completeness",
                "submission_jobs_shared": "shared_batch_not_attributable_per_asset",
            }.get(evidence_source, "unknown_total")
    elif total <= 0:
        reason = "zero_total"
    elif state == "incomplete":
        reason = "checkpoint_incomplete"
    else:
        reason = None
    latest_job = dict(row.get("latest_job") or {})
    return {
        "stage": str(row["stage"]),
        "state": state,
        "evidence_source": evidence_source,
        "asset_count": int(row.get("asset_count") or 0),
        "recorded_asset_count": int(row.get("asset_count") or 0),
        "job_count": int(row.get("job_count") or 0),
        "status_counts": {
            status: int(row.get(status) or 0)
            for status in (
                "queued",
                "leased",
                "working",
                "paused",
                "succeeded",
                "failed",
                "cancelled",
                "dead_lettered",
            )
        },
        "progress": {
            "completed_units": completed,
            "total_units": total,
            "total_known": known,
            "unknown_total_assets": unknown_totals,
            "percent": (
                min(100.0, max(0.0, completed / total * 100.0))
                if known and total and total > 0
                else None
            ),
            "unit": (
                "frames"
                if evidence_source == "recipe_checkpoint"
                else progress_unit
                if evidence_source == "submission_jobs"
                else "jobs"
            ),
            "denominator_source": (
                ("decoded_frame_count" if row.get("decoded_totals_known") else "reported_source_frame_count")
                if evidence_source == "recipe_checkpoint"
                else "job_progress_totals"
                if evidence_source == "submission_jobs"
                else "unknown"
            ),
            "reason": reason,
        },
        "latest_job": latest_job,
    }


def _safe_event(row: Mapping[str, Any]) -> dict[str, Any]:
    """Exclude worker identity, lease authority, paths, and recorded payloads."""
    payload = row.get("payload") if isinstance(row.get("payload"), Mapping) else {}
    return {
        key: row.get(key)
        for key in ("id", "event_type", "level", "message", "created_at")
        if row.get(key) is not None
    } | {"payload": {key: payload[key] for key in _EVENT_PAYLOAD_FIELDS if key in payload}}


def _safe_failure(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "worker_id"}


class DashboardService:
    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.dashboard = DashboardRepository(repository)

    def project_totals(self, *, project_id: str) -> dict[str, int]:
        return {
            "source_frame_count": self.dashboard.source_frame_total(project_id=project_id),
            "production_roi_count": RefinementGenerationRepository(self.repository).production_roi_count(
                project_id=project_id,
            ),
        }

    def overview(
        self,
        *,
        project_id: str,
        cold_storage_configured: bool,
        hot_storage_configured: bool,
    ) -> dict[str, Any]:
        queue = QueueStatusService(self.repository).snapshot(
            project_id=project_id, job_limit=1, recent_failure_limit=5
        )
        queue_total = queue.get("total") or {}
        processing_rates = [
            float((group.get("rate") or {}).get("units_per_second"))
            for group in queue.get("work_groups") or []
            if group.get("unit") == "frames"
            and (group.get("rate") or {}).get("available")
            and (group.get("rate") or {}).get("units_per_second") is not None
        ]
        processing_rate = sum(processing_rates) if processing_rates else None
        backlog_source = self.dashboard.overview_backlog(
            project_id=project_id,
            include_processing_throughput=processing_rate is None,
        )
        processing_throughput = {
            "unit": "frames",
            "units_per_second": processing_rate,
            "method": "sum_active_job_rates" if processing_rate is not None else None,
        }
        if processing_rate is None and backlog_source["processing_committed_frames"] is not None:
            processing_throughput = {
                "unit": "frames",
                "units_per_second": (
                    backlog_source["processing_committed_frames"]
                    / backlog_source["ml_window_seconds"]
                ),
                "method": "committed_recipe_checkpoints",
                "window_seconds": backlog_source["ml_window_seconds"],
                "committed_units": backlog_source["processing_committed_frames"],
            }
        ml_committed = backlog_source["ml_committed_rois"]
        ml_throughput = {
            "unit": "rois",
            "units_per_second": None,
            "method": None,
        }
        if ml_committed is not None:
            ml_throughput = {
                "unit": "rois",
                "units_per_second": ml_committed / backlog_source["ml_window_seconds"],
                "method": "committed_handoff_units",
                "window_seconds": backlog_source["ml_window_seconds"],
                "committed_units": ml_committed,
            }
        workers = self.repository.get_status_summary(project_id=project_id).get("workers") or {}
        health = queue.get("health") or {}
        degraded_reasons = []
        if int(health.get("expired_leases") or 0):
            degraded_reasons.append("expired_leases")
        if int(health.get("stale_active_jobs") or 0):
            degraded_reasons.append("stale_active_jobs")
        if int(health.get("retrying_jobs") or 0):
            degraded_reasons.append("retrying_jobs")
        if int(health.get("oracle_dependency_waiting") or 0):
            degraded_reasons.append("oracle_dependency_waiting")
        if int(health.get("terminal_failures") or 0):
            degraded_reasons.append("terminal_failures")
        if int(workers.get("online") or 0) == 0 and int(
            (queue.get("total") or {}).get("active") or 0
        ):
            degraded_reasons.append("no_online_workers")
        return {
            "as_of": queue["as_of"],
            "health": {
                "status": "degraded" if degraded_reasons else "available",
                "scope": "api_database_queue",
                "reasons": degraded_reasons,
                "api": {"status": "available", "checked": True},
                "database": {"status": "available", "checked": True},
                "cold_storage": {
                    "status": "unknown",
                    "checked": False,
                    "configured": cold_storage_configured,
                },
                "hot_storage": {
                    "status": "unknown",
                    "checked": False,
                    "configured": hot_storage_configured,
                },
            },
            "workers": {
                "scope": "server",
                "online": int(workers.get("online") or 0),
                "busy": int(workers.get("busy") or 0),
            },
            "backlog": {
                # Job rows are only the bounded, materialized portion of a
                # versioned population. These fields deliberately retain
                # their units instead of inventing a misleading total.
                "materialized_jobs": {
                    "queued": int(queue_total.get("queued") or 0),
                    "leased": int(queue_total.get("leased") or 0),
                    "working": int(queue_total.get("working") or 0),
                    "paused": int(queue_total.get("paused") or 0),
                    "active": int(queue_total.get("active") or 0),
                },
                "assets_awaiting_planning": backlog_source["assets_awaiting_planning"],
                "planned_assets": backlog_source["planned_assets"],
                "blocked_assets": backlog_source["blocked_assets"],
                "planning_submissions": backlog_source["planning_submissions"],
                "deferred_successor_dispatches": backlog_source["deferred_successor_dispatches"],
                "active_submission_units": backlog_source["active_submission_units"],
            },
            "throughput": {
                "processing": processing_throughput,
                "ml": ml_throughput,
            },
            "queue": {
                "total": queue["total"],
                "by_stage": queue["by_stage"],
                "health": health,
                "retrying_jobs": [_safe_failure(row) for row in queue["retrying_jobs"]],
                "dependency_waiting_jobs": [
                    _safe_failure(row) for row in queue["dependency_waiting_jobs"]
                ],
                "recent_failures": [_safe_failure(row) for row in queue["recent_failures"]],
            },
        }

    def activities(
        self,
        *,
        project_id: str,
        limit: int,
        cursor: str | None,
        sort: str = "updated",
        direction: str = "desc",
        **filters: Any,
    ) -> dict[str, Any]:
        decoded = _decode_cursor(cursor, "activities")
        after_value = None
        after_id = None
        after_sort_is_null = False
        if decoded:
            try:
                if decoded.get("sort") != sort or decoded.get("direction") != direction:
                    raise ValueError("Activity cursor sort does not match this request.")
                after_value = decoded["value"]
                # Progress is allowed to be unknown.  Keep an explicit marker
                # so a cursor after the known rows can page through the final
                # unknown-progress group without treating it as malformed.
                after_sort_is_null = bool(decoded.get("value_is_null", after_value is None))
                if after_sort_is_null != (after_value is None):
                    raise ValueError("Invalid activity cursor.")
                if sort == "updated":
                    after_value = datetime.fromisoformat(str(after_value).replace("Z", "+00:00"))
                elif sort == "progress" and not after_sort_is_null:
                    try:
                        progress_value = Decimal(str(after_value))
                    except (InvalidOperation, ValueError) as exc:
                        raise ValueError("Invalid activity progress cursor.") from exc
                    if not progress_value.is_finite() or not 0 <= progress_value <= 100:
                        raise ValueError("Invalid activity progress cursor.")
                    # Keep a text representation so PostgreSQL receives a
                    # precise numeric parameter, not a binary float.
                    after_value = str(progress_value)
                after_id = decoded["id"]
            except (KeyError, ValueError) as exc:
                raise ValueError("Invalid activity cursor.") from exc
        rows = self.dashboard.list_activities(
            project_id=project_id,
            limit=limit + 1,
            after_sort_value=after_value,
            after_sort_is_null=after_sort_is_null,
            after_id=after_id,
            sort=sort,
            direction=direction,
            **filters,
        )
        more = len(rows) > limit
        items = rows[:limit]
        ml_status = PresetMlStatusRepository(self.repository).jobs(
            project_id=project_id,
            job_ids=[str(row["id"]) for row in items if row.get("requested_ml") == "true"
                or row.get("job_kind") == "preset_ml_evidence" or row.get("ml_handoff_id")],
        )
        normalized = []
        for row in items:
            item = normalize_job(row)
            item["archived"] = row.get("archived_at") is not None
            if str(row["id"]) in ml_status:
                item["ml_stage"] = ml_status[str(row["id"])]
            normalized.append(item)
        next_cursor = None
        if more and items:
            next_cursor = _encode_cursor(
                "activities",
                {
                    "sort": sort,
                    "direction": direction,
                    "value": _cursor_json_value(items[-1]["dashboard_sort_value"]),
                    "value_is_null": items[-1]["dashboard_sort_value"] is None,
                    "id": str(items[-1]["id"]),
                },
            )
        return {"items": normalized, "next_cursor": next_cursor}

    def progress(
        self,
        *,
        project_id: str,
        group_by: str,
        limit: int,
        cursor: str | None,
        search: str | None,
        sort: str = "name",
        direction: str = "asc",
    ) -> dict[str, Any]:
        kind = f"progress:{group_by}"
        decoded = _decode_cursor(cursor, kind)
        if decoded and (decoded.get("sort") != sort or decoded.get("direction") != direction):
            raise ValueError("Progress cursor sort does not match this request.")
        after_value = decoded.get("value")
        if group_by == "asset":
            groups, stages = self.dashboard.asset_progress_page(
                project_id=project_id,
                limit=limit + 1,
                after_value=after_value,
                after_id=decoded.get("id"),
                search=search,
                sort=sort,
                direction=direction,
            )
            identifier = lambda row: str(row["id"])
        elif group_by == "collection":
            groups, stages = self.dashboard.collection_progress_page(
                project_id=project_id,
                limit=limit + 1,
                after_value=after_value,
                after_name=decoded.get("name"),
                search=search,
                sort=sort,
                direction=direction,
            )
            identifier = lambda row: str(row["collection"])
        else:
            raise ValueError("group_by must be asset or collection.")
        more = len(groups) > limit
        groups = groups[:limit]
        allowed = {identifier(row) for row in groups}
        by_group: dict[str, list[dict[str, Any]]] = {key: [] for key in allowed}
        for row in stages:
            key = str(row["group_id"])
            if key in by_group:
                by_group[key].append(_stage_view(row))
        items = []
        for row in groups:
            key = identifier(row)
            item = dict(row)
            if group_by == 'asset':
                # Use recorded source cardinality, not a scan of stored frames.
                item['registered_frame_count'] = asset_media_summary(
                    item.pop('registered_media_metadata', {}) or {},
                    str(item.get('checksum') or ''), str(item.get('kind') or ''),
                )['frame_count']
            raw_source_metadata = item.pop("source_metadata_raw", {})
            item["source_metadata"] = {
                field: raw_source_metadata[field]
                for field in DASHBOARD_SOURCE_METADATA_FIELDS
                if isinstance(raw_source_metadata, Mapping)
                and raw_source_metadata.get(field) is not None
            }
            item["group_id"] = key
            population = int(row.get("asset_count") or 0) if group_by == "collection" else 1
            for stage in by_group[key]:
                recorded = int(stage["recorded_asset_count"])
                stage["coverage"] = {
                    "recorded_assets": recorded,
                    "total_assets": population,
                    "percent": recorded / population * 100.0 if population > 0 else None,
                    "reason": None if recorded == population else "assets_without_recorded_work",
                }
            item["stages"] = by_group[key]
            item["unrecorded_stage_state"] = {"state": "unknown", "reason": "no_recorded_job"}
            items.append(item)
        next_cursor = None
        if more and groups:
            value = (
                {"id": identifier(groups[-1])}
                if group_by == "asset"
                else {"name": identifier(groups[-1])}
            )
            value.update({
                "sort": sort,
                "direction": direction,
                "value": (
                    str(groups[-1]["filename"])
                    if sort == "name" and group_by == "asset"
                    else str(groups[-1]["collection"])
                    if sort == "name"
                    else int(groups[-1].get("asset_count") or 1)
                ),
            })
            next_cursor = _encode_cursor(kind, value)
        comparison_target = None
        if group_by == "asset":
            from .processing_readiness import ProcessingReadinessService
            from .project_preset_targets import ProjectPresetTargetService

            target = ProjectPresetTargetService(self.repository).get(project_id=project_id)
            if target["preset_revision_id"] is not None and items:
                assessment = ProcessingReadinessService(self.repository).assess(
                    project_id=project_id,
                    asset_ids=[str(item["group_id"]) for item in items],
                    preset_revision_id=str(target["preset_revision_id"]),
                )
                by_asset = {str(item["asset_id"]): item for item in assessment["items"]}
                for item in items:
                    item["target_readiness"] = by_asset.get(str(item["group_id"]))
                comparison_target = target
            discovered_metadata_keys = sorted({
                str(key)
                for row in groups
                for key in (
                    row.get("user_metadata", {}).keys()
                    if isinstance(row.get("user_metadata"), Mapping) else ()
                )
            })
            metadata_keys = discovered_metadata_keys[:200]
            metadata_keys_truncated = len(discovered_metadata_keys) > 200
            asset_lifecycle_state = self.dashboard.asset_lifecycle_state(project_id=project_id)
            asset_metadata_editable = asset_lifecycle_state == "open"
        else:
            from .project_preset_targets import ProjectPresetTargetService

            target = ProjectPresetTargetService(self.repository).get(project_id=project_id)
            if target["preset_revision_id"] is not None:
                comparison_target = target
            metadata_keys, metadata_keys_truncated = [], False
            asset_lifecycle_state = None
            asset_metadata_editable = False

        column_catalog = [
            *({**column, "editable": bool(column["editable"] and asset_metadata_editable)}
              for column in _ASSET_COLUMNS),
            *(
                {
                    "id": f"metadata.{key}",
                    "field": f"user_metadata.{key}",
                    "label": key.replace("_", " ").replace("-", " ").title(),
                    "type": "metadata",
                    "editable": asset_metadata_editable,
                    "sort_key": None,
                }
                for key in metadata_keys
            ),
            *(
                {
                    "id": f"source.{key}",
                    "field": f"source_metadata.{key}",
                    "label": key.replace("_", " ").title(),
                    "type": "source_metadata",
                    "editable": False,
                    "sort_key": None,
                }
                for key in DASHBOARD_SOURCE_METADATA_FIELDS
            ),
        ] if group_by == "asset" else []

        return {
            "group_by": group_by,
            "items": items,
            "next_cursor": next_cursor,
            "comparison_target": comparison_target,
            "target_assessment_scope": (
                "loaded_assets" if comparison_target and group_by == "asset"
                else "asset_pages_only" if comparison_target else None
            ),
            "stage_catalog": list(
                dict.fromkeys(
                    [*LOGICAL_RECIPE_STAGES, *(stage.value for stage in PipelineStage)]
                )
            ),
            "column_catalog": column_catalog,
            "column_catalog_truncated": metadata_keys_truncated,
            "asset_metadata_editable": asset_metadata_editable,
            "asset_metadata_blocking_reason": (
                None if asset_metadata_editable or group_by != "asset"
                else "Revert the project to Processing before editing source asset metadata."
            ),
            "asset_lifecycle_state": asset_lifecycle_state,
        }

    def update_asset_metadata(
        self,
        *,
        project_id: str,
        asset_ids: list[str],
        collection_operation: str | None,
        collection_values: list[str],
        metadata_set: dict[str, Any],
        metadata_remove: list[str],
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        if collection_operation is None and not metadata_set and not metadata_remove:
            raise ValueError("At least one metadata or collection change is required.")
        if len(set(asset_ids)) != len(asset_ids):
            raise ValueError("asset_ids must not contain duplicates.")
        normalized_collections: list[str] = []
        for value in collection_values:
            normalized = str(value).strip()
            if not normalized or len(normalized) > 100:
                raise ValueError("Collection names must contain 1 to 100 characters.")
            normalized_collections.append(normalized)
        if len(set(normalized_collections)) != len(normalized_collections):
            raise ValueError("Collection values must not contain duplicates.")
        if collection_operation is not None and not normalized_collections:
            raise ValueError("A collection operation requires at least one collection name.")
        if set(metadata_set).intersection(metadata_remove):
            raise ValueError("A metadata key cannot be set and removed in the same request.")
        for key in [*metadata_set, *metadata_remove]:
            if not _METADATA_KEY.fullmatch(key):
                raise ValueError(
                    "Metadata keys must start with a letter and use at most 64 letters, numbers, dots, hyphens, or underscores."
                )
            if key in _RESERVED_METADATA_KEYS:
                raise ValueError(f"{key} is scientific or system metadata and is read-only here.")
        for key, value in metadata_set.items():
            if isinstance(value, str) and len(value) > 2_000:
                raise ValueError(f"Metadata value for {key} must be at most 2000 characters.")
            if not isinstance(value, (str, int, float, bool)) or value is None:
                raise ValueError(f"Metadata value for {key} must be a string, number, or boolean.")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"Metadata value for {key} must be finite.")
        if len(json.dumps(metadata_set)) > 64_000:
            raise ValueError("Metadata changes must be at most 64 KB.")
        rows = self.dashboard.update_asset_metadata(
            project_id=project_id,
            asset_ids=asset_ids,
            collection_operation=collection_operation,
            collection_values=normalized_collections,
            metadata_set=metadata_set,
            metadata_remove=metadata_remove,
            actor_user_id=actor_user_id,
            actor_username=actor_username,
        )
        return {
            "items": rows,
            "updated_count": sum(1 for row in rows if row.get("changed")),
        }

    def inspect_job(
        self,
        *,
        project_id: str,
        job_id: str,
        event_limit: int,
        event_after_id: int | None,
    ) -> dict[str, Any]:
        job = self.dashboard.get_job(job_id, project_id=project_id)
        if job is None:
            raise KeyError(job_id)
        rows = self.repository.list_job_events(
            project_id=project_id,
            job_id=job_id,
            after_id=event_after_id,
            limit=event_limit + 1,
            ascending=True,
        )
        more = len(rows) > event_limit
        events = rows[:event_limit]
        item = normalize_job(job)
        item["archived"] = job.get("archived_at") is not None
        if job.get("requested_ml") == "true" or job.get("job_kind") == "preset_ml_evidence" or job.get("ml_handoff_id"):
            status = PresetMlStatusRepository(self.repository).jobs(project_id=project_id, job_ids=[job_id])
            if job_id in status:
                item["ml_stage"] = status[job_id]
        return {
            "job": item,
            "events": [_safe_event(row) for row in events],
            "next_event_after_id": events[-1]["id"] if more and events else None,
        }

    def set_archived(self, **kwargs: Any) -> dict[str, Any]:
        row = self.dashboard.set_job_archived(**kwargs)
        item = normalize_job(row)
        item["archived"] = row.get("archived_at") is not None
        return item
