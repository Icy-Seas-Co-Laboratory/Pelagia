"""Project-scoped management of registered source assets."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Sequence
from uuid import UUID, uuid5

from ..domain import (
    AssetKind,
    PlannedRun,
    RawAssetManifest,
    RunManifest,
    normalize_collections,
)
from ..processing.ingest import list_image_frame_files
from ..utils.serialization import json_ready


class AssetRegistrationConflict(ValueError):
    """A registered source cannot be changed without invalidating history."""


class AssetRegistrationService:
    """Edit source context, delete pristine registrations, and archive history."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    @staticmethod
    def source_revision(*, path: str, kind: str) -> dict[str, Any]:
        """Capture source identity to close the hash-to-write race."""
        source = Path(path).expanduser().resolve()
        root_stat = source.stat()
        revision: dict[str, Any] = {
            "path": str(source),
            "device": int(root_stat.st_dev),
            "inode": int(root_stat.st_ino),
            "size_bytes": int(root_stat.st_size),
            "modified_ns": int(root_stat.st_mtime_ns),
            "changed_ns": int(root_stat.st_ctime_ns),
        }
        if kind != AssetKind.IMAGE_SEQUENCE.value:
            return revision
        digest = hashlib.sha256()
        files = list_image_frame_files(source, recursive=False)
        for frame in files:
            stat = frame.stat()
            digest.update(str(frame.relative_to(source)).encode("utf-8"))
            digest.update(b"\0")
            digest.update(
                (
                    f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:"
                    f"{stat.st_mtime_ns}:{stat.st_ctime_ns}"
                ).encode("ascii")
            )
            digest.update(b"\0")
        revision.update({
            "member_count": len(files),
            "member_stat_sha256": digest.hexdigest(),
        })
        return revision

    @staticmethod
    def correction_input(
        *,
        asset_id: UUID | str,
        request_id: UUID | str,
        expected_checksum: str,
        expected_scan_mode: str,
        expected_line_scan_axis: str | None,
        expected_source_foreground_polarity: str,
        corrected_scan_mode: str,
        corrected_line_scan_axis: str | None,
        corrected_source_foreground_polarity: str,
        reason: str,
    ) -> dict[str, Any]:
        return {
            "asset_id": str(asset_id),
            "request_id": str(request_id),
            "expected_checksum": expected_checksum,
            "expected_scan_mode": expected_scan_mode,
            "expected_line_scan_axis": expected_line_scan_axis,
            "expected_source_foreground_polarity": expected_source_foreground_polarity,
            "corrected_scan_mode": corrected_scan_mode,
            "corrected_line_scan_axis": corrected_line_scan_axis,
            "corrected_source_foreground_polarity": corrected_source_foreground_polarity,
            "reason": reason.strip(),
        }

    def correction_replay(
        self,
        *,
        project_id: UUID | str,
        request_id: UUID | str,
        canonical_input: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Return an exact frozen correction response without touching the source."""
        project = UUID(str(project_id))
        run_id = uuid5(project, f"pelagia-source-context-correction:{request_id}")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT metadata FROM {self.repository.schema}.runs "
                "WHERE id = %s AND project_id = %s",
                (run_id, project),
            )
            existing = cursor.fetchone()
        return self._correction_replay(existing, canonical_input)

    def correct_context(
        self,
        *,
        project_id: UUID | str,
        asset_id: UUID | str,
        request_id: UUID | str,
        canonical_input: dict[str, Any],
        verified_asset: dict[str, Any],
        verified_revision: dict[str, Any],
        actor_user_id: str | None = None,
        actor_username: str | None = None,
    ) -> dict[str, Any] | None:
        """Supersede an immutable registration while retaining all old records."""
        project, asset = UUID(str(project_id)), UUID(str(asset_id))
        correction_request = UUID(str(request_id))
        run_id = uuid5(project, f"pelagia-source-context-correction:{correction_request}")
        replacement_asset_id = uuid5(run_id, f"{verified_asset['path']}\0{verified_asset['checksum']}")
        previous_context = {
            "scan_mode": canonical_input["expected_scan_mode"],
            "line_scan_axis": canonical_input["expected_line_scan_axis"],
            "source_foreground_polarity": canonical_input["expected_source_foreground_polarity"],
        }
        corrected_context = {
            "scan_mode": canonical_input["corrected_scan_mode"],
            "line_scan_axis": canonical_input["corrected_line_scan_axis"],
            "source_foreground_polarity": canonical_input["corrected_source_foreground_polarity"],
        }
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._lock(cursor, f"{project}:context-correction:{correction_request}")
                    cursor.execute(
                        f"SELECT metadata FROM {self.repository.schema}.runs "
                        "WHERE id = %s AND project_id = %s FOR UPDATE",
                        (run_id, project),
                    )
                    replay = self._correction_replay(cursor.fetchone(), canonical_input)
                    if replay is not None:
                        connection.commit()
                        return replay
                    state = self._state(cursor, project, asset, lock=True)
                    if state is None:
                        connection.rollback()
                        return None
                    if state["archived"]:
                        raise AssetRegistrationConflict(
                            "Archived source registrations cannot be context-corrected."
                        )
                    if state["source_context_editable"]:
                        raise AssetRegistrationConflict(
                            "This registration has no scientific history; update its source context directly."
                        )
                    if str(state["kind"]) == AssetKind.TELEMETRY.value:
                        raise AssetRegistrationConflict(
                            "Telemetry source context is managed through the telemetry workflow."
                        )
                    metadata = dict(state.get("metadata") or {})
                    if isinstance(metadata.get("source_context_superseded_by"), dict):
                        raise AssetRegistrationConflict(
                            "This registration was already superseded by another source-context correction."
                        )
                    current_context = self._context_from_metadata(metadata)
                    if str(state["checksum"]) != canonical_input["expected_checksum"]:
                        raise AssetRegistrationConflict(
                            "The registered checksum no longer matches the expected correction input."
                        )
                    if current_context != previous_context:
                        raise AssetRegistrationConflict(
                            "The registered scan type, axis, or polarity no longer matches the expected correction input."
                        )
                    if corrected_context == previous_context:
                        raise AssetRegistrationConflict(
                            "Corrected source context must differ from the registered source context."
                        )
                    if str(verified_asset["path"]) != str(state["path"]):
                        raise AssetRegistrationConflict("Verified source path does not match the registered source.")
                    if str(verified_asset["kind"]) != str(state["kind"]):
                        raise AssetRegistrationConflict("Verified source type does not match the registered source.")
                    if str(verified_asset["checksum"]) != str(state["checksum"]):
                        raise AssetRegistrationConflict(
                            "Source content changed since registration; it cannot be used for this correction."
                        )
                    if int(verified_asset["size_bytes"]) != int(state["size_bytes"]):
                        raise AssetRegistrationConflict(
                            "Source size changed since registration; it cannot be used for this correction."
                        )
                    try:
                        current_revision = self.source_revision(
                            path=str(state["path"]), kind=str(state["kind"]),
                        )
                    except (FileNotFoundError, OSError) as exc:
                        raise AssetRegistrationConflict(
                            "Source changed or disappeared after verification; try the correction again."
                        ) from exc
                    if current_revision != verified_revision:
                        raise AssetRegistrationConflict(
                            "Source changed after verification; try the correction again."
                        )

                    corrected_at = datetime.now(timezone.utc).isoformat()
                    lineage = {
                        "request_id": str(correction_request),
                        "supersedes_asset_id": str(asset),
                        "supersedes_run_id": str(state["run_id"]),
                        "previous_context": previous_context,
                        "corrected_context": corrected_context,
                        "reason": canonical_input["reason"],
                        "corrected_at": corrected_at,
                    }
                    if actor_user_id:
                        lineage["corrected_by_user_id"] = str(actor_user_id)
                    if actor_username:
                        lineage["corrected_by_username"] = actor_username
                    response = {
                        "status": "superseded",
                        "archived_asset_id": str(asset),
                        "archived_run_id": str(state["run_id"]),
                        "replacement_asset_id": str(replacement_asset_id),
                        "replacement_run_id": str(run_id),
                        "checksum": str(state["checksum"]),
                        "previous_context": previous_context,
                        "corrected_context": corrected_context,
                        "corrected_at": corrected_at,
                    }
                    collections = list(state.get("collections") or [])
                    preserved_metadata = dict(metadata)
                    for superseded_key in (
                        "asset_archive",
                        "asset_archive_history",
                        "source_context_correction",
                        "source_context_superseded_by",
                        "source_context_updated_at",
                        "source_context_updated_by_user_id",
                        "source_context_updated_by_username",
                    ):
                        preserved_metadata.pop(superseded_key, None)
                    replacement_metadata = {
                        # Preserve acquisition descriptors and immutable source
                        # references, then refresh analyzer-owned facts.
                        **preserved_metadata,
                        **dict(verified_asset.get("metadata") or {}),
                        "checksum_status": verified_asset.get("checksum_status", "computed"),
                        "source_registration_request_id": str(correction_request),
                        "collections": collections,
                        "source_scan_mode": corrected_context["scan_mode"],
                        "source_foreground_polarity": corrected_context["source_foreground_polarity"],
                        "source_context_correction": lineage,
                    }
                    if corrected_context["scan_mode"] == "line_scan":
                        replacement_metadata["line_scan_geometry"] = {
                            "scan_axis": corrected_context["line_scan_axis"]
                        }
                    registration_input = {
                        "request_id": str(correction_request),
                        "source_path": str(verified_asset["path"]),
                        "kind": str(verified_asset["kind"]),
                        "checksum": str(verified_asset["checksum"]),
                        "collections": collections,
                        **corrected_context,
                    }
                    registration_response = {
                        "run_id": str(run_id),
                        "asset_id": str(replacement_asset_id),
                        "job_count": 0,
                        "preview": {
                            "filename": str(verified_asset["filename"]),
                            "kind": str(verified_asset["kind"]),
                            "size_bytes": int(verified_asset["size_bytes"]),
                            "checksum": str(verified_asset["checksum"]),
                            "checksum_status": str(verified_asset.get("checksum_status", "computed")),
                            "media_count": int(verified_asset["media_count"]),
                            "warnings": list(verified_asset.get("warnings") or [])[:20],
                            "collections": collections,
                            **corrected_context,
                        },
                    }
                    self.repository.register_planned_run(
                        PlannedRun(
                            manifest=RunManifest(
                                run_id=str(run_id),
                                run_key=f"source-context-correction-{run_id}",
                                instrument="source-registration",
                                source_path=str(verified_asset["path"]),
                                source_type=str(verified_asset["kind"]),
                                created_at=datetime.now(timezone.utc),
                                metadata={
                                    "project_id": str(project),
                                    "api_endpoint": "POST /v2/assets/{asset_id}/registration/context-correction",
                                    "source_registration": {
                                        "input": registration_input,
                                        "response": registration_response,
                                    },
                                    "source_context_correction": {
                                        "input": canonical_input,
                                        "response": response,
                                    },
                                },
                                assets=[RawAssetManifest(
                                    asset_id=str(replacement_asset_id),
                                    filename=str(verified_asset["filename"]),
                                    path=str(verified_asset["path"]),
                                    kind=AssetKind(str(verified_asset["kind"])),
                                    size_bytes=int(verified_asset["size_bytes"]),
                                    checksum=str(verified_asset["checksum"]),
                                    collections=collections,
                                    media_count=int(verified_asset["media_count"]),
                                    metadata=replacement_metadata,
                                )],
                            ),
                            jobs=[],
                        ),
                        project_id=str(project),
                        _connection=connection,
                    )
                    archive = {
                        "archived_at": corrected_at,
                        "reason": "source_context_superseded",
                        "replacement_asset_id": str(replacement_asset_id),
                        "replacement_run_id": str(run_id),
                    }
                    if actor_user_id:
                        archive["archived_by_user_id"] = str(actor_user_id)
                    if actor_username:
                        archive["archived_by_username"] = actor_username
                    metadata["asset_archive"] = archive
                    metadata["source_context_superseded_by"] = {
                        "request_id": str(correction_request),
                        "replacement_asset_id": str(replacement_asset_id),
                        "replacement_run_id": str(run_id),
                        "corrected_at": corrected_at,
                    }
                    cursor.execute(
                        f"UPDATE {self.repository.schema}.raw_assets "
                        "SET metadata = %s::jsonb WHERE id = %s AND project_id = %s",
                        (json.dumps(json_ready(metadata)), asset, project),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return response

    def get(self, *, project_id: UUID | str, asset_id: UUID | str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            state = self._state(cursor, UUID(str(project_id)), UUID(str(asset_id)), lock=False)
        return None if state is None else self._view(state)

    def update(
        self,
        *,
        project_id: UUID | str,
        asset_id: UUID | str,
        collections: Sequence[str] | None,
        scan_mode: Literal["area_scan", "line_scan"] | None,
        line_scan_axis: Literal["x", "y"] | None,
        source_foreground_polarity: Literal["dark", "bright"] | None,
        actor_user_id: str | None = None,
        actor_username: str | None = None,
    ) -> dict[str, Any] | None:
        context_supplied = scan_mode is not None or source_foreground_polarity is not None
        if context_supplied:
            if scan_mode is None or source_foreground_polarity is None:
                raise ValueError("scan_mode and source_foreground_polarity must be updated together.")
            if scan_mode == "line_scan" and line_scan_axis is None:
                raise ValueError("line_scan_axis is required for line_scan assets.")
            if scan_mode != "line_scan" and line_scan_axis is not None:
                raise ValueError("line_scan_axis is only valid for line_scan assets.")
        elif line_scan_axis is not None:
            raise ValueError("line_scan_axis requires scan_mode and source_foreground_polarity.")
        project, asset = UUID(str(project_id)), UUID(str(asset_id))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    state = self._state(cursor, project, asset, lock=True)
                    if state is None:
                        connection.rollback()
                        return None
                    if state["archived"]:
                        raise AssetRegistrationConflict(
                            "Archived assets must be restored before their registration can be edited."
                        )
                    if str(state["kind"]) == AssetKind.TELEMETRY.value and context_supplied:
                        raise AssetRegistrationConflict(
                            "Telemetry scan type and polarity are managed through the telemetry workflow."
                        )
                    metadata = dict(state.get("metadata") or {})
                    resolved_collections = (
                        list(state.get("collections") or [])
                        if collections is None else normalize_collections(collections)
                    )
                    current_axis = (metadata.get("line_scan_geometry") or {}).get("scan_axis")
                    context_changed = context_supplied and (
                        metadata.get("source_scan_mode") != scan_mode
                        or metadata.get("source_foreground_polarity") != source_foreground_polarity
                        or (current_axis if metadata.get("source_scan_mode") == "line_scan" else None)
                        != (line_scan_axis if scan_mode == "line_scan" else None)
                    )
                    if context_changed and not state["source_context_editable"]:
                        raise AssetRegistrationConflict(
                            "Scan type, axis, and polarity are immutable after processing work or frozen run intent exists."
                        )
                    metadata["collections"] = resolved_collections
                    if context_supplied:
                        metadata["source_scan_mode"] = scan_mode
                        metadata["source_foreground_polarity"] = source_foreground_polarity
                        if scan_mode == "line_scan":
                            metadata["line_scan_geometry"] = {"scan_axis": line_scan_axis}
                        else:
                            metadata.pop("line_scan_geometry", None)
                    if context_changed:
                        metadata["source_context_revision"] = int(metadata.get("source_context_revision") or 0) + 1
                        metadata["source_context_updated_at"] = datetime.now(timezone.utc).isoformat()
                        if actor_user_id:
                            metadata["source_context_updated_by_user_id"] = actor_user_id
                        if actor_username:
                            metadata["source_context_updated_by_username"] = actor_username
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.raw_assets
                        SET collections = %s, metadata = %s::jsonb
                        WHERE id = %s AND project_id = %s""",
                        (resolved_collections, json.dumps(json_ready(metadata)), asset, project),
                    )
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.frame_processing_status
                        SET collections = %s, updated_at = NOW()
                        WHERE asset_id = %s AND project_id = %s""",
                        (resolved_collections, asset, project),
                    )
                    self._update_registration_replay(
                        cursor, state, resolved_collections, scan_mode,
                        line_scan_axis, source_foreground_polarity, context_supplied,
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        updated = self.get(project_id=project, asset_id=asset)
        if updated is None:  # pragma: no cover - row is locked until commit
            raise RuntimeError("Updated registration disappeared.")
        return updated

    def remove(
        self, *, project_id: UUID | str, asset_id: UUID | str,
        actor_user_id: str | None = None, actor_username: str | None = None,
    ) -> dict[str, Any] | None:
        """Delete a pristine v2 registration or reversibly archive any other asset."""
        project, asset = UUID(str(project_id)), UUID(str(asset_id))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    state = self._state(cursor, project, asset, lock=True)
                    if state is None:
                        connection.rollback()
                        return None
                    archive = state["archive"]
                    if archive is not None:
                        # DELETE remains idempotent even though an archived record is
                        # intentionally retained for scientific history and restore.
                        return self._archived_result(state, archive)
                    if state["hard_deletable"]:
                        cursor.execute(
                            f"DELETE FROM {self.repository.schema}.runs "
                            "WHERE id = %s AND project_id = %s RETURNING id",
                            (state["run_id"], project),
                        )
                        if cursor.fetchone() is None:  # pragma: no cover - locked asset guarantees run
                            raise RuntimeError("Registered acquisition run disappeared.")
                        result = {
                            "status": "deleted",
                            "asset_id": asset,
                            "acquisition_run_id": UUID(str(state["run_id"])),
                            "archived_at": None,
                        }
                    else:
                        archive = {
                            "archived_at": datetime.now(timezone.utc).isoformat(),
                            "reason": "removed_from_import",
                        }
                        if actor_user_id:
                            archive["archived_by_user_id"] = str(actor_user_id)
                        if actor_username:
                            archive["archived_by_username"] = actor_username
                        metadata = dict(state.get("metadata") or {})
                        metadata["asset_archive"] = archive
                        cursor.execute(
                            f"UPDATE {self.repository.schema}.raw_assets "
                            "SET metadata = %s::jsonb WHERE id = %s AND project_id = %s",
                            (json.dumps(json_ready(metadata)), asset, project),
                        )
                        result = self._archived_result(state, archive)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return result

    def restore(
        self, *, project_id: UUID | str, asset_id: UUID | str,
        actor_user_id: str | None = None, actor_username: str | None = None,
    ) -> dict[str, Any] | None:
        """Restore an archived asset while retaining an append-only archive event."""
        project, asset = UUID(str(project_id)), UUID(str(asset_id))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    state = self._state(cursor, project, asset, lock=True)
                    if state is None:
                        connection.rollback()
                        return None
                    archive = state["archive"]
                    if archive is not None:
                        if archive.get("reason") == "source_context_superseded":
                            raise AssetRegistrationConflict(
                                "A superseded source registration cannot be restored; use its audited replacement."
                            )
                        metadata = dict(state.get("metadata") or {})
                        restored_event = {
                            **archive,
                            "restored_at": datetime.now(timezone.utc).isoformat(),
                        }
                        if actor_user_id:
                            restored_event["restored_by_user_id"] = str(actor_user_id)
                        if actor_username:
                            restored_event["restored_by_username"] = actor_username
                        history = list(metadata.get("asset_archive_history") or [])
                        history.append(restored_event)
                        metadata["asset_archive_history"] = history
                        metadata.pop("asset_archive", None)
                        cursor.execute(
                            f"UPDATE {self.repository.schema}.raw_assets "
                            "SET metadata = %s::jsonb WHERE id = %s AND project_id = %s",
                            (json.dumps(json_ready(metadata)), asset, project),
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        restored = self.get(project_id=project, asset_id=asset)
        if restored is None:  # pragma: no cover - row is locked until commit
            raise RuntimeError("Restored registration disappeared.")
        return restored

    def _state(self, cursor: Any, project: UUID, asset: UUID, *, lock: bool) -> dict[str, Any] | None:
        lock_clause = "FOR UPDATE OF assets, runs" if lock else ""
        cursor.execute(
            f"""SELECT assets.*, runs.instrument, runs.metadata AS run_metadata,
                       (SELECT COUNT(*) FROM {self.repository.schema}.raw_assets siblings
                        WHERE siblings.run_id = assets.run_id) AS run_asset_count,
                       (SELECT COUNT(*) FROM {self.repository.schema}.frames frames
                        WHERE frames.asset_id = assets.id) AS frame_count,
                       (SELECT COUNT(*) FROM {self.repository.schema}.processing_jobs jobs
                        WHERE jobs.asset_id = assets.id OR jobs.run_id = assets.run_id) AS job_count,
                       (SELECT COUNT(*) FROM {self.repository.schema}.processing_run_targets targets
                        WHERE targets.asset_id = assets.id AND targets.project_id = assets.project_id) AS frozen_target_count,
                       (SELECT COUNT(*) FROM {self.repository.schema}.processing_population_assets populations
                        WHERE populations.asset_id = assets.id
                          AND populations.project_id = assets.project_id) AS frozen_population_count,
                       EXISTS (SELECT 1 FROM {self.repository.schema}.telemetry_sources telemetry
                               WHERE telemetry.raw_asset_id = assets.id) AS has_telemetry
                FROM {self.repository.schema}.raw_assets assets
                JOIN {self.repository.schema}.runs runs
                  ON runs.id = assets.run_id AND runs.project_id = assets.project_id
                WHERE assets.id = %s AND assets.project_id = %s
                {lock_clause}""",
            (asset, project),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        metadata = dict(row.get("metadata") or {})
        archive = metadata.get("asset_archive")
        archive = archive if isinstance(archive, dict) else None
        pristine = (
            int(row["frame_count"]) == 0
            and int(row["job_count"]) == 0
            and int(row["frozen_target_count"]) == 0
            and int(row["frozen_population_count"]) == 0
            and not bool(row["has_telemetry"])
        )
        is_v2_registration = (
            str(row.get("instrument")) == "source-registration"
            and isinstance(dict(row.get("run_metadata") or {}).get("source_registration"), dict)
        )
        hard_deletable = (
            pristine
            and is_v2_registration
            and int(row["run_asset_count"]) == 1
            and not metadata.get("asset_archive_history")
            and not metadata.get("source_context_correction")
            and not metadata.get("source_context_superseded_by")
        )
        archived = archive is not None
        restorable = bool(
            archived and archive.get("reason") != "source_context_superseded"
        )
        removal_action = None if archived else ("delete" if hard_deletable else "archive")
        blocking_reason = None
        if archived:
            blocking_reason = (
                "This registration was superseded by an audited source-context correction."
                if not restorable
                else "This asset is archived. Restore it to make it active."
            )
        return {
            **row,
            "archive": archive,
            "archived": archived,
            "hard_deletable": hard_deletable,
            "source_context_editable": pristine and not archived,
            "removable": not archived,
            "restorable": restorable,
            "removal_action": removal_action,
            "blocking_reason": blocking_reason,
        }

    @staticmethod
    def _view(state: dict[str, Any]) -> dict[str, Any]:
        metadata = dict(state.get("metadata") or {})
        geometry = metadata.get("line_scan_geometry")
        superseded_by = metadata.get("source_context_superseded_by")
        correction = metadata.get("source_context_correction")
        return {
            "id": state["id"],
            "acquisition_run_id": state["run_id"],
            "filename": state["filename"],
            "path": state["path"],
            "kind": str(state["kind"]),
            "checksum": state["checksum"],
            "size_bytes": int(state["size_bytes"]),
            "media_count": int(state["media_count"]),
            "collections": list(state.get("collections") or []),
            "scan_mode": metadata.get("source_scan_mode"),
            "line_scan_axis": geometry.get("scan_axis") if isinstance(geometry, dict) else None,
            "source_foreground_polarity": metadata.get("source_foreground_polarity"),
            "frame_count": int(state["frame_count"]),
            "archived": bool(state["archived"]),
            "archived_at": state["archive"].get("archived_at") if state["archive"] else None,
            "source_context_editable": bool(state["source_context_editable"]),
            "removable": bool(state["removable"]),
            "restorable": bool(state["restorable"]),
            "removal_action": state["removal_action"],
            "blocking_reason": state["blocking_reason"],
            "superseded_by_asset_id": (
                superseded_by.get("replacement_asset_id")
                if isinstance(superseded_by, dict) else None
            ),
            "supersedes_asset_id": (
                correction.get("supersedes_asset_id")
                if isinstance(correction, dict) else None
            ),
        }

    @staticmethod
    def _archived_result(state: dict[str, Any], archive: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "archived",
            "asset_id": UUID(str(state["id"])),
            "acquisition_run_id": UUID(str(state["run_id"])),
            "archived_at": archive["archived_at"],
        }

    def _update_registration_replay(
        self, cursor: Any, state: dict[str, Any], collections: list[str],
        scan_mode: str | None, line_scan_axis: str | None, polarity: str | None,
        context_supplied: bool,
    ) -> None:
        run_metadata = dict(state.get("run_metadata") or {})
        registration = run_metadata.get("source_registration")
        if not isinstance(registration, dict):
            return
        registration = dict(registration)
        stored_input = registration.get("input")
        if isinstance(stored_input, dict):
            updated_input = {**stored_input, "collections": collections}
            if context_supplied:
                updated_input.update({
                    "scan_mode": scan_mode,
                    "line_scan_axis": line_scan_axis,
                    "source_foreground_polarity": polarity,
                })
            registration["input"] = updated_input
        response = registration.get("response")
        if isinstance(response, dict) and isinstance(response.get("preview"), dict):
            updated_preview = {**response["preview"], "collections": collections}
            if context_supplied:
                updated_preview.update({
                    "scan_mode": scan_mode,
                    "line_scan_axis": line_scan_axis,
                    "source_foreground_polarity": polarity,
                })
            registration["response"] = {
                **response,
                "preview": updated_preview,
            }
        run_metadata["source_registration"] = registration
        cursor.execute(
            f"UPDATE {self.repository.schema}.runs SET metadata = %s::jsonb "
            "WHERE id = %s AND project_id = %s",
            (json.dumps(json_ready(run_metadata)), state["run_id"], state["project_id"]),
        )

    @staticmethod
    def _context_from_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
        geometry = metadata.get("line_scan_geometry")
        scan_mode = metadata.get("source_scan_mode")
        return {
            "scan_mode": scan_mode,
            "line_scan_axis": (
                geometry.get("scan_axis")
                if scan_mode == "line_scan" and isinstance(geometry, dict)
                else None
            ),
            "source_foreground_polarity": metadata.get("source_foreground_polarity"),
        }

    @staticmethod
    def _lock(cursor: Any, key: str) -> None:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))

    @staticmethod
    def _correction_replay(
        existing: dict[str, Any] | None,
        canonical_input: dict[str, Any],
    ) -> dict[str, Any] | None:
        if existing is None:
            return None
        correction = dict(existing.get("metadata") or {}).get("source_context_correction")
        if not isinstance(correction, dict):
            raise AssetRegistrationConflict(
                "request_id has an incompatible prior source-context correction."
            )
        if correction.get("input") != canonical_input:
            raise AssetRegistrationConflict(
                "request_id was already used with different source-context correction input."
            )
        response = correction.get("response")
        if not isinstance(response, dict):
            raise AssetRegistrationConflict(
                "request_id has an incompatible prior source-context correction."
            )
        return dict(response)
