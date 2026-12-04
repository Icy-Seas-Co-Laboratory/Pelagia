"""Validation and orchestration for durable Explorer experiment definitions."""

from __future__ import annotations

from collections.abc import Mapping
import json
import re
from typing import Any
from uuid import UUID

from ..storage.explorer_experiments import ExplorerExperimentRepository
from ..storage.processing_presets import ProcessingPresetRepository
from .context import AppContext
from .processing_presets import normalize_compatibility, normalize_preset_settings


class ExplorerExperimentService:
    """Resolve a save into an immutable, fully-normalized experiment definition."""

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Explorer experiments require PostgreSQL storage.")
        self.context = context
        self.repository = ExplorerExperimentRepository(context.repository)
        self.presets = ProcessingPresetRepository(context.repository)

    def create(self, *, project_id: str, name: str, definition: Mapping[str, Any],
               request_id: str | None, actor_user_id: str | None, actor_username: str) -> dict[str, Any]:
        scientific, view_state, notes = self.normalize_definition(project_id=project_id, definition=definition)
        return self._present(self.repository.create(
            project_id=project_id, name=name, notes=notes, definition=scientific, view_state=view_state,
            request_id=request_id,
            actor_user_id=actor_user_id, actor_username=actor_username,
        ))

    def add_revision(self, *, project_id: str, experiment_id: str,
                     expected_current_revision_id: str, request_id: str,
                     definition: Mapping[str, Any], actor_user_id: str | None,
                     actor_username: str) -> dict[str, Any]:
        scientific, view_state, notes = self.normalize_definition(project_id=project_id, definition=definition)
        return self._present_revision(self.repository.add_revision(
            project_id=project_id, experiment_id=experiment_id,
            expected_current_revision_id=expected_current_revision_id, request_id=request_id,
            definition=scientific, view_state=view_state, notes=notes,
            actor_user_id=actor_user_id, actor_username=actor_username,
        ))

    def normalize_definition(self, *, project_id: str, definition: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        if not isinstance(definition, Mapping):
            raise ValueError("definition must be an object.")
        allowed = {
            "configurations", "active_configuration_id", "focused_input", "sample", "notes", "view_state",
        }
        unknown = sorted(set(definition) - allowed)
        if unknown:
            raise ValueError("Unsupported experiment definition field(s): " + ", ".join(unknown) + ".")
        configurations = definition.get("configurations")
        if not isinstance(configurations, list) or not configurations:
            raise ValueError("definition.configurations must be a non-empty array.")
        normalized_configurations = [
            self._configuration(project_id=project_id, value=item, index=index)
            for index, item in enumerate(configurations)
        ]
        identifiers = [item["id"] for item in normalized_configurations]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Configuration ids must be unique within an experiment definition.")
        baselines = [item for item in normalized_configurations if item["is_baseline"]]
        if len(baselines) > 1:
            raise ValueError("At most one experiment configuration may be the baseline.")
        active = self._configuration_id(definition.get("active_configuration_id"), name="active_configuration_id")
        if active not in identifiers:
            raise ValueError("active_configuration_id must identify a saved configuration.")
        focused = self._input_reference(
            project_id=project_id, value=definition.get("focused_input"), name="focused_input", allow_none=True,
        )
        sample = self._sample(project_id=project_id, value=definition.get("sample"))
        notes = definition.get("notes")
        if notes is not None and not isinstance(notes, str):
            raise ValueError("definition.notes must be a string or null.")
        if isinstance(notes, str) and len(notes.strip()) > 16_000:
            raise ValueError("definition.notes must be at most 16000 characters.")
        view_state = self._view_state(definition.get("view_state", {}))
        # View state is persisted in a distinct database column and excluded from
        # the scientific definition hash; it must never be interpreted as a recipe.
        scientific = {
            "configurations": normalized_configurations,
            "active_configuration_id": active,
            "focused_input": focused,
            "sample": sample,
            "notes": notes.strip() if isinstance(notes, str) and notes.strip() else None,
        }
        return scientific, view_state, scientific["notes"]

    def _configuration(self, *, project_id: str, value: Any, index: int) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError(f"definition.configurations[{index}] must be an object.")
        allowed = {
            "id", "name", "settings", "compatibility", "base_preset_revision_id",
            "correction_input", "locked", "is_baseline",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"Unsupported configuration field(s): {', '.join(unknown)}.")
        identifier = self._configuration_id(value.get("id"), name=f"configurations[{index}].id")
        name = value.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise ValueError(f"configurations[{index}].name must contain between 1 and 120 characters.")
        if not isinstance(value.get("settings"), Mapping):
            raise ValueError(f"configurations[{index}].settings must be an object.")
        normalized_settings = normalize_preset_settings(value["settings"], self.context)
        correction_input = self._correction_input(
            project_id=project_id,
            value=value.get("correction_input"),
            mode=normalized_settings["preprocessing"]["correction_mode"],
            configured_window_size=normalized_settings["preprocessing"]["correction_window_size"],
            name=f"configurations[{index}].correction_input",
        )
        compatibility = normalize_compatibility(value.get("compatibility"))
        locked = value.get("locked", False)
        baseline = value.get("is_baseline", False)
        if not isinstance(locked, bool) or not isinstance(baseline, bool):
            raise ValueError(f"configurations[{index}].locked and is_baseline must be booleans.")
        preset_id = value.get("base_preset_revision_id")
        if preset_id is not None:
            try:
                preset = self.presets.get_revision(UUID(str(preset_id)), project_id=project_id)
            except ValueError as exc:
                raise ValueError(f"configurations[{index}].base_preset_revision_id must be a UUID.") from exc
            if preset is None:
                raise ValueError(f"configurations[{index}] references a preset revision unavailable in this project.")
            # The base is immutable provenance, not a pointer to follow. A
            # scientist may start from it and then save an exact, divergent
            # normalized configuration (for example B after changing one
            # threshold); the stored settings remain authoritative.
            preset_id = str(preset["id"])
        return {
            "id": identifier, "name": name.strip(), "settings": normalized_settings,
            "compatibility": compatibility, "base_preset_revision_id": preset_id,
            "correction_input": correction_input,
            "locked": locked, "is_baseline": baseline,
        }

    def _correction_input(
        self, *, project_id: str, value: Any, mode: str,
        configured_window_size: int, name: str,
    ) -> dict[str, Any] | None:
        if value is None:
            if mode != "none":
                return {"method": mode, "window_size": configured_window_size}
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"{name} must be an object or null.")
        allowed = {"method", "support_frames", "flatfield_axis", "window_size"}
        if set(value) - allowed:
            raise ValueError(f"{name} contains unsupported fields.")
        method = value.get("method")
        if method not in {"mean_background", "flatfield_profile"}:
            raise ValueError(f"{name}.method must be mean_background or flatfield_profile.")
        if method != mode:
            raise ValueError(f"{name}.method must match the configuration correction mode.")
        support_frames = value.get("support_frames")
        window_size = value.get("window_size")
        if (support_frames is None) == (window_size is None):
            raise ValueError(f"{name} must choose either window_size or support_frames, not both.")
        axis = value.get("flatfield_axis")
        if window_size is not None:
            if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size < 1:
                raise ValueError(f"{name}.window_size must be a positive integer.")
            if window_size != configured_window_size:
                raise ValueError(
                    f"{name}.window_size must match settings.preprocessing.correction_window_size."
                )
            if axis is not None:
                raise ValueError(f"{name}.flatfield_axis is not stored for centered windows.")
            return {"method": method, "window_size": window_size}
        if method == "flatfield_profile":
            if isinstance(axis, bool) or axis not in {0, 1}:
                raise ValueError(f"{name}.flatfield_axis is required for legacy explicit support.")
            axis = int(axis)
        elif axis is not None:
            raise ValueError(f"{name}.flatfield_axis is only valid for flatfield_profile.")
        if not isinstance(support_frames, list) or not support_frames:
            raise ValueError(f"{name}.support_frames must be a non-empty ordered array.")
        normalized = [
            self._correction_support_reference(
                project_id=project_id,
                value=item,
                name=f"{name}.support_frames[{index}]",
            )
            for index, item in enumerate(support_frames)
        ]
        identities = [
            (item["registered_asset_id"], item["frame_index"])
            for item in normalized
        ]
        if len(identities) != len(set(identities)):
            raise ValueError(f"{name}.support_frames must not contain duplicate frames.")
        return {
            "method": method,
            "support_frames": normalized,
            "flatfield_axis": axis,
        }

    def _correction_support_reference(
        self, *, project_id: str, value: Any, name: str,
    ) -> dict[str, Any]:
        """Normalize the same support-frame DTO accepted by processing-preview."""
        if not isinstance(value, Mapping):
            raise ValueError(f"{name} must be a correction support-frame object.")
        required = {"registered_asset_id", "frame_index"}
        allowed = required | {"expected_source_revision", "expected_source_array_hash"}
        if not required <= set(value) or not set(value) <= allowed:
            raise ValueError(
                f"{name} must contain registered_asset_id and frame_index; only "
                "expected_source_revision and expected_source_array_hash are optional."
            )
        try:
            asset_id = UUID(str(value["registered_asset_id"]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name}.registered_asset_id must be a UUID.") from exc
        frame_index = value["frame_index"]
        if isinstance(frame_index, bool) or not isinstance(frame_index, int) or frame_index < 0:
            raise ValueError(f"{name}.frame_index must be a non-negative integer.")
        asset = self.context.repository.get_asset(str(asset_id), project_id=project_id)
        if asset is None:
            raise ValueError(f"{name} references a registered asset unavailable in this project.")
        kind = str(asset.get("kind") or "")
        if kind == "image" and frame_index != 0:
            raise ValueError(f"{name}.frame_index must be zero for a single image asset.")
        known_count = (asset.get("metadata") or {}).get("source_frame_count")
        if (
            not isinstance(known_count, bool)
            and isinstance(known_count, int)
            and known_count >= 0
            and frame_index >= known_count
        ):
            raise ValueError(f"{name}.frame_index is outside the registered source frame count.")
        result: dict[str, Any] = {
            "registered_asset_id": str(asset_id),
            "frame_index": frame_index,
        }
        expected_revision = value.get("expected_source_revision")
        if expected_revision is not None:
            result["expected_source_revision"] = self._source_revision(
                expected_revision,
                asset_id=asset_id,
                frame_index=frame_index,
                checksum=str(asset["checksum"]),
                asset=asset,
                name=name,
            )
        expected_hash = value.get("expected_source_array_hash")
        if expected_hash is not None:
            if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                raise ValueError(
                    f"{name}.expected_source_array_hash must be a lowercase SHA-256 hex digest."
                )
            result["expected_source_array_hash"] = expected_hash
        return result

    @staticmethod
    def _configuration_id(value: Any, *, name: str) -> str:
        if not isinstance(value, (str, int)) or not str(value).strip() or len(str(value).strip()) > 120:
            raise ValueError(f"{name} must be a non-blank stable string identifier no longer than 120 characters.")
        return str(value).strip()

    def _sample(self, *, project_id: str, value: Any) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError("definition.sample must be an object.")
        unknown = sorted(set(value) - {"method", "inputs"})
        if unknown:
            raise ValueError("Unsupported sample field(s): " + ", ".join(unknown) + ".")
        if value.get("method") != "manual":
            raise ValueError("definition.sample.method must be 'manual' in Phase 1.")
        inputs = value.get("inputs")
        if not isinstance(inputs, list):
            raise ValueError("definition.sample.inputs must be an ordered array.")
        return {
            "method": "manual",
            "inputs": [
                self._input_reference(project_id=project_id, value=item, name=f"sample.inputs[{index}]", allow_none=False)
                for index, item in enumerate(inputs)
            ],
        }

    def _input_reference(self, *, project_id: str, value: Any, name: str, allow_none: bool) -> dict[str, Any] | None:
        if value is None and allow_none:
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"{name} must be an input reference object.")
        required = {"registered_asset_id", "frame_index", "source_checksum"}
        allowed = required | {"source_revision", "source_array_hash"}
        if not required <= set(value) or not set(value) <= allowed:
            raise ValueError(
                f"{name} must contain registered_asset_id, frame_index, and source_checksum; "
                "only source_revision and source_array_hash are optional."
            )
        try:
            asset_id = UUID(str(value["registered_asset_id"]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name}.registered_asset_id must be a UUID.") from exc
        frame_index = value["frame_index"]
        if isinstance(frame_index, bool) or not isinstance(frame_index, int) or frame_index < 0:
            raise ValueError(f"{name}.frame_index must be a non-negative integer.")
        checksum = value["source_checksum"]
        if not isinstance(checksum, str) or not checksum.strip() or len(checksum.strip()) > 512:
            raise ValueError(f"{name}.source_checksum must be a non-blank string.")
        asset = self.context.repository.get_asset(str(asset_id), project_id=project_id)
        if asset is None:
            raise ValueError(f"{name} references a registered asset unavailable in this project.")
        # raw_assets.media_count is often one for a video/sequence registration;
        # it is not a reliable per-frame bound. Only reject against an explicit
        # source_frame_count captured at registration. Availability remains a
        # materialization-time concern, so reopening never discards a historic
        # selection merely because its source is now unavailable.
        kind = str(asset.get("kind") or "")
        if kind == "image" and frame_index != 0:
            raise ValueError(f"{name}.frame_index must be zero for a single image asset.")
        known_count = (asset.get("metadata") or {}).get("source_frame_count")
        if (
            not isinstance(known_count, bool) and isinstance(known_count, int)
            and known_count >= 0 and frame_index >= known_count
        ):
            raise ValueError(f"{name}.frame_index is outside the registered source frame count.")
        if checksum.strip() != str(asset["checksum"]):
            raise ValueError(f"{name}.source_checksum does not match the registered asset identity.")
        result = {
            "registered_asset_id": str(asset_id), "frame_index": frame_index,
            "source_checksum": checksum.strip(),
        }
        source_revision = value.get("source_revision")
        if source_revision is not None:
            result["source_revision"] = self._source_revision(
                source_revision, asset_id=asset_id, frame_index=frame_index,
                checksum=checksum.strip(), asset=asset, name=name,
            )
        source_array_hash = value.get("source_array_hash")
        if source_array_hash is not None:
            if not isinstance(source_array_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", source_array_hash):
                raise ValueError(f"{name}.source_array_hash must be a lowercase SHA-256 hex digest.")
            result["source_array_hash"] = source_array_hash
        return result

    @staticmethod
    def _source_revision(value: Any, *, asset_id: UUID, frame_index: int, checksum: str,
                         asset: Mapping[str, Any], name: str) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError(f"{name}.source_revision must be an object.")
        expected = {
            "registered_asset_id", "registered_checksum", "registered_size_bytes", "frame_index",
            "selected_member", "source_scan_mode", "source_foreground_polarity", "line_scan_geometry", "stat",
        }
        if set(value) != expected:
            raise ValueError(f"{name}.source_revision must use the SourceExplorer source snapshot shape.")
        if str(value["registered_asset_id"]) != str(asset_id) or value["registered_checksum"] != checksum:
            raise ValueError(f"{name}.source_revision does not bind the selected registered asset identity.")
        if value["registered_size_bytes"] != int(asset["size_bytes"]) or value["frame_index"] != frame_index:
            raise ValueError(f"{name}.source_revision does not bind the selected registered frame identity.")
        member = value["selected_member"]
        if member is not None and (not isinstance(member, str) or len(member) > 512 or "/" in member or "\\" in member):
            raise ValueError(f"{name}.source_revision.selected_member must be a short basename or null.")
        if value["source_scan_mode"] not in {None, "area_scan", "line_scan"}:
            raise ValueError(f"{name}.source_revision.source_scan_mode is invalid.")
        if value["source_foreground_polarity"] not in {None, "dark", "bright"}:
            raise ValueError(f"{name}.source_revision.source_foreground_polarity is invalid.")
        stat = value["stat"]
        if not isinstance(stat, Mapping) or set(stat) != {"device", "inode", "size", "mtime_ns", "ctime_ns"}:
            raise ValueError(f"{name}.source_revision.stat must contain the observed filesystem revision fields.")
        canonical_stat: dict[str, str] = {}
        maximum_safe_legacy_integer = (1 << 53) - 1
        for key in stat:
            raw = stat[key]
            if isinstance(raw, str) and re.fullmatch(r"0|[1-9][0-9]*", raw):
                canonical_stat[key] = raw
            elif isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= maximum_safe_legacy_integer:
                # Old callers may still send a safely representable JSON number.
                # Larger JS numbers can already have lost nanosecond precision,
                # so an exact snapshot must use its decimal-string form.
                canonical_stat[key] = str(raw)
            else:
                raise ValueError(
                    f"{name}.source_revision.stat.{key} must be a non-negative decimal string; "
                    "legacy numeric values are accepted only through JavaScript's safe integer range."
                )
        # Keep the opaque line-scan descriptor as provenance, but only as JSON
        # metadata -- never as a path, decoded frame, or preview payload.
        line_geometry = value["line_scan_geometry"]
        if line_geometry is not None and not isinstance(line_geometry, Mapping):
            raise ValueError(f"{name}.source_revision.line_scan_geometry must be an object or null.")
        snapshot = dict(value)
        snapshot["stat"] = canonical_stat
        return snapshot

    @staticmethod
    def _view_state(value: Any) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError("definition.view_state must be an object.")
        try:
            encoded = json.dumps(value, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("definition.view_state must contain JSON values.") from exc
        if len(encoded.encode()) > 64 * 1024:
            raise ValueError("definition.view_state must be at most 64 KiB; previews are not durable state.")
        prohibited = {"data_url", "image_data", "preview_array", "pixel_array", "thumbnail_bytes"}
        def visit(item: Any) -> None:
            if isinstance(item, Mapping):
                if prohibited & set(item):
                    raise ValueError("definition.view_state must not contain preview image or array payloads.")
                for child in item.values():
                    visit(child)
            elif isinstance(item, list):
                for child in item:
                    visit(child)
        visit(value)
        return dict(value)

    @staticmethod
    def _present(row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["current_revision"] = ExplorerExperimentService._present_revision(item["current_revision"])
        return item

    @staticmethod
    def _present_revision(row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        definition = dict(item.pop("definition"))
        definition["view_state"] = item.pop("view_state")
        item["definition"] = definition
        return item
