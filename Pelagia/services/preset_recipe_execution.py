"""Streaming registered-source recipes using the common leased job runtime.

Every frame publishes an immutable, independently resumable product checkpoint.
Source frame rows are inserted only when absent; previous scientific inputs and
products are never replaced by applying another preset.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterator, Mapping

import cv2
import numpy as np

from ..domain import PipelineStage
from ..processing.frame_preprocess import as_grayscale_array
from ..processing.thumbhash import compute_thumbhash
from ..processing.ingest import list_image_frame_files
from ..processing.ingest_background import (
    finalize_mean_background,
    finalize_mean_flatfield_profile,
)
from ..processing.memory_recipe import (
    InMemoryCorrectionArtifacts,
    execute_in_memory_recipe,
    memory_recipe_capabilities,
)
from ..storage.processing_recipe_products import ProcessingRecipeProductRepository
from ..utils.serialization import json_ready
from .context import AppContext
from .processing_recipe_io import _stage_products
from .scientific_array_io import ProjectArrayStoragePolicy, write_array
from .source_explorer_preview import (
    ResolvedExplorerSource,
    SourceExplorerPreviewService,
)

CONTRACT = "pelagia-registered-preset-recipe-v1"
MAX_WINDOW_BYTES = 512 * 1024 * 1024


def execution_support(settings: Mapping[str, Any]) -> list[dict[str, Any]]:
    return memory_recipe_capabilities(settings, correction_artifacts_bound=True)


def asset_binding(asset: Mapping[str, Any]) -> dict[str, Any]:
    metadata = dict(asset.get("metadata") or {})
    return json_ready(
        {
            **{
                key: asset[key]
                for key in (
                    "id",
                    "project_id",
                    "run_id",
                    "path",
                    "kind",
                    "checksum",
                    "size_bytes",
                )
            },
            "scientific_metadata": {
                key: metadata.get(key)
                for key in (
                    "source_scan_mode",
                    "source_foreground_polarity",
                    "line_scan_geometry",
                )
            },
        }
    )


def validate_asset(asset: Mapping[str, Any], revision: Mapping[str, Any]) -> None:
    if str(asset["kind"]) not in {"video", "image", "image_sequence"}:
        raise ValueError(
            "This preset requires an image, image sequence or video asset."
        )
    metadata = dict(asset.get("metadata") or {})
    if metadata.get("source_scan_mode") not in {
        "line_scan",
        "area_scan",
    } or metadata.get("source_foreground_polarity") not in {"dark", "bright"}:
        raise ValueError(
            "Set the asset's required scan type and polarity before processing."
        )
    if metadata["source_scan_mode"] == "line_scan" and (
        metadata.get("line_scan_geometry") or {}
    ).get("scan_axis") not in {"x", "y"}:
        raise ValueError("Line-scan processing requires an acquisition scan axis.")
    compatibility = revision.get("compatibility") or {}
    for key, value in (
        ("scan_modes", metadata["source_scan_mode"]),
        ("foreground_polarities", metadata["source_foreground_polarity"]),
    ):
        allowed = compatibility.get(key) or []
        if allowed and value not in allowed:
            raise ValueError(
                f"Asset {value} conflicts with the preset's explicit {key} compatibility."
            )
    unsupported = [
        item
        for item in execution_support(revision["settings"])
        if not item["supported"]
    ]
    if unsupported:
        raise ValueError("; ".join(item["reason"] for item in unsupported))
    if (
        revision["settings"].get("preprocessing", {}).get("correction_mode")
        == "flatfield_profile"
        and metadata["source_scan_mode"] != "line_scan"
    ):
        raise ValueError(
            "Production flatfield profiles require a line-scan axis; use Explorer for cross-type experiments."
        )


def queue_asset(
    context: AppContext,
    *,
    project_id: str,
    asset: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    request_id: str,
    actor: Mapping[str, Any],
) -> dict[str, Any]:
    validate_asset(asset, snapshot)
    payload = {
        "contract": CONTRACT,
        "asset": json_ready(dict(asset)),
        "binding": asset_binding(asset),
        "preset": dict(snapshot),
    }
    return context.repository.create_job(
        PipelineStage.SEGMENT,
        project_id=project_id,
        run_id=str(asset["run_id"]),
        asset_id=str(asset["id"]),
        payload={"registered_preset_recipe": payload},
        summary=f"Apply {snapshot['name']} to {asset['filename']}",
        idempotency_key=f"v2-preset-recipe:{request_id}:{asset['id']}",
        submitted_by_user_id=actor.get("submitted_by_user_id"),
        submitted_by_username=actor.get("submitted_by_username"),
    )


def _frames(
    path: Path, kind: str, expected: Mapping[str, Any] | None = None
) -> tuple[int, Iterator[np.ndarray]]:
    if kind == "video":
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            capture.release()
            raise ValueError("Registered video cannot be opened.")
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if count < 1:
            capture.release()
            raise ValueError(
                "Video frame count is required for a fixed correction window."
            )

        def video() -> Iterator[np.ndarray]:
            try:
                for _ in range(count):
                    ok, image = capture.read()
                    if not ok:
                        raise ValueError(
                            "Video ended before its reported frame count; no frames were silently skipped."
                        )
                    yield image
                if capture.read()[0]:
                    raise ValueError(
                        "Video has more frames than its reported frame count."
                    )
            finally:
                capture.release()

        return count, video()
    paths = [path] if kind == "image" else list_image_frame_files(path, recursive=False)
    if not paths:
        raise ValueError("Source has no image frames.")
    stats = (
        [expected["members"][str(item.relative_to(path))] for item in paths]
        if kind == "image_sequence" and expected
        else [_stat(item) for item in paths]
    )

    def images() -> Iterator[np.ndarray]:
        for item, expected in zip(paths, stats):
            if _stat(item) != expected:
                raise ValueError("Image-sequence source changed during execution.")
            image = cv2.imread(str(item), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise ValueError(f"Source image cannot be decoded: {item.name}")
            if _stat(item) != expected:
                raise ValueError("Image-sequence source changed while decoding.")
            yield image

    return len(paths), images()


def _stat(path: Path) -> dict[str, str]:
    value = path.stat()
    return {
        key: str(getattr(value, key))
        for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    }


def source_revision(path: Path, kind: str) -> dict[str, Any]:
    result: dict[str, Any] = {"root": _stat(path)}
    if kind == "image_sequence":
        result["members"] = {
            str(item.relative_to(path)): _stat(item)
            for item in list_image_frame_files(path, recursive=False)
        }
    return result


def _verify_source(
    path: Path, kind: str, checksum: str, checkpoint: Any
) -> dict[str, Any]:
    if not checksum.startswith("sha256:"):
        raise ValueError(
            "Production recipes require a verified SHA-256 source registration."
        )
    before = source_revision(path, kind)
    digest = hashlib.sha256()
    paths = (
        list_image_frame_files(path, recursive=False)
        if kind == "image_sequence"
        else [path]
    )
    for item in paths:
        if kind == "image_sequence":
            digest.update(str(item.relative_to(path)).encode())
        with item.open("rb") as handle:
            while chunk := handle.read(4 * 1024 * 1024):
                checkpoint()
                digest.update(chunk)
    if f"sha256:{digest.hexdigest()}" != checksum:
        raise ValueError(
            "Registered source bytes no longer match their SHA-256 checksum."
        )
    if source_revision(path, kind) != before:
        raise ValueError("Registered source changed while its checksum was verified.")
    return before


def centered_frames(
    frames: Iterator[np.ndarray], count: int, window: int
) -> Iterator[tuple[int, np.ndarray, list[np.ndarray], list[int]]]:
    """Decode each frame once, retaining only the shifted full-width window."""
    if window < 1 or window > count:
        raise ValueError("Correction window must fit the source frame count.")
    cache: dict[int, np.ndarray] = {}
    next_index = 0
    for index in range(count):
        start = max(0, min(index - (window - 1) // 2, count - window))
        end = start + window
        for old in list(cache):
            if old < start:
                del cache[old]
        while next_index < end:
            image = np.ascontiguousarray(as_grayscale_array(next(frames)))
            if (
                sum(value.nbytes for value in cache.values()) + image.nbytes
                > MAX_WINDOW_BYTES
            ):
                raise ValueError(
                    "Correction window exceeds the worker's 512 MiB array budget; reduce its width."
                )
            if cache and (
                image.shape != next(iter(cache.values())).shape
                or image.dtype != next(iter(cache.values())).dtype
            ):
                raise ValueError(
                    "Correction-window frames must have matching dimensions and dtype."
                )
            cache[next_index] = image
            next_index += 1
        yield (
            index,
            cache[index],
            [cache[item] for item in range(start, end)],
            list(range(start, end)),
        )
    # Exhaust the decoder so its complete-source validation and finally run.
    try:
        next(frames)
    except StopIteration:
        pass
    else:
        raise ValueError("Source frame count changed during execution.")


def _source_frame(
    context: AppContext,
    asset: Mapping[str, Any],
    index: int,
    image: np.ndarray,
    policy: ProjectArrayStoragePolicy,
    job: Mapping[str, Any],
    checkpoint: Any,
) -> dict[str, Any]:
    repository = context.repository
    project_id = str(asset["project_id"])
    existing = repository.get_frame_by_asset_index(
        str(asset["id"]), index, project_id=project_id
    )
    if existing is None:
        store = context.for_project(project_id).kvstore
        descriptor = write_array(
            store, image, policy=policy, role="frame", checkpoint=lambda _: checkpoint()
        )
        metadata = {
            **dict(asset.get("metadata") or {}),
            "payload_sha256": descriptor.sha256,
            "payload_byte_count": descriptor.payload_byte_count,
            "source_recipe_contract": CONTRACT,
        }
        with repository.connect() as connection, connection.cursor() as cursor:
            repository._assert_refinement_publication_claim(
                cursor,
                job_id=str(job["id"]),
                project_id=project_id,
                worker_id=str(job["_worker_id"]),
                lease_token=str(job["_lease_token"]),
                stage=PipelineStage.SEGMENT.value,
            )
            cursor.execute(
                f"""INSERT INTO {repository.schema}.frames
                (run_id,asset_id,frame_index,width,height,bbox_x,bbox_y,source_ref,kvstore_hash,payload_ref,payload_encoding,payload_format,payload_dtype,payload_shape,metadata,preview_thumbhash)
                VALUES (%s,%s,%s,%s,%s,0,0,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)
                ON CONFLICT (asset_id,frame_index) DO NOTHING""",
                (
                    str(asset["run_id"]),
                    str(asset["id"]),
                    index,
                    image.shape[1],
                    image.shape[0],
                    str(asset["path"]),
                    descriptor.payload_ref,
                    descriptor.payload_ref,
                    descriptor.encoding,
                    descriptor.format,
                    descriptor.dtype,
                    json.dumps(list(descriptor.shape)),
                    json.dumps(json_ready(metadata)),
                    compute_thumbhash(
                        image, max_dim=context.config.processing.thumbhash.max_dim
                    ),
                ),
            )
            connection.commit()
        existing = repository.get_frame_by_asset_index(
            str(asset["id"]), index, project_id=project_id
        )
    if existing is None:
        raise ValueError("Source frame was not durably recorded.")
    if (
        existing.get("parent_frame_id")
        or int(existing.get("bbox_x") or 0)
        or int(existing.get("bbox_y") or 0)
        or (existing["width"], existing["height"]) != (image.shape[1], image.shape[0])
    ):
        raise ValueError(
            "Existing frame geometry conflicts with the full registered source; prior frames were preserved."
        )
    if not all(
        existing.get(key)
        for key in (
            "payload_ref",
            "payload_encoding",
            "payload_format",
            "payload_dtype",
            "payload_shape",
        )
    ):
        raise ValueError(
            "Existing source frame has an untyped legacy payload; migrate its typed binding before processing."
        )
    for key in ("source_scan_mode", "source_foreground_polarity", "line_scan_geometry"):
        stored = (existing.get("metadata") or {}).get(key)
        if stored is not None and stored != (asset.get("metadata") or {}).get(key):
            raise ValueError(
                "Existing frame acquisition facts conflict with this registration; prior inputs were preserved."
            )
    return existing


def execute_registered_recipe(
    job: dict[str, Any], context: AppContext
) -> dict[str, Any]:
    from ..workers.progress import JobProgressReporter

    body = dict(job["payload"]["registered_preset_recipe"])
    asset = dict(body["asset"])
    project_id = str(job["project_id"])
    repository = context.repository
    if (
        body.get("contract") != CONTRACT
        or str(asset["project_id"]) != project_id
        or str(asset["id"]) != str(job["asset_id"])
    ):
        raise ValueError("Recipe source scope does not match its job.")
    snapshot = body["preset"]
    validate_asset(asset, snapshot)
    current = repository.get_asset(str(asset["id"]), project_id=project_id)
    if (
        current is None
        or asset_binding(current) != body["binding"]
        or "asset_archive" in (current.get("metadata") or {})
    ):
        raise ValueError("Frozen registered asset changed before execution.")
    path = SourceExplorerPreviewService._registered_path(asset, kind=str(asset["kind"]))
    policy = ProjectArrayStoragePolicy.from_dict(snapshot["storage_policy"])
    if policy.project_id != project_id:
        raise ValueError("Recipe storage policy belongs to another project.")
    progress = JobProgressReporter(
        job, context, stage=PipelineStage.SEGMENT.value, unit="frames", total=None
    )
    progress.start("Verifying registered source for preset processing")
    source_stat = _verify_source(
        path, str(asset["kind"]), str(asset["checksum"]), progress.checkpoint
    )
    if source_revision(path, str(asset["kind"])) != source_stat:
        raise ValueError("Registered source changed between verification and decoding.")
    count, frames = _frames(path, str(asset["kind"]), source_stat)
    progress.total = count
    settings = snapshot["settings"]
    pre = settings.get("preprocessing") or {}
    mode = pre.get("correction_mode", "none")
    window = int(pre.get("correction_window_size", 1)) if mode != "none" else 1
    products_repo = ProcessingRecipeProductRepository(repository)
    sequence_members = tuple(source_stat.get("members") or {})
    revision_digest = hashlib.sha256(
        json.dumps(source_stat, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    frame_count = product_count = 0
    latest_checkpoint = None
    try:
        for index, image, support, indices in centered_frames(frames, count, window):
            progress.checkpoint()
            decoded_digest = hashlib.sha256(memoryview(image)).hexdigest()
            prior = products_repo.get_for_job_unit(
                str(job["id"]), f"source-frame:{index}", project_id=project_id
            )
            if prior is not None:
                recorded = prior.get("result_metadata") or {}
                if (
                    prior["recipe_hash"] != snapshot["config_hash"]
                    or recorded.get("preset_revision_id")
                    != snapshot["preset_revision_id"]
                    or recorded.get("source_binding") != body["binding"]
                    or recorded.get("settings") != settings
                    or prior.get("storage_policy") != policy.as_dict()
                    or recorded.get("decoded_array_sha256") != decoded_digest
                    or (recorded.get("execution_input") or {}).get("decoder")
                    != {"name": "OpenCV", "version": cv2.__version__}
                    or (recorded.get("source_revision") or {}).get("manifest_sha256")
                    != revision_digest
                ):
                    raise ValueError(
                        "Recorded checkpoint differs from this job's frozen recipe/source binding."
                    )
                frame_count += 1
                product_count += int(prior["product_count"])
                latest_checkpoint = str(prior["id"])
                continue
            support_bytes = sum(value.nbytes for value in support)
            accumulator_bytes = (
                image.size * 8
                if mode == "mean_background"
                else max(image.shape) * 8
                if mode == "flatfield_profile"
                else 0
            )
            # Conservative admission for source/preprocessing/mask workspaces.
            # Candidate-dependent allocations are additionally checked by the
            # recipe's retained-array budget; this is not an RSS guarantee.
            working_estimate = image.nbytes * 12
            if support_bytes + accumulator_bytes + working_estimate > MAX_WINDOW_BYTES:
                raise ValueError(
                    "Estimated frame/correction work exceeds the worker's array budget before execution."
                )
            result_budget = MAX_WINDOW_BYTES - support_bytes - accumulator_bytes
            corrections = InMemoryCorrectionArtifacts()
            if mode == "mean_background":
                accumulator = np.zeros(image.shape, dtype=np.float64)
                for value in support:
                    accumulator += value
                corrections = InMemoryCorrectionArtifacts(
                    background=finalize_mean_background(
                        accumulator, value_count=window, source_dtype=image.dtype
                    )
                )
            elif mode == "flatfield_profile":
                axis = (
                    0
                    if (asset["metadata"].get("line_scan_geometry") or {}).get(
                        "scan_axis"
                    )
                    == "y"
                    else 1
                )
                accumulator = np.zeros(image.shape[1 - axis], dtype=np.float64)
                for value in support:
                    accumulator += value.sum(axis=axis, dtype=np.float64)
                corrections = InMemoryCorrectionArtifacts(
                    flatfield_profile=finalize_mean_flatfield_profile(
                        accumulator, source_value_count=window * image.shape[axis]
                    ),
                    flatfield_axis=axis,
                )
            if mode != "none":
                del accumulator
            frame = _source_frame(
                context, asset, index, image, policy, job, progress.checkpoint
            )
            source_metadata = {
                **dict(asset.get("metadata") or {}),
                "frame_id": str(frame["id"]),
                "run_id": str(asset["run_id"]),
                "asset_id": str(asset["id"]),
                "frame_index": index,
                "bbox_x": 0,
                "bbox_y": 0,
            }
            result = execute_in_memory_recipe(
                image,
                settings,
                source_metadata=source_metadata,
                correction_artifacts=corrections,
                max_total_bytes=result_budget,
            )
            products = _stage_products(
                repository.hot_store or context.hot_storage,
                result,
                policy,
                lambda _: progress.checkpoint(),
            )
            binding = {
                "frame_id": str(frame["id"]),
                "asset_id": str(asset["id"]),
                "run_id": str(asset["run_id"]),
                "payload_ref": frame["payload_ref"],
                "encoding": frame["payload_encoding"],
                "format": frame["payload_format"],
                "dtype": np.dtype(frame["payload_dtype"]).str,
                "shape": frame["payload_shape"],
                "source_metadata": json_ready(frame["metadata"]),
            }
            metadata = {
                "contract": CONTRACT,
                "preset_revision_id": snapshot["preset_revision_id"],
                "settings": settings,
                "source_binding": body["binding"],
                "source_revision": {
                    "manifest_sha256": revision_digest,
                    "root": source_stat["root"],
                    "support_members": [
                        {
                            "path": sequence_members[item],
                            "stat": source_stat["members"][sequence_members[item]],
                        }
                        for item in indices
                    ]
                    if sequence_members
                    else [],
                },
                "decoded_array_sha256": decoded_digest,
                "correction_window_indices": indices,
                "counts": result.stage_counts,
                "effective_preprocessing": result.effective_preprocessing,
                "stages": result.stages_run,
            }
            metadata["execution_input"] = {
                "kind": "registered_source_decoded_grayscale",
                "registered_checksum": str(asset["checksum"]),
                "frame_index": index,
                "dtype": image.dtype.str,
                "shape": list(image.shape),
                "decoded_array_sha256": metadata["decoded_array_sha256"],
                "archival_representation": "input_binding",
                "codec_semantics": "project_image_codec_processing_equivalence",
                "decoder": {"name": "OpenCV", "version": cv2.__version__},
            }
            if _stat(path) != source_stat["root"]:
                raise ValueError(
                    "Source changed during processing; previous complete checkpoints remain preserved."
                )
            if str(asset["kind"]) == "image_sequence":
                # Validate the actual correction/input window against the
                # checksum-verified member revisions without an O(n²) scan.
                for support_index in indices:
                    member = sequence_members[support_index]
                    if _stat(path / member) != source_stat["members"][member]:
                        raise ValueError(
                            "Image-sequence correction/input member changed before publication."
                        )
                if (
                    index == count - 1
                    and source_revision(path, "image_sequence") != source_stat
                ):
                    raise ValueError(
                        "Image-sequence source changed before its final checkpoint."
                    )
            current = repository.get_asset(str(asset["id"]), project_id=project_id)
            if (
                current is None
                or asset_binding(current) != body["binding"]
                or "asset_archive" in (current.get("metadata") or {})
            ):
                raise ValueError(
                    "Registered acquisition facts changed during execution; prior complete products remain preserved."
                )
            progress.checkpoint()
            saved = products_repo.publish(
                project_id=project_id,
                job_id=str(job["id"]),
                worker_id=str(job["_worker_id"]),
                lease_token=str(job["_lease_token"]),
                unit_key=f"source-frame:{index}",
                recipe_hash=snapshot["config_hash"],
                input_binding=binding,
                storage_policy=policy.as_dict(),
                products=products,
                result_metadata=metadata,
            )
            frame_count += 1
            product_count += len(products)
            latest_checkpoint = str(saved["id"])
            progress.update(
                frame_count,
                current={"frame_index": index, "checkpoint_id": latest_checkpoint},
                secondary={"products": product_count},
            )
    finally:
        close = getattr(frames, "close", None)
        if close:
            close()
    progress.finish(completed=frame_count, secondary={"products": product_count})
    return {
        "execution_contract": CONTRACT,
        "preset_revision_id": snapshot["preset_revision_id"],
        "frame_count": frame_count,
        "product_count": product_count,
        "latest_checkpoint_id": latest_checkpoint,
    }
