from __future__ import annotations

import hashlib
import json
import signal
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..config import CoreConfig
from ..domain import AssetKind, JobStatus, PipelineStage, PlannedRun, RawAssetManifest, RunManifest, normalize_collections
from ..observability import configure_core_logging
from ..services.context import AppContext
from ..services.job_commands import ExtractFramesCommand, PreprocessFramesCommand, SegmentFramesCommand
from ..services.pipeline import PipelineService
from ..utils.serialization import json_ready
from ..version import build_info


try:
    import typer
except ImportError:  # pragma: no cover - argparse fallback covers no-typer envs
    typer = None


if typer is not None:
    app = typer.Typer(help="Pelagia command line tools.")
    environment_app = typer.Typer(help="Create, synchronize, and inspect worker environments.")
    app.add_typer(environment_app, name="env")

    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _path_size_bytes(path: Path) -> int:
        if path.is_file():
            return path.stat().st_size
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())

    def _queued_path_size_bytes(path: Path, stat_size_bytes: int) -> int:
        if path.is_file():
            return int(stat_size_bytes)
        return 0

    def _require_full_frame_ingest(n_tile: Optional[int]) -> int:
        """Keep legacy config values from enabling retired input-frame tiling."""
        if n_tile is None:
            return 1
        if int(n_tile) != 1:
            raise typer.BadParameter(
                "must be 1; input-frame tiling has been retired.",
                param_hint="--n-tile",
            )
        return 1

    def _interchange_shard_payloads(path: Path, payload: dict) -> list[dict]:
        from pelagia_interchange import Dataset

        dataset = Dataset.open(path)
        shard_payloads = []
        next_frame_index = 1
        for shard in dataset.manifest.shards:
            shard_payloads.append({
                **payload,
                "interchange_dataset_uuid": dataset.manifest.dataset_uuid,
                "interchange_shard_uuid": str(shard["shard_uuid"]),
                "interchange_shard_start_index": next_frame_index,
                "interchange_shard_frame_count": int(shard["frame_count"]),
            })
            next_frame_index += int(shard["frame_count"])
        return shard_payloads or [payload]

    def _config_from_options(
        kvstore_root: Optional[Path],
        database_dsn: Optional[str],
        schema: Optional[str],
    ) -> CoreConfig:
        config = CoreConfig.load()
        if kvstore_root is not None:
            config.kvstore.root_path = kvstore_root
        if database_dsn is not None:
            config.database.dsn = database_dsn
        if schema is not None:
            config.database.schema_name = schema
        return config

    def _context_from_options(
        kvstore_root: Optional[Path],
        database_dsn: Optional[str],
        schema: Optional[str],
        *,
        initialize_schema: bool = False,
    ) -> AppContext:
        config = _config_from_options(kvstore_root, database_dsn, schema)
        configure_core_logging(config)
        context = AppContext.from_config(config)
        if initialize_schema and context.repository is not None:
            context.repository.initialize_schema()
        return context

    def _repository_from_options(
        kvstore_root: Optional[Path],
        database_dsn: Optional[str],
        schema: Optional[str],
    ):
        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required for this command.")
        return context.repository

    def _list_all_projects(repository, *, active_only: bool) -> list[dict]:
        projects = []
        offset = 0
        while True:
            page = repository.list_projects(active_only=active_only, limit=100, offset=offset)
            projects.extend(page)
            if len(page) < 100:
                return projects
            offset += len(page)

    def _echo_json(payload: object) -> None:
        typer.echo(json.dumps(json_ready(payload), indent=2, sort_keys=True))

    def _read_json_object(path: Path, *, option_name: str) -> dict:
        """Load a JSON object supplied as a reproducible command configuration."""
        resolved = path.expanduser().resolve()
        try:
            payload = json.loads(resolved.read_text(encoding="utf-8"))
        except OSError as exc:
            raise typer.BadParameter(f"Cannot read {resolved}: {exc}", param_hint=option_name) from exc
        except json.JSONDecodeError as exc:
            raise typer.BadParameter(
                f"Invalid JSON in {resolved}: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
                param_hint=option_name,
            ) from exc
        if not isinstance(payload, dict):
            raise typer.BadParameter("Configuration must be a JSON object.", param_hint=option_name)
        return payload

    @environment_app.command("sync")
    def environment_sync(
        profile: str,
        root: Path = Path("."),
        python: Optional[str] = None,
        uv: Optional[Path] = None,
        imagecodecs_wheel: Optional[Path] = None,
        dry_run: bool = False,
    ) -> None:
        """Create and install a named worker environment."""
        from .environments import sync_profile

        try:
            result = sync_profile(
                profile,
                root=root,
                python=python,
                uv=uv,
                imagecodecs_wheel=imagecodecs_wheel,
                dry_run=dry_run,
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        _echo_json(result)

    @environment_app.command("doctor")
    def environment_doctor(
        profile: str = "all",
        root: Path = Path("."),
        require_jpegxs: bool = False,
    ) -> None:
        """Report whether named worker environments are ready to run."""
        from .environments import doctor_profiles

        try:
            result = doctor_profiles(
                profile,
                root=root,
                require_jpegxs=require_jpegxs,
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        _echo_json(result)
        if not result["healthy"]:
            raise typer.Exit(code=1)

    def _split_csv(value: Optional[str]) -> list[str]:
        if not value:
            return []
        return [item.strip() for item in value.split(",") if item.strip()]

    def _project_id_from_key(context: AppContext, project_key: Optional[str] = None) -> str:
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required for project lookup.")
        resolved_key = project_key or context.config.auth.dev_project_key
        project = context.repository.get_project_by_key(resolved_key)
        if project is None:
            raise RuntimeError(
                f"Project {resolved_key!r} was not found. Create it with `create-project` or `create-dev-login`."
            )
        return str(project["id"])

    def _segment_payload(
        frame_ids: Optional[str],
        start_frame: Optional[int],
        end_frame: Optional[int],
        limit: Optional[int],
        threshold: Optional[float],
        frame_payload_kind: Optional[str],
        apply_preprocessing: Optional[bool],
        min_field_value: Optional[float],
        max_field_value: Optional[float],
        apply_mask: Optional[bool],
        crop_enabled: Optional[bool],
        crop_x: Optional[int],
        crop_y: Optional[int],
        crop_w: Optional[int],
        crop_h: Optional[int],
        min_perimeter: Optional[float],
        max_perimeter: Optional[float],
        padding: Optional[int],
        roi_encoding: Optional[str],
        zstd_min_bytes: Optional[int],
        processing_defaults,
    ) -> dict:
        roi_filter_defaults = processing_defaults.roi_filter
        roi_recording_defaults = processing_defaults.roi_recording
        preprocessing_defaults = processing_defaults.preprocessing
        return {
            "frame_ids": _split_csv(frame_ids),
            "start_frame": start_frame,
            "end_frame": end_frame,
            "limit": limit,
            "threshold": threshold,
            "frame_payload_kind": frame_payload_kind or "original",
            "apply_preprocessing": (
                (frame_payload_kind or "original") in {"original", "raw"}
                if apply_preprocessing is None
                else apply_preprocessing
            ),
            "min_field_value": min_field_value,
            "max_field_value": max_field_value,
            "apply_mask": preprocessing_defaults.apply_mask if apply_mask is None else apply_mask,
            "crop_enabled": (
                preprocessing_defaults.crop_enabled
                if crop_enabled is None
                else crop_enabled
            ),
            "crop_x": preprocessing_defaults.crop_x if crop_x is None else crop_x,
            "crop_y": preprocessing_defaults.crop_y if crop_y is None else crop_y,
            "crop_w": preprocessing_defaults.crop_w if crop_w is None else crop_w,
            "crop_h": preprocessing_defaults.crop_h if crop_h is None else crop_h,
            "min_perimeter": roi_filter_defaults.min_perimeter if min_perimeter is None else min_perimeter,
            "max_perimeter": roi_filter_defaults.max_perimeter if max_perimeter is None else max_perimeter,
            "padding": roi_recording_defaults.padding if padding is None else padding,
            "roi_encoding": roi_encoding,
            "small_roi_encoding": roi_recording_defaults.small_roi_encoding,
            "large_roi_encoding": roi_recording_defaults.large_roi_encoding,
            "large_roi_min_pixels": roi_recording_defaults.large_roi_min_pixels,
            "roi_quality": roi_recording_defaults.roi_quality,
            "mask_encoding": roi_recording_defaults.mask_encoding,
        }

    def _preprocess_payload(
        frame_ids: Optional[str],
        start_frame: Optional[int],
        end_frame: Optional[int],
        limit: Optional[int],
        min_field_value: Optional[float],
        max_field_value: Optional[float],
        apply_mask: Optional[bool],
        crop_enabled: Optional[bool],
        crop_x: Optional[int],
        crop_y: Optional[int],
        crop_w: Optional[int],
        crop_h: Optional[int],
        encoding: Optional[str],
        processing_defaults,
    ) -> dict:
        preprocessing_defaults = processing_defaults.preprocessing
        return {
            "frame_ids": _split_csv(frame_ids),
            "start_frame": start_frame,
            "end_frame": end_frame,
            "limit": limit,
            "min_field_value": min_field_value,
            "max_field_value": max_field_value,
            "apply_mask": preprocessing_defaults.apply_mask if apply_mask is None else apply_mask,
            "crop_enabled": (
                preprocessing_defaults.crop_enabled
                if crop_enabled is None
                else crop_enabled
            ),
            "crop_x": preprocessing_defaults.crop_x if crop_x is None else crop_x,
            "crop_y": preprocessing_defaults.crop_y if crop_y is None else crop_y,
            "crop_w": preprocessing_defaults.crop_w if crop_w is None else crop_w,
            "crop_h": preprocessing_defaults.crop_h if crop_h is None else crop_h,
            "encoding": encoding,
        }

    def _resolve_segment_target(
        repository,
        run_id: Optional[str],
        asset_id: Optional[str],
        payload: dict,
        *,
        project_id: Optional[str] = None,
    ) -> tuple[Optional[str], str]:
        resolved_run_id = run_id
        resolved_asset_id = asset_id

        if resolved_asset_id is None and payload["frame_ids"]:
            first_frame = repository.get_frame_record(payload["frame_ids"][0], project_id=project_id)
            if first_frame is None:
                raise RuntimeError(f"Frame {payload['frame_ids'][0]!r} was not found.")
            resolved_run_id = resolved_run_id or first_frame.run_id
            resolved_asset_id = first_frame.asset_id

        if resolved_asset_id is None:
            raise RuntimeError("Segmentation requires --asset-id or --frame-ids.")

        if resolved_run_id is None:
            asset = repository.get_asset(resolved_asset_id, project_id=project_id)
            if asset is None:
                raise RuntimeError(f"Asset {resolved_asset_id!r} was not found.")
            resolved_run_id = asset.get("run_id")

        return resolved_run_id, resolved_asset_id

    def _sorted_jobs(rows: list[dict], limit: int) -> list[dict]:
        def sort_key(row: dict) -> tuple[object, str]:
            fallback = datetime.min.replace(tzinfo=timezone.utc)
            return (row.get("created_at") or fallback, str(row.get("id") or ""))

        return sorted(rows, key=sort_key, reverse=True)[:limit]

    def _register_video(
        context: AppContext,
        input_path: Path,
        run_id: Optional[str],
        asset_id: Optional[str],
        run_key: Optional[str],
        instrument: str,
        collections: Optional[str],
        *,
        cli_command: str,
        project_key: Optional[str] = None,
        compute_checksum: bool = True,
    ) -> tuple[str, str, str, list[str]]:
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to register video assets.")

        project_id = _project_id_from_key(context, project_key)
        resolved = input_path.expanduser().resolve()
        resolved_run_id = run_id or str(uuid.uuid4())
        resolved_asset_id = asset_id or str(uuid.uuid4())
        from ..processing.ingest import is_interchange_dataset
        from ..processing.ingest_analysis import analyze_interchange_asset

        is_interchange = is_interchange_dataset(resolved)
        is_image_sequence = resolved.is_dir() and not is_interchange
        asset_kind = (
            AssetKind.INTERCHANGE
            if is_interchange
            else AssetKind.IMAGE_SEQUENCE if is_image_sequence else AssetKind.VIDEO
        )
        source_type = asset_kind.value
        run_key_prefix = asset_kind.value
        resolved_run_key = run_key or f"{run_key_prefix}:{resolved.stem}:{uuid.uuid4().hex[:12]}"
        filename = resolved.name
        stat = resolved.stat()
        interchange_analysis = (
            analyze_interchange_asset(resolved, collections=collections)
            if is_interchange
            else None
        )
        normalized_collections = (
            interchange_analysis.collections
            if interchange_analysis is not None
            else normalize_collections(collections)
        )
        checksum = (
            f"sha256:{_sha256_file(resolved)}"
            if compute_checksum and resolved.is_file()
            else f"uncomputed:size={stat.st_size}:mtime_ns={stat.st_mtime_ns}"
        )
        if compute_checksum and resolved.is_dir():
            checksum = f"directory:size={_path_size_bytes(resolved)}:mtime_ns={stat.st_mtime_ns}"
        if interchange_analysis is not None:
            checksum = interchange_analysis.checksum
        size_bytes = (
            _path_size_bytes(resolved)
            if compute_checksum
            else _queued_path_size_bytes(resolved, stat.st_size)
        )
        if interchange_analysis is not None:
            size_bytes = interchange_analysis.size_bytes
        asset_metadata = {
            "cli_command": cli_command,
            "checksum_status": (
                interchange_analysis.checksum_status
                if interchange_analysis is not None
                else "computed" if compute_checksum else "deferred"
            ),
            "project_id": project_id,
            **(interchange_analysis.metadata if interchange_analysis is not None else {}),
        }

        planned_run = PlannedRun(
            manifest=RunManifest(
                run_id=resolved_run_id,
                run_key=resolved_run_key,
                instrument=instrument,
                source_path=str(resolved),
                source_type=source_type,
                created_at=datetime.now(timezone.utc),
                metadata={
                    "cli_command": cli_command,
                    "checksum_status": asset_metadata["checksum_status"],
                    "project_id": project_id,
                },
                assets=[
                    RawAssetManifest(
                        asset_id=resolved_asset_id,
                        filename=filename,
                        path=str(resolved),
                        kind=asset_kind,
                        size_bytes=size_bytes,
                        checksum=checksum,
                        collections=normalized_collections,
                        media_count=(
                            interchange_analysis.media_count
                            if interchange_analysis is not None
                            else 1
                        ),
                        metadata=asset_metadata,
                    )
                ],
            )
        )
        context.repository.register_planned_run(planned_run, project_id=project_id)
        return resolved_run_id, resolved_asset_id, resolved_run_key, normalized_collections

    def _extract_frames_common(
        input_path: Path,
        n_tile: Optional[int],
        kvstore_root: Optional[Path],
        database_dsn: Optional[str],
        schema: Optional[str],
        run_id: Optional[str],
        asset_id: Optional[str],
        run_key: Optional[str],
        instrument: str,
        collections: Optional[str],
        adaptive_background_subtraction: Optional[bool] = None,
        adaptive_background_period: Optional[int] = None,
        apply_mask: Optional[bool] = None,
        mask_path: Optional[str] = None,
        project_key: Optional[str] = None,
    ) -> tuple[AppContext, dict]:
        from ..processing.ingest import ingest_image_folder, ingest_interchange_dataset, ingest_video_file, is_interchange_dataset

        resolved = input_path.expanduser().resolve()
        context = _context_from_options(kvstore_root, database_dsn, schema)
        resolved_run_id, resolved_asset_id, resolved_run_key, normalized_collections = _register_video(
            context,
            resolved,
            run_id,
            asset_id,
            run_key,
            instrument,
            collections,
            cli_command="extract_frames",
            project_key=project_key,
            compute_checksum=True,
        )
        preprocessing_defaults = context.config.processing.preprocessing
        resolved_n_tile = _require_full_frame_ingest(n_tile)
        resolved_adaptive_background_subtraction = (
            preprocessing_defaults.adaptive_background_subtraction
            if adaptive_background_subtraction is None
            else adaptive_background_subtraction
        )
        resolved_adaptive_background_period = (
            preprocessing_defaults.adaptive_background_period
            if adaptive_background_period is None
            else adaptive_background_period
        )
        resolved_apply_mask = preprocessing_defaults.apply_mask if apply_mask is None else apply_mask
        resolved_mask_path = preprocessing_defaults.mask_path if mask_path is None else mask_path
        if is_interchange_dataset(resolved):
            frame_rows = ingest_interchange_dataset(
                resolved,
                context=context,
                run_id=resolved_run_id,
                asset_id=resolved_asset_id,
                metadata={"cli_command": "extract_frames", "collections": normalized_collections},
            )
        elif resolved.is_dir():
            frame_rows = ingest_image_folder(
                resolved,
                context=context,
                run_id=resolved_run_id,
                asset_id=resolved_asset_id,
                metadata={"cli_command": "extract_frames", "collections": normalized_collections},
            )
        else:
            frame_rows = ingest_video_file(
                resolved,
                n_tile=resolved_n_tile,
                context=context,
                run_id=resolved_run_id,
                asset_id=resolved_asset_id,
                metadata={"cli_command": "extract_frames", "collections": normalized_collections},
                adaptive_background_subtraction=resolved_adaptive_background_subtraction,
                adaptive_background_period=resolved_adaptive_background_period,
                apply_mask=resolved_apply_mask,
                mask_path=resolved_mask_path,
            )
        return context, {
            "run_id": resolved_run_id,
            "asset_id": resolved_asset_id,
            "run_key": resolved_run_key,
            "source_path": str(resolved),
            "collections": normalized_collections,
            "frame_count": len(frame_rows),
            "frame_ids": [row["id"] for row in frame_rows],
        }

    @app.command("init-kvstore")
    def init_kvstore(directory: Path, store_name: str) -> None:
        del directory, store_name
        typer.echo("Local KVStore initialization was removed; configure and start SkerryKV instead.")
        raise typer.Exit(code=2)

    @app.command("init-system")
    def init_system(
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(
            kvstore_root,
            database_dsn,
            schema,
            initialize_schema=True,
        )
        result = {
            "build": build_info(),
            "database": {
                "schema": context.repository.schema if context.repository is not None else None,
                "initialized": context.repository is not None,
                "schema_status": (
                    context.repository.schema_status()
                    if context.repository is not None
                    else None
                ),
            },
            "kvstore": context.kvstore.status() if context.kvstore is not None else None,
        }
        typer.echo(json.dumps(json_ready(result), indent=2, sort_keys=True))

    @app.command("migrate-db")
    def migrate_db(
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        config = _config_from_options(None, database_dsn, schema)
        configure_core_logging(config)
        context = AppContext.from_config(config)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required for database migrations.")
        context.repository.initialize_schema()
        _echo_json(
            {
                "build": build_info(),
                "database": context.repository.schema_status(),
            }
        )

    @app.command("sync-model-labels")
    def sync_model_labels(
        project_id: Optional[str] = typer.Option(None, help="Repair one project UUID; otherwise examine all used models."),
    ) -> None:
        """Import complete sealed model labels for projects created before automatic registration."""
        from ..services.model_labels import sync_used_model_labels

        context = AppContext.from_config(CoreConfig.load())
        result = sync_used_model_labels(context, project_id=project_id)
        _echo_json(result)
        if result["errors"]:
            raise typer.Exit(code=1)

    @app.command("migrate-recipe-observations")
    def migrate_recipe_observations(
        project_id: Optional[str] = typer.Option(None, help="Limit indexing to one project UUID."),
        batch_size: int = typer.Option(100, "--batch-size", "--limit", min=1, max=10000, help="Jobs per bounded keyset page; all pages are examined."),
        cursor: Optional[str] = typer.Option(None, help="Resume from a previous batch's next_cursor."),
    ) -> None:
        """Index saved recipe products for Review without decoding or rewriting images."""
        from ..services.recipe_observation_projection import RecipeObservationProjectionService

        context = AppContext.from_config(CoreConfig.load())
        try:
            if context.repository is None:
                raise RuntimeError("A PostgresRepository is required for recipe indexing.")
            service = RecipeObservationProjectionService(context.repository)
            totals = {"examined_jobs": 0, "projected_jobs": 0, "completed_jobs": 0, "failed_jobs": 0}
            while True:
                report = service.backfill(project_id=project_id, limit=batch_size, cursor=cursor)
                _echo_json(report)
                for field in ("examined_jobs", "projected_jobs", "completed_jobs"):
                    totals[field] += report[field]
                totals["failed_jobs"] += len(report["failures"])
                following = report["next_cursor"]
                if following is None:
                    break
                if following == cursor:
                    raise RuntimeError("Recipe indexing cursor did not advance.")
                cursor = following
            _echo_json({"summary": totals})
            if totals["failed_jobs"]:
                raise typer.Exit(code=1)
        finally:
            context.close()

    @app.command("migrate-roi-storage")
    def migrate_roi_storage(
        project_id: Optional[str] = typer.Option(None, help="Limit migration to one project UUID."),
        batch_size: int = typer.Option(100, min=1),
    ) -> None:
        """Move legacy PostgreSQL ROI and mask payloads into hot SkerryKV storage."""
        context = AppContext.from_config(CoreConfig.load())
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required for ROI migration.")
        _echo_json(context.repository.migrate_roi_payloads_to_hot_storage(
            project_id=project_id, batch_size=batch_size,
        ))

    @app.command("preview-project-archive")
    def preview_project_archive_command(project_id: uuid.UUID, dependency_samples: int = typer.Option(20, min=0, max=100)) -> None:
        """Inventory a project's archive scope and declared external dependencies."""
        from ..storage.project_archive_inventory import build_project_archive_inventory

        context = AppContext.from_config(CoreConfig.load())
        try:
            _echo_json(build_project_archive_inventory(
                context.repository, project_id, dependency_sample_limit=dependency_samples,
            ))
        finally:
            context.close()

    @app.command("purge-project")
    def purge_project_command(
        project_id: uuid.UUID,
        confirm_project_key: str = typer.Option(..., help="Exact key of the inactive project to delete."),
        online: bool = typer.Option(False, "--online", help="Allow other projects to keep writing."),
        reason: str = typer.Option("Operator confirmed permanent project deletion", help="Operator reason for deleting without an archive."),
        batch_size: int = typer.Option(50_000, min=1, max=100_000),
        max_steps: Optional[int] = typer.Option(None, min=1, help="Pause after this many committed steps."),
        statement_timeout_ms: int = typer.Option(300_000, min=1, help="Time budget for a single SQL statement."),
    ) -> None:
        """Permanently remove an inactive project without requiring an archive."""
        from ..storage.project_purge import start_project_removal, step_project_removal

        config = CoreConfig.load()
        config.database.statement_timeout_ms = statement_timeout_ms
        context = AppContext.from_config(config)
        try:
            if context.repository is None:
                raise RuntimeError("A PostgreSQL repository is required for project deletion.")
            operation = start_project_removal(
                context.repository, project_id, expected_key=confirm_project_key,
                actor_id="operator-cli", reason=reason, online=online,
            )
            steps = 0
            while operation["status"] != "complete" and (max_steps is None or steps < max_steps):
                operation = step_project_removal(context.repository, project_id, batch_size=batch_size)
                steps += 1
            _echo_json(operation)
        finally:
            context.close()

    @app.command("detach-project")
    def detach_project_command(
        project_id: uuid.UUID,
        archive_id: uuid.UUID,
        confirm_project_key: str = typer.Option(..., help="Exact key of the archived project."),
        reason: str = typer.Option(..., help="Operator reason for local removal."),
        batch_size: int = typer.Option(50_000, min=1, max=100_000),
        max_steps: Optional[int] = typer.Option(None, min=1, help="Pause after this many committed steps."),
        statement_timeout_ms: int = typer.Option(300_000, min=1, help="Time budget for a single SQL statement."),
    ) -> None:
        """Remove local data while preserving a verified archive and its project identity."""
        from ..storage.project_purge import start_project_removal, step_project_removal

        config = CoreConfig.load()
        config.database.statement_timeout_ms = statement_timeout_ms
        context = AppContext.from_config(config)
        try:
            operation = start_project_removal(
                context.repository, project_id, expected_key=confirm_project_key,
                actor_id="operator-cli", reason=reason, archive_id=archive_id,
            )
            steps = 0
            while operation["status"] != "complete" and (max_steps is None or steps < max_steps):
                operation = step_project_removal(context.repository, project_id, batch_size=batch_size)
                steps += 1
            _echo_json(operation)
        finally:
            context.close()

    @app.command("project-removal-status")
    def project_removal_status_command(project_id: uuid.UUID) -> None:
        """Show the latest committed project removal progress."""
        from ..storage.project_purge import get_project_removal

        context = AppContext.from_config(CoreConfig.load())
        try:
            operation = get_project_removal(context.repository, project_id)
            if operation is None:
                raise typer.BadParameter("No removal operation exists for this project.", param_hint="project_id")
            _echo_json(operation)
        finally:
            context.close()

    @app.command("prepare-project-removal-indexes")
    def prepare_project_removal_indexes_command(
        constraint: list[str] = typer.Option([], "--constraint", help="Build an exact table.constraint from the inventory."),
        min_heap_mib: int = typer.Option(32, min=0),
    ) -> None:
        """List missing foreign-key lookup indexes or build selected ones concurrently."""
        from ..storage.project_removal_indexes import build_removal_indexes, inspect_removal_indexes

        context = AppContext.from_config(CoreConfig.load())
        try:
            if context.repository is None:
                raise RuntimeError("A PostgreSQL repository is required to prepare removal indexes.")
            if constraint:
                _echo_json({"built": build_removal_indexes(context.repository, constraint)})
            else:
                _echo_json({"candidates": inspect_removal_indexes(
                    context.repository, min_relation_bytes=min_heap_mib * 1024 * 1024,
                )})
        finally:
            context.close()

    @app.command("normalize-recipe-product-metadata")
    def normalize_recipe_product_metadata_command(
        project_id: Optional[uuid.UUID] = typer.Option(None, "--project-id"),
        batch_size: int = typer.Option(250, min=1, max=10_000),
        batches: int = typer.Option(1, min=1, help="Maximum number of committed backfill batches."),
    ) -> None:
        """Move identical ROI-pair metadata into the shared record."""
        from ..storage.processing_recipe_products import ProcessingRecipeProductRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            repository = ProcessingRecipeProductRepository(context.repository)
            pairs = products = 0
            for _ in range(batches):
                result = repository.normalize_pair_metadata(batch_size=batch_size, project_id=project_id)
                pairs += result["pairs"]
                products += result["products"]
                if not result["has_more"]:
                    break
            _echo_json({"pairs": pairs, "products": products, "has_more": result["has_more"]})
        finally:
            context.close()

    @app.command("compact-recipe-candidate-metadata")
    def compact_recipe_candidate_metadata_command(
        project_id: uuid.UUID,
        batch_size: int = typer.Option(250, min=1, max=10_000),
        max_batches: int = typer.Option(1, min=1),
        after: Optional[uuid.UUID] = typer.Option(None, help="Resume after the last scanned pair UUID."),
    ) -> None:
        """Factor exact historical candidate metadata from normalized recipe pairs."""
        from ..storage.processing_recipe_products import ProcessingRecipeProductRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            repository = ProcessingRecipeProductRepository(context.repository)
            for _ in range(max_batches):
                result = repository.compact_candidate_pair_metadata(project_id=project_id, batch_size=batch_size, after=after)
                _echo_json(result)
                if result["scanned"] < batch_size:
                    break
                after = uuid.UUID(result["next_key"])
        finally:
            context.close()

    @app.command("consolidate-recipe-product-indexes")
    def consolidate_recipe_product_indexes_command(
        drop_legacy_indexes: bool = typer.Option(False, "--drop-legacy-indexes"),
        lock_timeout_ms: int = typer.Option(2000, min=1),
    ) -> None:
        """Build the project-first unique index before retiring its predecessors."""
        from ..storage.processing_recipe_products import ProcessingRecipeProductRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            _echo_json(ProcessingRecipeProductRepository(context.repository).consolidate_indexes_concurrently(
                drop_legacy_indexes=drop_legacy_indexes, lock_timeout_ms=lock_timeout_ms,
            ))
        finally:
            context.close()

    @app.command("compact-recipe-observation-descriptors")
    def compact_recipe_observation_descriptors_command(
        project_id: uuid.UUID,
        batch_size: int = typer.Option(250, min=1, max=10000),
        max_batches: int = typer.Option(1, min=1),
    ) -> None:
        """Remove historical Review descriptors that match canonical products exactly."""
        from ..storage.recipe_observation_projection import RecipeObservationProjectionRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            projection = RecipeObservationProjectionRepository(context.repository)
            for _ in range(max_batches):
                result = projection.compact_projected_descriptor_metadata(batch_size=batch_size, project_id=project_id)
                _echo_json(result)
                if not result["has_more"]:
                    break
        finally:
            context.close()

    @app.command("compact-recipe-observation-metadata")
    def compact_recipe_observation_metadata_command(
        project_id: uuid.UUID,
        batch_size: int = typer.Option(250, min=1, max=10_000),
        max_batches: int = typer.Option(1, min=1),
        after: Optional[uuid.UUID] = typer.Option(None, help="Resume after the last scanned observation UUID."),
    ) -> None:
        """Remove exact copies of canonical recipe refinement metadata from Review rows."""
        from ..storage.recipe_observation_projection import RecipeObservationProjectionRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            repository = RecipeObservationProjectionRepository(context.repository)
            for _ in range(max_batches):
                result = repository.compact_projected_result_metadata(project_id=project_id, batch_size=batch_size, after=after)
                _echo_json(result)
                if not result["has_more"]:
                    break
                after = uuid.UUID(result["next_key"])
        finally:
            context.close()

    @app.command("compact-recipe-generation-inputs")
    def compact_recipe_generation_inputs_command(
        project_id: uuid.UUID,
        batch_size: int = typer.Option(250, min=1, max=10000),
        max_batches: int = typer.Option(1, min=1),
        after: Optional[uuid.UUID] = typer.Option(None, help="Resume after the last committed observation UUID."),
    ) -> None:
        """Retire exact recipe input copies after binding their immutable checkpoint products."""
        from ..storage.recipe_observation_projection import RecipeObservationProjectionRepository

        context = AppContext.from_config(CoreConfig.load())
        try:
            projection = RecipeObservationProjectionRepository(context.repository)
            for _ in range(max_batches):
                result = projection.compact_projected_inputs(project_id=project_id, batch_size=batch_size, after=after)
                _echo_json(result)
                if not result["compacted"]:
                    break
                after = uuid.UUID(result["next_key"])
        finally:
            context.close()

    @app.command("compact-project-ml-evidence")
    def compact_project_ml_evidence_command(
        project_id: uuid.UUID,
        apply: bool = typer.Option(False, "--apply", help="Compact historical evidence in committed batches."),
        batch_size: int = typer.Option(250, min=1, max=2000),
        max_batches: int = typer.Option(1, min=1),
    ) -> None:
        """Measure or compact historical classification evidence losslessly."""
        from dataclasses import asdict

        from ..storage.project_evidence_compaction import HistoricalClassificationEvidenceCompactor

        context = AppContext.from_config(CoreConfig.load())
        try:
            compactor = HistoricalClassificationEvidenceCompactor(context.repository)
            if not apply:
                _echo_json(asdict(compactor.estimate(project_id=str(project_id))))
                return
            for _ in range(max_batches):
                result = compactor.compact_batch(project_id=str(project_id), limit=batch_size)
                _echo_json(asdict(result))
                if not result.compacted_rows:
                    break
        finally:
            context.close()

    @app.command("release-project-archive-fence")
    def release_project_archive_fence_command(
        project_id: uuid.UUID,
        confirm_project_key: str = typer.Option(..., "--confirm-project-key"),
    ) -> None:
        """Release a project archive fence before local removal starts."""
        from ..storage.project_purge import release_project_archive_fence

        context = AppContext.from_config(CoreConfig.load())
        try:
            release_project_archive_fence(
                context.repository, project_id, expected_key=confirm_project_key,
            )
        finally:
            context.close()

    @app.command("export-project-snapshot")
    def export_project_snapshot_command(
        project_id: uuid.UUID,
        archive_id: Optional[uuid.UUID] = typer.Option(None, help="Assign a UUID to the new snapshot."),
        metadata_only: bool = typer.Option(False, help="Write the metadata and catalog without stored payloads."),
        freeze_project_key: Optional[str] = typer.Option(
            None, "--freeze-project-key", help="Fence this inactive project for verified local detach.",
        ),
    ) -> None:
        """Write a project snapshot and register its verified UUID catalog."""
        from ..services.project_archive_locations import register_project_snapshot
        from ..services.project_archive_snapshot import write_project_archive_snapshot
        from ..storage.project_purge import freeze_project_for_archive

        config = CoreConfig.load()
        if freeze_project_key is not None and (metadata_only or config.artifacts.project_archive_root is None):
            raise typer.BadParameter("A frozen export needs its payloads and an explicitly configured external archive root.")
        context = AppContext.from_config(config)
        try:
            fence = None
            if freeze_project_key is not None:
                fence = freeze_project_for_archive(
                    context.repository, project_id, expected_key=freeze_project_key,
                )
            result = write_project_archive_snapshot(
                context, project_id, archive_id=archive_id, include_payloads=not metadata_only,
                archive_fence_id=None if fence is None else fence["id"],
            )
            directory = Path(result["path"])
            try:
                registered = register_project_snapshot(context.repository, directory)
            except Exception:
                typer.echo(f"Snapshot published at {directory}. Its search registration failed.", err=True)
                raise
            manifest = result["manifest"]
            _echo_json({
                "archive_id": str(registered),
                "path": str(directory),
                "payload_count": manifest["payloads"]["object_count"],
                "unavailable_payload_count": manifest["payloads"]["unavailable_count"],
                "external_dependency_count": manifest["external_dependencies"]["reference_count"],
                "external_dependencies_complete": manifest["external_dependencies"].get("complete", False),
                "archive_fence_id": None if fence is None else fence["id"],
                "detach_eligible": manifest["detach_eligible"],
            })
        finally:
            context.close()

    @app.command("restore-project-snapshot")
    def restore_project_snapshot_command(
        directory: Path,
        target_config: Path = typer.Option(..., "--target-config", help="Isolated PostgreSQL and SkerryKV configuration."),
        authorize_detach: bool = typer.Option(False, "--authorize-detach", help="Record the isolated restore on the source instance."),
        verify_existing_target: bool = typer.Option(False, "--verify-existing-target", help="Verify a previously committed target restore."),
    ) -> None:
        """Restore a snapshot into a separate PostgreSQL database and SkerryKV store."""
        from ..services.project_archive_locations import record_project_archive_restore, register_project_snapshot
        from ..services.project_archive_restore import restore_project_archive_snapshot, verify_restored_project_archive
        from ..services.project_archive_verify import verify_project_snapshot_receipt
        from ..storage.blob_store import create_skerrykv_store
        from ..storage.postgres import PostgresRepository

        if authorize_detach and verify_existing_target:
            raise typer.BadParameter("Detach authorization requires a fresh isolated restore.")
        source_config = CoreConfig.load()
        destination_config = CoreConfig.load(target_config, use_env=False)
        endpoints = {
            source_config.hot_storage.endpoint, source_config.cold_storage.endpoint,
            *(storage.endpoint for storage in source_config.project_storage.values()),
        }
        target_store = create_skerrykv_store(destination_config.hot_storage)
        if target_store.endpoint in endpoints or destination_config.cold_storage.endpoint != target_store.endpoint:
            raise typer.BadParameter(
                "Configure one isolated target endpoint for both hot and cold payload roles.",
                param_hint="--target-config",
            )
        source = PostgresRepository(source_config)
        destination = PostgresRepository(destination_config)
        try:
            with source.connect() as connection:
                source_name = connection.execute("SELECT current_database() AS name").fetchone()["name"]
            with destination.connect() as connection:
                destination_name = connection.execute("SELECT current_database() AS name").fetchone()["name"]
            if source_name == destination_name:
                raise typer.BadParameter("Use a separate PostgreSQL database with a distinct name.", param_hint="--target-config")
            if authorize_detach:
                verification = verify_project_snapshot_receipt(directory)
                if source_config.artifacts.project_archive_root is None or verification.archive_fence_id is None:
                    raise typer.BadParameter("Detach requires a frozen snapshot at the external archive root.")
                register_project_snapshot(source, directory)
            if verify_existing_target:
                receipt = verify_restored_project_archive(destination, target_store, directory)
            else:
                destination.initialize_schema()
                receipt = restore_project_archive_snapshot(
                    destination, target_store, directory,
                    source_identity=source_name, target_identity=destination_name,
                )
            if authorize_detach:
                record_project_archive_restore(source, receipt)
            _echo_json({**receipt.as_dict(), "restored": True, "detach_authorized": authorize_detach})
        finally:
            destination.close()
            source.close()

    @app.command("write-archive-catalog")
    def write_archive_catalog_command(archive_id: uuid.UUID, inventory: Path, destination: Path) -> None:
        """Build a UUID sidecar from an archive's JSON Lines record inventory."""
        from ..storage.archive_catalog import write_sidecar

        if destination.exists():
            raise typer.BadParameter("Choose a new filename for the archive catalog.", param_hint="destination")

        def entries():
            with inventory.open(encoding="utf-8") as file:
                for number, line in enumerate(file, start=1):
                    try:
                        row = json.loads(line)
                        if not isinstance(row, dict) or set(row) != {"id", "kind"}:
                            raise ValueError("expected id and kind")
                        yield uuid.UUID(row["id"]), row["kind"]
                    except (ValueError, TypeError, AttributeError) as exc:
                        raise ValueError(f"Invalid archived record on inventory line {number}.") from exc

        path = write_sidecar(destination, archive_id, entries())
        _echo_json({"archive_id": str(archive_id), "catalog": str(path), "catalog_sha256": _sha256_file(path)})

    @app.command("register-project-archive")
    def register_project_archive_command(manifest: Path) -> None:
        """Verify a project archive location manifest and index its UUID catalog."""
        from ..services.project_archive_locations import register_archive_location

        context = AppContext.from_config(CoreConfig.load())
        try:
            archive_id = register_archive_location(context.repository, manifest)
            _echo_json({"archive_id": str(archive_id)})
        finally:
            context.close()

    @app.command("register-project-snapshot")
    def register_project_snapshot_command(directory: Path) -> None:
        """Verify a native directory snapshot and index its archive catalog."""
        from ..services.project_archive_locations import register_project_snapshot

        context = AppContext.from_config(CoreConfig.load())
        try:
            archive_id = register_project_snapshot(context.repository, directory)
            _echo_json({"archive_id": str(archive_id)})
        finally:
            context.close()

    @app.command("check-project-archive")
    def check_project_archive_command(archive_id: uuid.UUID) -> None:
        """Refresh the last known availability of registered archive copies."""
        from ..services.project_archive_locations import check_archive_locations

        context = AppContext.from_config(CoreConfig.load())
        try:
            _echo_json({"copies": check_archive_locations(context.repository, archive_id)})
        finally:
            context.close()

    @app.command("rebuild-archive-search")
    def rebuild_archive_search_command() -> None:
        """Rebuild instance-wide UUID search from retained archive catalogs."""
        from ..services.project_archive_locations import rebuild_archive_search

        context = AppContext.from_config(CoreConfig.load())
        try:
            rebuild_archive_search(context.repository)
        finally:
            context.close()

    @app.command("relocate-skerry-store")
    def relocate_skerry_store_command(
        source: Path,
        destination: Path,
        finalize: bool = typer.Option(False, help="Finalize with both SkerryKV instances stopped."),
        bandwidth_mib: Optional[int] = typer.Option(None, min=1, help="Copy bandwidth cap in MiB/s."),
    ) -> None:
        """Stage or finalize a copy of a whole SkerryKV store."""
        import subprocess

        from ..services.skerry_store_relocation import relocate_skerry_store

        try:
            status = relocate_skerry_store(
                source, destination, finalize=finalize, bandwidth_mib=bandwidth_mib,
            )
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
        _echo_json({"status": status})

    @app.command("migrate-project-storage")
    def migrate_project_storage_command(
        offline: bool = typer.Option(False, help="Confirm that Pelagia and other writers to these stores are stopped."),
        release_source: bool = typer.Option(False, help="After verification, delete migrated objects from Pelagia-exclusive shared stores and run SkerryKV GC."),
        source_root: Optional[list[Path]] = typer.Option(None, exists=True, file_okay=False, help="Shared local SkerryKV root whose sealed segments should be migrated together. Repeat for separate hot and cold stores."),
        batch_objects: int = typer.Option(256, min=1),
        batch_mib: int = typer.Option(64, min=1),
    ) -> None:
        """Move shared payloads into configured project stores with restartable batches."""
        from ..services.project_storage_migration import migrate_project_storage

        if not offline:
            raise typer.BadParameter("Stop Pelagia API, workers and other writers before passing --offline.")
        context = AppContext.from_config(CoreConfig.load())
        try:
            migrate_project_storage(
                context.repository, release_source=release_source,
                batch_objects=batch_objects, batch_bytes=batch_mib * 1024 * 1024, report=_echo_json,
                source_roots=source_root,
            )
        finally:
            context.close()

    @app.command("migrate-registry-assets")
    def migrate_registry_assets(
        project_id: Optional[str] = typer.Option(None, help="Limit migration to one project UUID."),
        batch_size: int = typer.Option(128, min=1),
    ) -> None:
        """Move Registry workspace images and masks into hot SkerryKV storage."""
        from ..services.registry_workspace import migrate_registry_assets_to_hot_storage

        context = AppContext.from_config(CoreConfig.load())
        try:
            if context.repository is None:
                raise RuntimeError("A PostgresRepository is required for Registry migration.")
            _echo_json(migrate_registry_assets_to_hot_storage(
                context.repository, project_id=project_id, batch_size=batch_size,
            ))
        finally:
            context.close()

    @app.command("bind-project-storage")
    def bind_project_storage_command(project_id: str) -> None:
        """Bind an empty project to its configured dedicated SkerryKV endpoint."""
        from ..services.project_storage_migration import bind_new_project_store

        context = AppContext.from_config(CoreConfig.load())
        try:
            bind_new_project_store(context.repository, project_id)
            _echo_json({"project_id": project_id, "status": "ready"})
        finally:
            context.close()

    @app.command("migrate-cold-storage")
    def migrate_cold_storage(
        project_id: str = typer.Option(..., help="Project UUID whose legacy objects will be copied."),
        legacy_root: Path = typer.Option(..., exists=True, file_okay=False, help="Legacy project KVStore root."),
        legacy_backend: str = typer.Option("kvstore2", help="Legacy backend: kvstore or kvstore2."),
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Copy one project's legacy frame objects to configured cold SkerryKV storage."""
        if legacy_backend not in {"kvstore", "kvstore2"}:
            raise typer.BadParameter("legacy_backend must be kvstore or kvstore2.")
        config = _config_from_options(None, database_dsn, schema)
        import psycopg

        from ..services.migrate_cold_storage import migrate_project
        from ..storage.kvstore import KVStore
        from ..storage.kvstore2 import KVStore2
        from ..storage.skerrykv import SkerryKVStore

        source = (KVStore2 if legacy_backend == "kvstore2" else KVStore)(legacy_root)
        if not source.initialized:
            raise RuntimeError(f"Legacy {legacy_backend} is not initialized: {legacy_root}")
        context = AppContext.from_config(config)
        try:
            destination = context.kvstore_for_project(project_id)
            if not isinstance(destination, SkerryKVStore):
                raise RuntimeError("The project must have a configured SkerryKV destination.")
            with psycopg.connect(config.database.dsn) as connection:
                result = migrate_project(
                    connection, config.database.schema_name, project_id, source, destination,
                    destination.endpoint,
                )
            _echo_json(result)
        finally:
            close_source = getattr(source, "close", None)
            if close_source is not None:
                close_source()
            context.close()

    @app.command("create-user")
    def create_user(
        username: str,
        password: Optional[str] = None,
        display_name: Optional[str] = None,
        admin: bool = False,
        inactive: bool = False,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema, initialize_schema=True)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to create users.")
        user = context.repository.create_user(
            username,
            password=password,
            display_name=display_name,
            is_admin=admin,
            is_active=not inactive,
        )
        _echo_json({"user": user})

    @app.command("create-project")
    def create_project(
        project_key: str,
        project_name: Optional[str] = None,
        description: Optional[str] = None,
        inactive: bool = False,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema, initialize_schema=True)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to create projects.")
        project = context.repository.create_project(
            project_key,
            project_name=project_name,
            description=description,
            is_active=not inactive,
        )
        _echo_json({"project": project, "storage": {"cold": "skerrykv", "hot": "skerrykv"}})

    @app.command("add-project-user")
    def add_project_user(
        username: str,
        project_key: str,
        role: str = "editor",
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema, initialize_schema=True)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to update project membership.")
        user = context.repository.get_user_by_username(username)
        if user is None:
            raise RuntimeError(f"User {username!r} was not found.")
        project = context.repository.get_project_by_key(project_key)
        if project is None:
            raise RuntimeError(f"Project {project_key!r} was not found.")
        membership = context.repository.add_project_member(str(user["id"]), str(project["id"]), role=role)
        _echo_json({"user": user, "project": project, "membership": membership})

    @app.command("list-projects")
    def list_projects(
        username: Optional[str] = None,
        all_projects: bool = False,
        limit: int = 100,
        offset: int = 0,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema, initialize_schema=True)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to list projects.")
        user = context.repository.get_user_by_username(username) if username else None
        if username and user is None:
            raise RuntimeError(f"User {username!r} was not found.")
        projects = (
            context.repository.list_user_projects(str(user["id"]))
            if user is not None and not all_projects
            else context.repository.list_projects(active_only=not all_projects, limit=limit, offset=offset)
        )
        _echo_json({"count": len(projects), "projects": projects})

    @app.command("create-dev-login")
    def create_dev_login(
        username: Optional[str] = None,
        password: Optional[str] = None,
        project_key: Optional[str] = None,
        project_name: Optional[str] = None,
        role: str = "admin",
        ttl_seconds: Optional[int] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema, initialize_schema=True)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to create a dev login.")
        auth_config = context.config.auth
        resolved_username = username or auth_config.bootstrap_admin_username or "dev-admin"
        resolved_password = password or auth_config.bootstrap_admin_password or "pelagia-dev"
        resolved_project_key = project_key or auth_config.dev_project_key
        user = context.repository.get_user_by_username(resolved_username)
        user_created = user is None
        if user is None:
            user = context.repository.create_user(
                resolved_username,
                password=resolved_password,
                display_name=auth_config.bootstrap_admin_display_name or "Pelagia Dev Admin",
                is_admin=True,
            )
        if resolved_project_key is None:
            _echo_json(
                {
                    "username": resolved_username,
                    "password": resolved_password if user_created else None,
                    "password_applied": user_created,
                    "project_creation_required": True,
                    "project": None,
                    "storage": {"cold": "skerrykv", "hot": "skerrykv"},
                    "membership": None,
                    "token": None,
                    "session": None,
                }
            )
            return
        project = context.repository.get_project_by_key(resolved_project_key)
        if project is None:
            project = context.repository.create_project(
                resolved_project_key,
                project_name=project_name or resolved_project_key.title(),
            )
        membership = context.repository.add_project_member(str(user["id"]), str(project["id"]), role=role)
        session = context.repository.create_session(
            str(user["id"]),
            str(project["id"]),
            ttl_seconds=ttl_seconds or auth_config.session_ttl_seconds,
            metadata={"cli_command": "create-dev-login"},
        )
        _echo_json(
            {
                "username": resolved_username,
                "password": resolved_password if user_created else None,
                "password_applied": user_created,
                "project": project,
                "storage": {"cold": "skerrykv", "hot": "skerrykv"},
                "membership": membership,
                "token": session["token"],
                "session": session,
            }
        )

    @app.command("check-system")
    def check_system(
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema)
        database_status = (
            context.repository.schema_status()
            if context.repository is not None
            else {"ready": False, "missing_tables": ["repository"]}
        )
        projects = _list_all_projects(context.repository, active_only=True) if context.repository is not None else []
        project_stores = []
        for project in projects:
            store = context.kvstore_for_project(str(project["id"]), initialize=False)
            project_stores.append(
                {
                    "project_id": project["id"],
                    "project_key": project.get("project_key"),
                    "initialized": bool(store is not None and store.initialized),
                }
            )
        cold_status = {
            "required": bool(projects),
            "initialized": all(store["initialized"] for store in project_stores),
            "project_count": len(projects),
            "stores": project_stores,
        }
        hot_status = {
            "configured": context.hot_storage is not None,
            "initialized": bool(context.hot_storage is not None and context.hot_storage.initialized),
        }
        ready = bool(database_status.get("ready")) and bool(cold_status.get("initialized")) and bool(hot_status["initialized"])
        result = {
            "build": build_info(),
            "ready": ready,
            "database": database_status,
            "storage": {"cold": cold_status, "hot": hot_status},
        }
        typer.echo(json.dumps(json_ready(result), indent=2, sort_keys=True))
        if not ready:
            raise typer.Exit(code=1)

    @app.command("list_asset_ids")
    def list_asset_ids(
        run_id: Optional[str] = None,
        collection: Optional[str] = None,
        kind: Optional[str] = None,
        filename: Optional[str] = None,
        limit: int = 100,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        repository = _repository_from_options(kvstore_root, database_dsn, schema)
        assets = repository.list_assets(
            run_id=run_id,
            collection=collection,
            kind=kind,
            filename=filename,
            limit=limit,
        )
        _echo_json(
            {
                "count": len(assets),
                "asset_ids": [asset["id"] for asset in assets],
                "assets": assets,
            }
        )

    @app.command("list_frame_ids")
    def list_frame_ids(
        asset_id: str,
        start_frame: Optional[int] = None,
        end_frame: Optional[int] = None,
        limit: Optional[int] = 100,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        repository = _repository_from_options(kvstore_root, database_dsn, schema)
        frames = repository.list_frames(
            asset_id,
            start_frame=start_frame,
            end_frame=end_frame,
            limit=limit,
        )
        _echo_json(
            {
                "asset_id": asset_id,
                "count": len(frames),
                "frame_ids": [frame["id"] for frame in frames],
                "frames": frames,
            }
        )

    @app.command("import-telemetry")
    def import_telemetry(
        path: Path,
        run_id: str,
        mapping: Path = typer.Option(..., help="JSON CSV mapping; see docs/telemetry.md."),
        project_key: Optional[str] = typer.Option(
            None, help="Project key; defaults to the configured development project."
        ),
        collections: Optional[str] = typer.Option(
            None, help="Comma-separated collection labels assigned to the source asset."
        ),
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Import a delimited telemetry source using a versioned JSON mapping."""
        from ..services.telemetry import TelemetryColumn, TelemetryCsvSpec, TelemetryIngestionService

        config = _read_json_object(mapping, option_name="--mapping")
        streams = config.pop("streams", None)
        if not isinstance(streams, list):
            raise typer.BadParameter("Mapping must contain a 'streams' array.", param_hint="--mapping")
        try:
            spec = TelemetryCsvSpec(
                streams=[TelemetryColumn(**stream) for stream in streams],
                **config,
            )
        except (TypeError, ValueError) as exc:
            raise typer.BadParameter(f"Invalid telemetry mapping: {exc}", param_hint="--mapping") from exc

        context = _context_from_options(kvstore_root, database_dsn, schema)
        try:
            project_id = _project_id_from_key(context, project_key)
            result = TelemetryIngestionService(
                context.repository, context.kvstore_for_project(project_id),
            ).import_csv(
                path,
                project_id=project_id,
                run_id=run_id,
                spec=spec,
                collections=_split_csv(collections),
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        finally:
            context.close()
        _echo_json(result)

    @app.command("lookup-telemetry")
    def lookup_telemetry(
        run_id: str,
        observed_at: str = typer.Option(..., help="ISO 8601 timestamp; use an explicit UTC offset."),
        parameters: Optional[str] = typer.Option(
            None, help="Comma-separated parameter keys; defaults to all selected streams."
        ),
        project_key: Optional[str] = typer.Option(
            None, help="Project key; defaults to the configured development project."
        ),
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Resolve telemetry values for one instant using each stream's QC and gap rules."""
        from ..services.telemetry import TelemetryResolver, normalize_observed_at

        try:
            iso_value = observed_at.strip()
            if iso_value.endswith("Z"):
                iso_value = f"{iso_value[:-1]}+00:00"
            parsed = datetime.fromisoformat(iso_value)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("timestamp must include a UTC offset")
            target = normalize_observed_at(parsed)
        except (TypeError, ValueError, OverflowError) as exc:
            raise typer.BadParameter(f"Invalid timestamp: {exc}", param_hint="--observed-at") from exc

        context = _context_from_options(kvstore_root, database_dsn, schema)
        try:
            project_id = _project_id_from_key(context, project_key)
            result = TelemetryResolver(context.repository).at(
                project_id=project_id,
                run_id=run_id,
                observed_at=target,
                parameters=_split_csv(parameters) or None,
            )
        finally:
            context.close()
        _echo_json(result)

    @app.command("export-oracle-assay-fixture")
    def export_oracle_assay_fixture(
        checkpoint_id: list[str] = typer.Option(
            ..., help="Frozen recipe checkpoint containing representative ROIs. Repeat to sample multiple frames."
        ),
        model_ref: str = typer.Option(..., help="Sealed Oracle classification artifact ID."),
        output: Path = typer.Option(..., help="Destination V2 NPZ request file."),
        items: int = typer.Option(1024, min=1, max=1024, help="Distinct representative ROIs to include."),
        project_key: Optional[str] = typer.Option(
            None, help="Project key; defaults to the configured development project."
        ),
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Export actual Pelagia-prepared ROI inputs for ``oracle-inference-assay``.

        The command is read-only with respect to Pelagia's database and Oracle
        Builder.  It does not create an inference run or submit a prediction.
        """
        from oracle_data_contracts.inference_v2 import (
            V2InferenceRequest, V2ResponseOptions, encode_v2_inference_request,
        )
        from ..processing.oracle_client import OracleInferenceItem
        from ..services.explorer_oracle_evidence import ExplorerOracleEvidenceService
        from ..services.preset_ml_evidence import PresetMlEvidenceService
        from ..services.scientific_array_io import StoredArray, read_arrays

        context = _context_from_options(kvstore_root, database_dsn, schema)
        service = PresetMlEvidenceService(context)
        try:
            project_id = _project_id_from_key(context, project_key)
            client, _owned = service._client()
            detail = client.get_model(model_ref)
            model = ExplorerOracleEvidenceService._validated_model(detail, model_ref)
            checkpoint_ids = list(dict.fromkeys(checkpoint_id))
            request_id = str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"pelagia:oracle-assay:{project_id}:{','.join(checkpoint_ids)}:{model['fingerprint_sha256']}:{items}",
            ))
            prepared = []
            for checkpoint in checkpoint_ids:
                observations = service.storage.observations(
                    project_id=project_id, checkpoint_id=checkpoint,
                )[:items - len(prepared)]
                descriptors = [StoredArray.from_dict(service._descriptor(row)) for row in observations]
                images = read_arrays(service._store(), descriptors, trusted_metadata=True)
                for observation, descriptor, image in zip(observations, descriptors, images, strict=True):
                    inputs, metadata = service._classification_inputs(model, project_id, observation, image)
                    prepared.append(OracleInferenceItem(
                        "versioned_refined_roi", str(observation["id"]), inputs,
                        {
                            "project_id": project_id,
                            "recipe_checkpoint_id": checkpoint,
                            "recipe_product_sha256": descriptor.sha256,
                            "classification_input": metadata,
                            **{key: metadata[key] for key in ("feature_values", "feature_provenance") if key in metadata},
                        },
                        item_id=str(uuid.uuid5(
                            uuid.NAMESPACE_URL,
                            f"pelagia:oracle-assay-item:{request_id}:{observation['id']}",
                        )),
                    ))
                if len(prepared) == items:
                    break
            if not prepared:
                raise typer.BadParameter("checkpoints have no ROIs", param_hint="--checkpoint-id")
            wire_items = client.prepare_items(prepared, request_id=request_id)
            request = V2InferenceRequest(
                request_id, "classification", wire_items,
                V2ResponseOptions(outputs=frozenset(model["default_outputs"])),
            )
            destination = output.expanduser().resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
            encoded = encode_v2_inference_request(request)
            destination.write_bytes(encoded)
            _echo_json({
                "path": str(destination), "bytes": len(encoded), "items": len(wire_items),
                "artifact_id": model["artifact_id"], "fingerprint_sha256": model["fingerprint_sha256"],
                "request_id": request_id, "checkpoint_ids": checkpoint_ids,
            })
        finally:
            service.close()
            context.close()

    @app.command("list_jobs")
    def list_jobs(
        state: str = "all",
        run_id: Optional[str] = None,
        asset_id: Optional[str] = None,
        status: Optional[str] = None,
        stage: Optional[str] = None,
        worker_id: Optional[str] = None,
        limit: int = 100,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        repository = _repository_from_options(kvstore_root, database_dsn, schema)
        if status:
            statuses: list[str | None] = [JobStatus(status).value]
        else:
            normalized_state = state.strip().lower()
            if normalized_state == "all":
                statuses = [None]
            elif normalized_state == "active":
                statuses = [JobStatus.QUEUED.value, JobStatus.LEASED.value, JobStatus.WORKING.value, JobStatus.PAUSED.value]
            elif normalized_state == "inactive":
                statuses = [
                    JobStatus.SUCCEEDED.value,
                    JobStatus.FAILED.value,
                    JobStatus.CANCELLED.value,
                    JobStatus.DEAD_LETTERED.value,
                ]
            else:
                raise RuntimeError("--state must be one of: active, inactive, all.")

        selected_stage = None if stage is None else PipelineStage(stage).value
        jobs: list[dict] = []
        for selected_status in statuses:
            jobs.extend(
                repository.list_jobs(
                    run_id=run_id,
                    asset_id=asset_id,
                    status=selected_status,
                    stage=selected_stage,
                    worker_id=worker_id,
                    limit=limit,
                )
            )
        jobs = _sorted_jobs(jobs, limit)
        _echo_json(
            {
                "count": len(jobs),
                "job_ids": [job["id"] for job in jobs],
                "jobs": jobs,
            }
        )

    @app.command("extract_frames")
    def extract_frames(
        input_path: Path,
        n_tile: Optional[int] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        run_id: Optional[str] = None,
        asset_id: Optional[str] = None,
        run_key: Optional[str] = None,
        instrument: str = "cli",
        collections: Optional[str] = None,
        project_key: Optional[str] = None,
        adaptive_background_subtraction: Optional[bool] = None,
        adaptive_background_period: Optional[int] = None,
        apply_mask: Optional[bool] = None,
        mask_path: Optional[str] = None,
    ) -> None:
        _, result = _extract_frames_common(
            input_path,
            n_tile,
            kvstore_root,
            database_dsn,
            schema,
            run_id,
            asset_id,
            run_key,
            instrument,
            collections,
            adaptive_background_subtraction,
            adaptive_background_period,
            apply_mask,
            mask_path,
            project_key,
        )
        typer.echo(json.dumps(json_ready(result), indent=2, sort_keys=True))

    @app.command("preprocess")
    def preprocess(
        asset_id: Optional[str] = None,
        run_id: Optional[str] = None,
        frame_ids: Optional[str] = None,
        start_frame: Optional[int] = None,
        end_frame: Optional[int] = None,
        limit: Optional[int] = None,
        min_field_value: Optional[float] = None,
        max_field_value: Optional[float] = None,
        apply_mask: Optional[bool] = None,
        crop_enabled: Optional[bool] = None,
        crop_x: Optional[int] = None,
        crop_y: Optional[int] = None,
        crop_w: Optional[int] = None,
        crop_h: Optional[int] = None,
        encoding: Optional[str] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        project_key: Optional[str] = None,
    ) -> None:
        from ..workers.handlers import preprocess_frames_handler

        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to run preprocessing.")
        project_id = _project_id_from_key(context, project_key)

        payload = _preprocess_payload(
            frame_ids,
            start_frame,
            end_frame,
            limit,
            min_field_value,
            max_field_value,
            apply_mask,
            crop_enabled,
            crop_x,
            crop_y,
            crop_w,
            crop_h,
            encoding,
            context.config.processing,
        )
        resolved_run_id, resolved_asset_id = _resolve_segment_target(
            context.repository,
            run_id,
            asset_id,
            payload,
            project_id=project_id,
        )
        project_context = context.for_project(project_id)
        result = preprocess_frames_handler(
            {
                "id": "cli-preprocess",
                "project_id": project_id,
                "stage": PipelineStage.PREPROCESS_FRAMES.value,
                "run_id": resolved_run_id,
                "asset_id": resolved_asset_id,
                "payload": payload,
            },
            project_context,
        )
        _echo_json(result)

    @app.command("queue_preprocess")
    def queue_preprocess(
        asset_id: Optional[str] = None,
        run_id: Optional[str] = None,
        frame_ids: Optional[str] = None,
        start_frame: Optional[int] = None,
        end_frame: Optional[int] = None,
        limit: Optional[int] = None,
        min_field_value: Optional[float] = None,
        max_field_value: Optional[float] = None,
        apply_mask: Optional[bool] = None,
        crop_enabled: Optional[bool] = None,
        crop_x: Optional[int] = None,
        crop_y: Optional[int] = None,
        crop_w: Optional[int] = None,
        crop_h: Optional[int] = None,
        encoding: Optional[str] = None,
        priority: Optional[int] = None,
        depends_on: Optional[str] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        project_key: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to queue preprocessing.")
        project_id = _project_id_from_key(context, project_key)

        payload = _preprocess_payload(
            frame_ids,
            start_frame,
            end_frame,
            limit,
            min_field_value,
            max_field_value,
            apply_mask,
            crop_enabled,
            crop_x,
            crop_y,
            crop_w,
            crop_h,
            encoding,
            context.config.processing,
        )
        resolved_run_id, resolved_asset_id = _resolve_segment_target(
            context.repository,
            run_id,
            asset_id,
            payload,
            project_id=project_id,
        )
        payload = PreprocessFramesCommand.from_payload(payload).to_payload()
        job = PipelineService(context).queue(
            PipelineStage.PREPROCESS_FRAMES,
            project_id=project_id,
            run_id=resolved_run_id,
            asset_id=resolved_asset_id,
            priority=priority,
            payload=payload,
            depends_on=_split_csv(depends_on),
            summary=f"preprocess queued for asset {resolved_asset_id}",
        )
        _echo_json({"job": job})

    @app.command("segment")
    def segment(
        asset_id: Optional[str] = None,
        run_id: Optional[str] = None,
        frame_ids: Optional[str] = None,
        start_frame: Optional[int] = None,
        end_frame: Optional[int] = None,
        limit: Optional[int] = None,
        threshold: Optional[float] = None,
        frame_payload_kind: Optional[str] = None,
        apply_preprocessing: Optional[bool] = None,
        min_field_value: Optional[float] = None,
        max_field_value: Optional[float] = None,
        apply_mask: Optional[bool] = None,
        crop_enabled: Optional[bool] = None,
        crop_x: Optional[int] = None,
        crop_y: Optional[int] = None,
        crop_w: Optional[int] = None,
        crop_h: Optional[int] = None,
        min_perimeter: Optional[float] = None,
        max_perimeter: Optional[float] = None,
        padding: Optional[int] = None,
        roi_encoding: Optional[str] = None,
        zstd_min_bytes: Optional[int] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        project_key: Optional[str] = None,
    ) -> None:
        from ..workers.handlers import roi_detection_handler

        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to run segmentation.")
        project_id = _project_id_from_key(context, project_key)

        payload = _segment_payload(
            frame_ids,
            start_frame,
            end_frame,
            limit,
            threshold,
            frame_payload_kind,
            apply_preprocessing,
            min_field_value,
            max_field_value,
            apply_mask,
            crop_enabled,
            crop_x,
            crop_y,
            crop_w,
            crop_h,
            min_perimeter,
            max_perimeter,
            padding,
            roi_encoding,
            zstd_min_bytes,
            context.config.processing,
        )
        resolved_run_id, resolved_asset_id = _resolve_segment_target(
            context.repository,
            run_id,
            asset_id,
            payload,
            project_id=project_id,
        )
        project_context = context.for_project(project_id)
        result = roi_detection_handler(
            {
                "id": "cli-segment",
                "project_id": project_id,
                "stage": PipelineStage.SEGMENT.value,
                "run_id": resolved_run_id,
                "asset_id": resolved_asset_id,
                "payload": payload,
            },
            project_context,
        )
        _echo_json(result)

    @app.command("queue_segment")
    def queue_segment(
        asset_id: Optional[str] = None,
        run_id: Optional[str] = None,
        frame_ids: Optional[str] = None,
        start_frame: Optional[int] = None,
        end_frame: Optional[int] = None,
        limit: Optional[int] = None,
        threshold: Optional[float] = None,
        frame_payload_kind: Optional[str] = None,
        apply_preprocessing: Optional[bool] = None,
        min_field_value: Optional[float] = None,
        max_field_value: Optional[float] = None,
        apply_mask: Optional[bool] = None,
        crop_enabled: Optional[bool] = None,
        crop_x: Optional[int] = None,
        crop_y: Optional[int] = None,
        crop_w: Optional[int] = None,
        crop_h: Optional[int] = None,
        min_perimeter: Optional[float] = None,
        max_perimeter: Optional[float] = None,
        padding: Optional[int] = None,
        roi_encoding: Optional[str] = None,
        zstd_min_bytes: Optional[int] = None,
        priority: Optional[int] = None,
        depends_on: Optional[str] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        project_key: Optional[str] = None,
    ) -> None:
        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to queue segmentation.")
        project_id = _project_id_from_key(context, project_key)

        payload = _segment_payload(
            frame_ids,
            start_frame,
            end_frame,
            limit,
            threshold,
            frame_payload_kind,
            apply_preprocessing,
            min_field_value,
            max_field_value,
            apply_mask,
            crop_enabled,
            crop_x,
            crop_y,
            crop_w,
            crop_h,
            min_perimeter,
            max_perimeter,
            padding,
            roi_encoding,
            zstd_min_bytes,
            context.config.processing,
        )
        resolved_run_id, resolved_asset_id = _resolve_segment_target(
            context.repository,
            run_id,
            asset_id,
            payload,
            project_id=project_id,
        )
        payload = SegmentFramesCommand.from_payload(payload).to_payload()
        job = PipelineService(context).queue(
            PipelineStage.SEGMENT,
            project_id=project_id,
            run_id=resolved_run_id,
            asset_id=resolved_asset_id,
            priority=priority,
            payload=payload,
            depends_on=_split_csv(depends_on),
            summary=f"segment queued for asset {resolved_asset_id}",
        )
        _echo_json({"job": job})

    @app.command("queue_extract_frames")
    def queue_extract_frames(
        input_path: Path,
        n_tile: Optional[int] = None,
        enqueue_segment: bool = False,
        roi_padding: Optional[int] = None,
        roi_encoding: Optional[str] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        run_id: Optional[str] = None,
        asset_id: Optional[str] = None,
        run_key: Optional[str] = None,
        instrument: str = "cli",
        collections: Optional[str] = None,
        project_key: Optional[str] = None,
        adaptive_background_subtraction: Optional[bool] = None,
        adaptive_background_period: Optional[int] = None,
        apply_mask: Optional[bool] = None,
        mask_path: Optional[str] = None,
        compute_checksum: bool = False,
    ) -> None:
        from ..processing.ingest import is_interchange_dataset

        resolved = input_path.expanduser().resolve()
        is_interchange = is_interchange_dataset(resolved)
        context = _context_from_options(kvstore_root, database_dsn, schema)
        preprocessing_defaults = context.config.processing.preprocessing
        roi_recording_defaults = context.config.processing.roi_recording
        resolved_n_tile = _require_full_frame_ingest(n_tile)
        resolved_adaptive_background_subtraction = (
            preprocessing_defaults.adaptive_background_subtraction
            if adaptive_background_subtraction is None
            else adaptive_background_subtraction
        )
        resolved_adaptive_background_period = (
            preprocessing_defaults.adaptive_background_period
            if adaptive_background_period is None
            else adaptive_background_period
        )
        resolved_apply_mask = preprocessing_defaults.apply_mask if apply_mask is None else apply_mask
        resolved_mask_path = preprocessing_defaults.mask_path if mask_path is None else mask_path
        resolved_roi_padding = (
            roi_recording_defaults.padding if roi_padding is None else roi_padding
        )
        resolved_roi_encoding = roi_encoding
        resolved_run_id, resolved_asset_id, resolved_run_key, normalized_collections = _register_video(
            context,
            resolved,
            run_id,
            asset_id,
            run_key,
            instrument,
            collections,
            cli_command="queue_extract_frames",
            project_key=project_key,
            compute_checksum=compute_checksum,
        )
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to queue frame extraction.")
        project_id = _project_id_from_key(context, project_key)
        payload = ExtractFramesCommand.from_payload({
                "source_path": str(resolved),
                "kind": (
                    AssetKind.INTERCHANGE.value
                    if is_interchange
                    else AssetKind.IMAGE_SEQUENCE.value if resolved.is_dir() else AssetKind.VIDEO.value
                ),
                "n_tile": resolved_n_tile,
                "adaptive_background_subtraction": resolved_adaptive_background_subtraction,
                "adaptive_background_period": resolved_adaptive_background_period,
                "apply_mask": resolved_apply_mask,
                "mask_path": resolved_mask_path,
                "enqueue_segment": enqueue_segment,
                "padding": resolved_roi_padding,
                "roi_encoding": resolved_roi_encoding,
                "small_roi_encoding": roi_recording_defaults.small_roi_encoding,
                "large_roi_encoding": roi_recording_defaults.large_roi_encoding,
                "large_roi_min_pixels": roi_recording_defaults.large_roi_min_pixels,
                "roi_quality": roi_recording_defaults.roi_quality,
                "mask_encoding": roi_recording_defaults.mask_encoding,
                "collections": normalized_collections,
                "checksum_status": (
                    "checksum_catalog"
                    if is_interchange
                    else "computed" if compute_checksum else "deferred"
                ),
                "generate_backgrounds": False if is_interchange else None,
                "generate_flatfield_profiles": False if is_interchange else None,
            }).to_payload()
        shard_payloads = _interchange_shard_payloads(resolved, payload) if is_interchange else [payload]
        jobs = [
            PipelineService(context).queue(
                PipelineStage.EXTRACT_FRAMES,
                project_id=project_id,
                run_id=resolved_run_id,
                asset_id=resolved_asset_id,
                payload=shard_payload,
                summary=f"extract_frames queued for {resolved.name}"
                + (f" shard {shard_payload['interchange_shard_uuid']}" if "interchange_shard_uuid" in shard_payload else ""),
            )
            for shard_payload in shard_payloads
        ]
        result = {
            "run_id": resolved_run_id,
            "asset_id": resolved_asset_id,
            "run_key": resolved_run_key,
            "job_id": jobs[0]["id"],
            "job_ids": [job["id"] for job in jobs],
            "queue_stage": PipelineStage.EXTRACT_FRAMES.value,
            "source_path": str(resolved),
            "collections": normalized_collections,
        }
        typer.echo(json.dumps(json_ready(result), indent=2, sort_keys=True))

    @app.command("queue_ingest")
    def queue_ingest(
        input_path: Path,
        recursive: bool = True,
        n_tile: Optional[int] = None,
        enqueue_segment: bool = False,
        roi_padding: Optional[int] = None,
        roi_encoding: Optional[str] = None,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        instrument: str = "cli",
        collections: Optional[str] = None,
        project_key: Optional[str] = None,
        adaptive_background_subtraction: Optional[bool] = None,
        adaptive_background_period: Optional[int] = None,
        apply_mask: Optional[bool] = None,
        mask_path: Optional[str] = None,
        compute_checksum: bool = False,
    ) -> None:
        from ..processing.ingest import discover_ingest_sources

        resolved = input_path.expanduser().resolve()
        sources = discover_ingest_sources(resolved, recursive=recursive)
        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to queue ingestion.")
        project_id = _project_id_from_key(context, project_key)

        preprocessing_defaults = context.config.processing.preprocessing
        roi_recording_defaults = context.config.processing.roi_recording
        resolved_n_tile = _require_full_frame_ingest(n_tile)
        resolved_adaptive_background_subtraction = (
            preprocessing_defaults.adaptive_background_subtraction
            if adaptive_background_subtraction is None
            else adaptive_background_subtraction
        )
        resolved_adaptive_background_period = (
            preprocessing_defaults.adaptive_background_period
            if adaptive_background_period is None
            else adaptive_background_period
        )
        resolved_apply_mask = preprocessing_defaults.apply_mask if apply_mask is None else apply_mask
        resolved_mask_path = preprocessing_defaults.mask_path if mask_path is None else mask_path
        resolved_roi_padding = (
            roi_recording_defaults.padding if roi_padding is None else roi_padding
        )
        resolved_roi_encoding = roi_encoding
        queued = []
        for source in sources:
            source_path = source.path
            resolved_run_id, resolved_asset_id, resolved_run_key, source_collections = _register_video(
                context,
                source_path,
                None,
                None,
                None,
                instrument,
                collections,
                cli_command="queue_ingest",
                project_key=project_key,
                compute_checksum=compute_checksum,
            )
            payload = ExtractFramesCommand.from_payload({
                    "source_path": str(source_path),
                    "kind": source.kind,
                    "recursive": source.recursive,
                    "n_tile": resolved_n_tile,
                    "adaptive_background_subtraction": resolved_adaptive_background_subtraction,
                    "adaptive_background_period": resolved_adaptive_background_period,
                    "apply_mask": resolved_apply_mask,
                    "mask_path": resolved_mask_path,
                    "enqueue_segment": enqueue_segment,
                    "padding": resolved_roi_padding,
                    "roi_encoding": resolved_roi_encoding,
                    "small_roi_encoding": roi_recording_defaults.small_roi_encoding,
                    "large_roi_encoding": roi_recording_defaults.large_roi_encoding,
                    "large_roi_min_pixels": roi_recording_defaults.large_roi_min_pixels,
                    "roi_quality": roi_recording_defaults.roi_quality,
                    "mask_encoding": roi_recording_defaults.mask_encoding,
                    "collections": source_collections,
                    "checksum_status": (
                        "checksum_catalog"
                        if source.kind == AssetKind.INTERCHANGE.value
                        else "computed" if compute_checksum else "deferred"
                    ),
                    "generate_backgrounds": False if source.kind == AssetKind.INTERCHANGE.value else None,
                    "generate_flatfield_profiles": False if source.kind == AssetKind.INTERCHANGE.value else None,
                }).to_payload()
            shard_payloads = (
                _interchange_shard_payloads(source_path, payload)
                if source.kind == AssetKind.INTERCHANGE.value else [payload]
            )
            for shard_payload in shard_payloads:
                job = PipelineService(context).queue(
                    PipelineStage.EXTRACT_FRAMES,
                    project_id=project_id,
                    run_id=resolved_run_id,
                    asset_id=resolved_asset_id,
                    payload=shard_payload,
                    summary=f"extract_frames queued for {source_path.name}"
                    + (f" shard {shard_payload['interchange_shard_uuid']}" if "interchange_shard_uuid" in shard_payload else ""),
                )
                queued.append(
                    {
                        "run_id": resolved_run_id,
                        "asset_id": resolved_asset_id,
                        "run_key": resolved_run_key,
                        "job_id": job["id"],
                        "queue_stage": PipelineStage.EXTRACT_FRAMES.value,
                        "source_path": str(source_path),
                        "kind": source.kind,
                        "collections": source_collections,
                        **({"interchange_shard_uuid": shard_payload["interchange_shard_uuid"]}
                           if "interchange_shard_uuid" in shard_payload else {}),
                    }
                )

        _echo_json(
            {
                "source_path": str(resolved),
                "recursive": recursive,
                "source_count": len(sources),
                "queued_count": len(queued),
                "queued": queued,
            }
        )

    @app.command("reset")
    def reset(
        delete: bool = False,
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        if not delete:
            typer.echo("Refusing to reset Pelagia storage without --delete.")
            raise typer.Exit(code=2)

        context = _context_from_options(kvstore_root, database_dsn, schema)
        if context.repository is None:
            raise RuntimeError("Reset requires a PostgresRepository.")
        database_result = context.repository.purge_all(
            exact_counts=False,
            preserve_migrations=False,
        )
        context.repository.initialize_schema(statement_timeout_ms=0)
        database_result["schema_initialized"] = True
        typer.echo(
            json.dumps(
                json_ready(
                    {
                        "deleted": True,
                        "database": database_result,
                        "storage": {
                            "cold": "SkerryKV objects are immutable and were not deleted.",
                            "hot": "SkerryKV objects are immutable and were not deleted.",
                        },
                    }
                ),
                indent=2,
                sort_keys=True,
            )
        )

    @app.command("cleanup-logs")
    def cleanup_logs(
        dry_run: bool = True,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Inspect or maintain rotated JSONL output without connecting to PostgreSQL."""
        from ..storage.output import OutputStore

        config = _config_from_options(None, database_dsn, schema)
        result = OutputStore(config.logging).prune(dry_run=dry_run)
        typer.echo(json.dumps(result, sort_keys=True))

    @app.command("worker_run_once")
    def worker_run_once(
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        worker_id: Optional[str] = None,
        stages: Optional[str] = None,
    ) -> None:
        from ..workers import Worker, default_handler_registry, worker_runtime_profile

        context = _context_from_options(kvstore_root, database_dsn, schema)
        selected_stages = None
        if stages:
            selected_stages = [
                PipelineStage(stage.strip())
                for stage in stages.split(",")
                if stage.strip()
            ]
        worker_runtime_profile(selected_stages)
        handlers = default_handler_registry()
        if worker_id:
            worker = Worker(context=context, handlers=handlers, worker_id=worker_id)
        else:
            worker = Worker(context=context, handlers=handlers)
        claimed = worker.run_once(stages=selected_stages)
        typer.echo(json.dumps({"worker_id": worker.worker_id, "claimed": claimed}, sort_keys=True))

    @app.command("worker_run")
    def worker_run(
        kvstore_root: Optional[Path] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        worker_id: Optional[str] = None,
        stages: Optional[str] = None,
        idle_sleep_seconds: float = 2.0,
        requeue_interval_seconds: float = 30.0,
    ) -> None:
        from ..workers import Worker, default_handler_registry, worker_runtime_profile

        context = _context_from_options(kvstore_root, database_dsn, schema)
        selected_stages = None
        if stages:
            selected_stages = [
                PipelineStage(stage.strip())
                for stage in stages.split(",")
                if stage.strip()
            ]
        worker_runtime_profile(selected_stages)
        handlers = default_handler_registry()
        if worker_id:
            worker = Worker(context=context, handlers=handlers, worker_id=worker_id)
        else:
            worker = Worker(context=context, handlers=handlers)

        stop_event = threading.Event()

        def stop_worker(signum, _frame):
            typer.echo(f"Worker {worker.worker_id} received signal {signum}; stopping after current job.")
            stop_event.set()

        signal.signal(signal.SIGINT, stop_worker)
        signal.signal(signal.SIGTERM, stop_worker)

        typer.echo(json.dumps({"worker_id": worker.worker_id, "status": "starting"}, sort_keys=True))
        try:
            worker.run_forever(
                stages=selected_stages,
                idle_sleep_seconds=idle_sleep_seconds,
                requeue_interval_seconds=requeue_interval_seconds,
                stop_event=stop_event,
            )
        finally:
            context.close()
        typer.echo(json.dumps({"worker_id": worker.worker_id, "status": "stopped"}, sort_keys=True))

    @app.command("reconcile_processing_series")
    def reconcile_processing_series(
        project_key: Optional[str] = None,
        limit: int = 100,
        planning_timeout_seconds: int = 900,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Recover series dispatches interrupted by worker or director failure.

        Run this command from one scheduled supervisor.  It is idempotent and
        intentionally does not execute image-processing work itself.
        """
        from ..services.processing_queue import ProcessingQueueService

        context = _context_from_options(None, database_dsn, schema)
        try:
            if context.repository is None:
                raise RuntimeError("A PostgresRepository is required to reconcile processing series.")
            with context.repository.job_supervisor_lock() as acquired:
                if not acquired:
                    _echo_json({"status": "skipped", "reason": "another job supervisor holds the lock"})
                    return
                if project_key:
                    project_ids = [_project_id_from_key(context, project_key)]
                else:
                    project_ids = [str(project["id"]) for project in _list_all_projects(context.repository, active_only=True)]
                service = ProcessingQueueService(context)
                expired_leases = context.repository.requeue_expired_jobs()
                dispatched = context.repository.materialize_pending_dispatches(limit=limit)
                results = [
                    {
                        "project_id": project_id,
                        **service.reconcile_series(
                            project_id=project_id,
                            limit=limit,
                            planning_timeout_seconds=planning_timeout_seconds,
                        ),
                    }
                    for project_id in project_ids
                ]
                # Series reconciliation can make an outbox record ready during
                # the same pass, so drain once more before releasing the lock.
                dispatched_after_reconcile = context.repository.materialize_pending_dispatches(limit=limit)
                result = {
                    "status": "completed",
                    "projects": results,
                    "expired_leases": expired_leases,
                    "dispatches": {
                        "before_reconcile": dispatched,
                        "after_reconcile": dispatched_after_reconcile,
                    },
                    "signals": context.repository.get_job_supervisor_signals(),
                }
        finally:
            context.close()
        _echo_json(result)

    @app.command("worker_shutdown")
    def worker_shutdown(
        worker_id: str,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        config = CoreConfig.load()
        if database_dsn is not None:
            config.database.dsn = database_dsn
        if schema is not None:
            config.database.schema_name = schema
        configure_core_logging(config)
        context = AppContext.from_config(config)
        if context.repository is None:
            raise RuntimeError("A PostgresRepository is required to request worker shutdown.")
        row = context.repository.request_worker_shutdown(worker_id, reason=reason)
        typer.echo(json.dumps(json_ready(row or {"worker_id": worker_id, "found": False}), indent=2, sort_keys=True))

    @app.command("worker_resume")
    def worker_resume(
        worker_id: str,
        stages: Optional[str] = None,
        database_dsn: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> None:
        """Clear a prior durable stop before a fixed supervisor starts a worker."""

        config = CoreConfig.load()
        if database_dsn is not None:
            config.database.dsn = database_dsn
        if schema is not None:
            config.database.schema_name = schema
        configure_core_logging(config)
        context = AppContext.from_config(config)
        try:
            if context.repository is None:
                raise RuntimeError("A PostgresRepository is required to resume a worker.")
            capabilities = [stage.strip() for stage in (stages or "").split(",") if stage.strip()]
            row = context.repository.touch_worker(
                worker_id,
                status="starting",
                capabilities=capabilities,
                shutdown_requested=False,
            )
        finally:
            context.close()
        typer.echo(json.dumps(json_ready(row), indent=2, sort_keys=True))

    def main() -> None:
        app()
else:
    app = None

    def main() -> None:
        raise RuntimeError("Install typer to run the Pelagia CLI.")


if __name__ == "__main__":
    main()
