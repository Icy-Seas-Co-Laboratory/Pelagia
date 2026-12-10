"""Describe recorded processing and actionable gaps without scheduling work."""
from __future__ import annotations

import base64
import json
from typing import Any

from ..processing.recipe_fingerprints import stage_operation_keys
from ..storage.processing_readiness import ProcessingReadinessRepository
from ..storage.preset_ml_status import PresetMlStatusRepository
from .preset_recipe_execution import asset_binding
from .processing_populations import ProcessingPopulationService
from .project_preset_targets import ProjectPresetTargetService

STAGES = ("preprocessing", "segmentation", "roi_refinement", "ml_evidence")
LABELS = ("Preprocess", "Segment", "Refine ROIs", "ML evidence")


class ProcessingReadinessService:
    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.storage = ProcessingReadinessRepository(repository)

    def assess(
        self, *, project_id: str, asset_ids: list[str], preset_revision_id: str | None = None,
        summary_only: bool = False,
    ) -> dict[str, Any]:
        assets = self.storage.assets(project_id=project_id, asset_ids=asset_ids)
        if len(assets) != len(set(asset_ids)):
            raise KeyError("An asset is unavailable in this project.")
        comparison = ProjectPresetTargetService(self.repository).comparison(
            project_id=project_id, preset_revision_id=preset_revision_id,
        )
        effective_revision_id = comparison["preset_revision_id"]
        snapshot = (
            ProcessingPopulationService(self.repository)._preset_snapshot(
                project_id, effective_revision_id,
            )
            if effective_revision_id else None
        )
        requests = []
        for asset in assets:
            keys = stage_operation_keys(source_binding=asset_binding(asset), settings=snapshot["settings"],
                storage_policy=snapshot["storage_policy"], pipeline_version=snapshot["pipeline_version"]) if snapshot else None
            requests.append({"asset_id": str(asset["id"]), "preferred_job_id": str(asset["preferred_job_id"]) if asset["preferred_job_id"] else None,
                "preferred_generation_id": str(asset["preferred_generation_id"]) if asset["preferred_generation_id"] else None, "keys": keys})
        cohorts = {str(row["asset_id"]): row for row in self.storage.cohorts(project_id=project_id, requests=requests)}
        active: dict[str, dict[str, Any]] = {}
        if not summary_only:
            active_requests = []
            for row in requests:
                keys = row["keys"] or (cohorts.get(row["asset_id"]) or {}).get("stage_fingerprints")
                active_requests.append({"asset_id": row["asset_id"], "keys": keys if keys and keys.get("roi_refinement") else None})
            active = {str(row["asset_id"]): row for row in self.storage.activity(project_id=project_id, requests=active_requests)}
        histories: dict[str, list[dict[str, Any]]] = {}
        if not summary_only:
            for row in self.storage.generations(project_id=project_id, asset_ids=asset_ids):
                histories.setdefault(str(row["asset_id"]), []).append(row)
        requested_keys = {row["asset_id"]: row["keys"] for row in requests}
        coverage_requests = []
        target_ml = ((snapshot or {}).get("settings") or {}).get("ml_evidence") or {}
        for asset in assets:
            identifier = str(asset["id"])
            cohort = cohorts.get(identifier) or {}
            compatible = bool(cohort.get("generation_completed_at")) and (
                not snapshot or int(cohort.get("match_depth") or 0) >= 3
            )
            coverage_requests.append({
                "asset_id": identifier,
                "generation_id": str(cohort["generation_id"]) if compatible else None,
                "model_ref": target_ml.get("model_ref") if target_ml.get("enabled") else None,
                "fingerprint": target_ml.get("model_fingerprint_sha256") if target_ml.get("enabled") else None,
            })
        ml_coverage = {str(row["asset_id"]): row for row in self.storage.ml_coverage(
            project_id=project_id, requests=coverage_requests,
        )}
        handoffs: dict[str, dict[str, Any]] = {}
        if not summary_only:
            handoff_requests = []
            for asset in assets:
                identifier = str(asset["id"])
                cohort = cohorts.get(identifier) or {}
                recorded = ((cohort.get("recipe") or {}).get("preset") or {})
                model = ((snapshot or recorded).get("settings") or {}).get("ml_evidence") or {}
                if model.get("enabled"):
                    handoff_requests.append({"asset_id": identifier, "job_id": str(cohort["job_id"]) if cohort.get("job_id") else None,
                        "generation_id": str(cohort["generation_id"]) if cohort.get("generation_id") else None,
                        "model_ref": model.get("model_ref"), "fingerprint": model.get("model_fingerprint_sha256")})
            handoffs = PresetMlStatusRepository(self.repository).assets(project_id=project_id, requests=handoff_requests)
        items = []
        for asset in assets:
            identifier = str(asset["id"])
            cohort = cohorts.get(identifier) or {}
            recipe = cohort.get("recipe") or {}
            recorded = recipe.get("preset") or {}
            settings = (snapshot or recorded).get("settings") or {}
            completed = bool(cohort.get("generation_completed_at") and cohort.get("job_status") == "succeeded")
            depth = int(cohort.get("match_depth") or 0) if snapshot else (3 if recipe else 0)
            pending = active.get(identifier)
            target_keys = requested_keys[identifier]
            cohort_keys = target_keys or cohort.get("stage_fingerprints")
            if pending and cohort_keys and cohort_keys.get("roi_refinement") and (pending.get("keys") or {}).get("roi_refinement") != cohort_keys["roi_refinement"]:
                pending = None
            pending_ml_matches = bool(pending) and bool((settings.get("ml_evidence") or {}).get("enabled")) and (
                not cohort_keys
                or (pending.get("keys") or {}).get("ml_evidence")
                == cohort_keys.get("ml_evidence")
            )
            supported = asset["kind"] in {"image", "video", "image_sequence"}
            constraints = (snapshot or {}).get("compatibility") or {}
            metadata = asset.get("metadata") or {}
            compatibility_issues = []
            for field, metadata_key, constraint_key in (
                ("scan_mode", "source_scan_mode", "scan_modes"),
                ("foreground_polarity", "source_foreground_polarity", "foreground_polarities"),
            ):
                allowed = list(constraints.get(constraint_key) or ())
                actual = metadata.get(metadata_key)
                if allowed and actual not in allowed:
                    compatibility_issues.append({
                        "field": field,
                        "actual": actual,
                        "allowed": allowed,
                        "message": f"Asset {field} is incompatible with the target preset revision.",
                    })
            no_valid_frames = (cohort.get("result") or {}).get("completion") == "completed_with_warning_no_valid_outputs"
            states = []
            for index, (stage, label) in enumerate(zip(STAGES, LABELS)):
                configured = stage in settings
                enabled = configured and (stage != "ml_evidence" or bool(settings[stage].get("enabled")))
                state = "missing"
                if not supported:
                    state = "not_applicable"
                elif compatibility_issues:
                    state = "incompatible"
                elif no_valid_frames:
                    state = "no_valid_frames"
                elif stage == "ml_evidence":
                    coverage = ml_coverage.get(identifier) or {}
                    if int(coverage.get("observation_count") or 0) > 0 and coverage["completed_observation_count"] == coverage["observation_count"]:
                        state = "complete"
                    elif not enabled:
                        state = "not_required"
                    elif handoffs.get(identifier):
                        ml = handoffs[identifier]
                        state = {"running": "scheduled", "waiting_for_oracle": "queued", "waiting_for_producer": "queued"}.get(ml["state"], ml["state"])
                    elif pending_ml_matches:
                        state = "queued" if pending["status"] == "queued" else "scheduled" if pending["status"] in {"leased", "working"} else "paused"
                elif settings and not enabled:
                    state = "not_required"
                elif completed and depth > index:
                    state = "complete"
                elif pending:
                    state = "queued" if pending["status"] == "queued" else "scheduled" if pending["status"] in {"leased", "working"} else "paused"
                elif cohort.get("job_status") in {"failed", "cancelled", "dead_lettered"} and depth > index:
                    state = "failed" if cohort["job_status"] != "cancelled" else "cancelled"
                elif not snapshot and not recipe and cohort.get("generation_completed_at"):
                    state = "complete" if stage == "roi_refinement" else "unknown"
                result = {"id": stage, "label": label, "required": stage != "ml_evidence", "state": state}
                if stage == "ml_evidence":
                    result.update(ml_coverage.get(identifier) or {})
                    result.pop("asset_id", None)
                    result["complete"] = state == "complete"
                    if identifier in handoffs:
                        result["dispatch"] = handoffs[identifier]
                states.append(result)
            missing = [row["id"] for row in states if row["required"] and row["state"] not in {"complete", "not_required", "not_applicable"}]
            history = histories.get(identifier, [])
            preferred = next((row for row in history if str(row["id"]) == str(asset["preferred_generation_id"])), None)
            items.append({"asset_id": identifier, "filename": asset["filename"], "stages": states, "ready": supported and not missing,
                "missing_required": missing, "active_job_id": pending["job_id"] if pending else (
                    handoffs[identifier]["consumer_job_id"] if identifier in handoffs
                    and handoffs[identifier]["state"] in {"queued", "running", "waiting_for_oracle", "waiting_for_producer"} else None),
                "job_id": cohort.get("job_id"), "preset_name": recorded.get("name"),
                "warnings": (cohort.get("result") or {}).get("warnings") or [],
                "compatibility": {"compatible": not compatibility_issues, "issues": compatibility_issues},
                "preferred_generation_id": asset["preferred_generation_id"], "production": preferred, "generations": history})
        return {
            "items": items,
            "preset_revision_id": effective_revision_id,
            "requested_preset_revision_id": preset_revision_id,
            "comparison": comparison,
            "scope": "requested_assets",
            "ml_required": False,
        }

    @staticmethod
    def _summary_cursor_encode(payload: dict[str, Any]) -> str:
        encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")

    @staticmethod
    def _summary_cursor_decode(cursor: str | None) -> dict[str, Any]:
        if cursor is None:
            return {}
        try:
            decoded = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            payload = json.loads(decoded)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid processing summary cursor.") from exc
        if not isinstance(payload, dict) or payload.get("v") != 1:
            raise ValueError("Invalid processing summary cursor.")
        return payload

    @staticmethod
    def _empty_summary() -> dict[str, Any]:
        return {
            "asset_count": 0,
            "ready_count": 0,
            "stages": {
                "source": 0,
                **{stage: 0 for stage in STAGES},
            },
        }

    @classmethod
    def _add_summary_item(cls, summary: dict[str, Any], item: dict[str, Any]) -> None:
        summary["asset_count"] += 1
        if item["ready"]:
            summary["ready_count"] += 1
        # Source registration is the Processing steps source state. It is
        # intentionally counted independently of filesystem availability.
        summary["stages"]["source"] += 1
        for stage in item["stages"]:
            if stage["state"] == "complete":
                summary["stages"][stage["id"]] += 1

    def summary(
        self,
        *,
        project_id: str,
        preset_revision_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Assess one stable population chunk and aggregate it by collection.

        Clients combine chunks only when their opaque cursor chain remains
        valid. The cursor binds both project and comparison target, preventing
        a Production target edit from silently mixing two definitions of
        complete in a displayed rollup.
        """
        state = self._summary_cursor_decode(cursor)
        requested = str(preset_revision_id) if preset_revision_id else None
        if state and (state.get("project_id") != str(project_id)
                      or state.get("requested_preset_revision_id") != requested):
            raise ValueError("Processing summary cursor does not match this project or requested preset revision.")
        comparison = ProjectPresetTargetService(self.repository).comparison(
            project_id=project_id, preset_revision_id=requested,
        )
        target_identity = {
            "source": comparison["source"],
            "preset_revision_id": comparison["preset_revision_id"],
            "target_revision": comparison["target_revision"],
        }
        if state and state.get("comparison") != target_identity:
            raise ValueError("Processing comparison changed; restart the summary.")
        rows, has_more = self.storage.summary_asset_page(
            project_id=project_id, limit=limit, after_id=state.get("after_id"),
        )
        try:
            assessment = self.assess(
                project_id=project_id,
                asset_ids=[str(row["id"]) for row in rows],
                preset_revision_id=requested,
                summary_only=True,
            ) if rows or comparison["preset_revision_id"] else {"items": [], "comparison": comparison}
        except KeyError as exc:
            # An asset can be archived between the bounded page query and the
            # readiness query. Never expose that as an unhandled server error.
            raise ValueError("Processing population changed; retry the summary.") from exc
        # ``assess`` resolves the same comparison, but retain this assertion as
        # a guard if target resolution changes between the bounded reads.
        if assessment["comparison"] != comparison:
            raise ValueError("Processing comparison changed; restart the summary.")
        project = self._empty_summary()
        collections: dict[str, dict[str, Any]] = {}
        by_asset = {item["asset_id"]: item for item in assessment["items"]}
        for row in rows:
            item = by_asset[str(row["id"])]
            self._add_summary_item(project, item)
            # Memberships are distinct at registration time; retain a set here
            # to ensure malformed historical rows cannot double-count assets.
            for name in dict.fromkeys(str(value) for value in row.get("collections") or [] if value):
                bucket = collections.setdefault(name, {"name": name, **self._empty_summary()})
                self._add_summary_item(bucket, item)
        next_cursor = None
        if has_more and rows:
            next_cursor = self._summary_cursor_encode({
                "v": 1, "project_id": str(project_id), "after_id": str(rows[-1]["id"]),
                "requested_preset_revision_id": requested, "comparison": target_identity,
            })
        return {
            "project": project,
            "collections": [collections[name] for name in sorted(collections, key=str.casefold)],
            "next_cursor": next_cursor,
            "comparison": comparison,
        }
