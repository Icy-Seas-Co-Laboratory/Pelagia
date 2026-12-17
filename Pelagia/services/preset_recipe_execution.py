"""Streaming registered-source recipes using the common leased job runtime.

Every frame publishes an immutable, independently resumable product checkpoint.
Source frame rows are inserted only when absent; previous scientific inputs and
products are never replaced by applying another preset.
"""

from __future__ import annotations

from ..storage.blob_store import project_hot_store

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterator, Mapping

import cv2
import numpy as np

from ..domain import PipelineStage
from ..processing.frame_preprocess import as_grayscale_array
from ..processing.classification import CLASSIFICATION_CROP_POLICY
from ..processing.ingest_analysis import bounded_source_identity, is_bounded_source_identity
from ..processing.thumbhash import compute_thumbhash
from ..processing.timing import measure_phase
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
from ..storage.processing_presets import ProcessingPresetRepository
from ..utils.serialization import json_ready
from .context import AppContext
from .processing_recipe_io import _stage_products
from .scientific_array_io import ProjectArrayStoragePolicy, write_array
from .recipe_observation_projection import RecipeObservationProjectionService
from .preset_ml_capacity import PresetMlCapacityService
from .source_explorer_preview import (
    ResolvedExplorerSource,
    SourceExplorerPreviewService,
)

CONTRACT = "pelagia-registered-preset-recipe-v1"
MAX_WINDOW_BYTES = 512 * 1024 * 1024
FFPROBE_TIMEOUT_SECONDS = 10
FFPROBE_OUTPUT_LIMIT = 64 * 1024
PACKET_FRAME_CODECS = frozenset({"mjpeg", "rawvideo"})


class InvalidRegisteredRecipeError(ValueError):
    """A job's frozen recipe data fails validation."""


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
    from ..processing.recipe_fingerprints import stage_operation_keys
    from .recipe_stage_reuse import RecipeStageReuseService

    snapshot = {**snapshot, "stage_fingerprints": stage_operation_keys(
        source_binding=asset_binding(asset), settings=snapshot["settings"],
        storage_policy=snapshot["storage_policy"],
        pipeline_version=snapshot.get("pipeline_version"),
    )}
    reuse = RecipeStageReuseService(context).plan(
        project_id=project_id, asset=asset, snapshot=snapshot,
    )
    payload = {
        "contract": CONTRACT,
        "asset": json_ready(dict(asset)),
        "binding": asset_binding(asset),
        "preset": dict(snapshot),
        "reuse": reuse,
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
    path: Path,
    kind: str,
    expected: Mapping[str, Any] | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> tuple[int, Iterator[np.ndarray]]:
    if kind == "video":
        if expected and _stat(path) != expected["root"]:
            raise ValueError("Registered source changed between verification and decoding.")
        with measure_phase("source_open"):
            capture = cv2.VideoCapture(str(path))
        evidence = diagnostics if diagnostics is not None else {}
        if not capture.isOpened():
            capture.release()
            evidence.update({
                "source_frame_count_reported": None,
                "source_frame_count_decoded": 0,
                "frame_count_completion_basis": "opencv_video_capture_unavailable",
                "source_completeness": "unknown_video_capture_unavailable",
                "decoder_termination": "capture_open_failed",
                "coverage_uncertain": True,
                "warnings": [
                    "OpenCV could not open the registered video; no source frames were "
                    "decoded and no valid output frames were produced."
                ],
            })
            return 0, iter(())
        count = max(0, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        evidence.update({
            "source_frame_count_reported": count or None,
            "frame_count_completion_basis": "opencv_first_decoder_eof",
            "source_completeness": "not_inferred_from_container_header",
        })

        def video() -> Iterator[np.ndarray]:
            decoded = 0
            try:
                while True:
                    decoder_error: str | None = None
                    try:
                        with measure_phase("source_read_decode"):
                            ok, image = capture.read()
                    except cv2.error as exc:
                        ok, image = False, None
                        decoder_error = str(exc)
                    if not ok or image is None:
                        evidence["source_frame_count_decoded"] = decoded
                        evidence["frame_count_mismatch"] = bool(count and count != decoded)
                        evidence["decoder_termination"] = (
                            "opencv_read_error" if decoder_error else "first_failed_read"
                        )
                        evidence["coverage_uncertain"] = bool(
                            decoder_error or (count and count != decoded)
                        )
                        warnings = evidence.setdefault("warnings", [])
                        if decoder_error:
                            evidence["decoder_error"] = decoder_error
                            evidence["corruption_suspected"] = True
                            warnings.append(
                                "OpenCV raised a decoder error after "
                                f"{decoded} contiguous frames; the decoded prefix was retained and "
                                f"source coverage remains uncertain: {decoder_error}"
                            )
                        if count and count != decoded:
                            warnings.append(
                                "Video container reported "
                                f"{count} source frames, but OpenCV reached its first "
                                f"failed read after {decoded}; only the contiguous decoded "
                                "prefix was retained and coverage after that prefix is uncertain."
                            )
                        if count > decoded:
                            try:
                                evidence["packet_count_verification"] = (
                                    _verify_video_packet_count(
                                        path, decoded_count=decoded,
                                        reported_count=count,
                                    )
                                )
                                evidence["frame_count_completion_basis"] = (
                                    "opencv_first_decoder_eof_verified_against_ffprobe_packet_count"
                                )
                            except ValueError as exc:
                                evidence["packet_count_verification"] = {
                                    "tool": "ffprobe",
                                    "verified": False,
                                    "error": str(exc),
                                }
                                evidence["frame_count_completion_basis"] = (
                                    "opencv_first_decoder_eof_packet_count_unverified"
                                )
                                warnings.append(
                                    "ffprobe packet-count verification did not confirm the "
                                    f"decoded prefix: {exc}"
                                )
                        if expected and _stat(path) != expected["root"]:
                            raise ValueError(
                                "Source changed during processing; previous complete checkpoints remain preserved."
                            )
                        break
                    decoded += 1
                    yield image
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
            with measure_phase("source_read_decode"):
                image = cv2.imread(str(item), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise ValueError(f"Source image cannot be decoded: {item.name}")
            if _stat(item) != expected:
                raise ValueError("Image-sequence source changed while decoding.")
            yield image

    return len(paths), images()


def _verify_video_packet_count(
    path: Path, *, decoded_count: int, reported_count: int,
) -> dict[str, Any]:
    """Prove a header overcount against a one-packet-per-frame video stream."""
    command = [
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
        "-show_entries", "stream=codec_name,codec_tag_string,nb_read_packets",
        "-of", "json", "--", str(path),
    ]
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        except OSError as exc:
            raise ValueError(
                "Video frame-count mismatch cannot be verified because ffprobe is unavailable; "
                "source coverage remains uncertain."
            ) from exc
        try:
            returncode = process.wait(timeout=FFPROBE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise ValueError(
                "Video frame-count mismatch packet verification timed out; "
                "source coverage remains uncertain."
            ) from exc
        stdout.seek(0)
        stderr.seek(0)
        output = stdout.read(FFPROBE_OUTPUT_LIMIT + 1)
        errors = stderr.read(FFPROBE_OUTPUT_LIMIT + 1)
    if len(output) > FFPROBE_OUTPUT_LIMIT or len(errors) > FFPROBE_OUTPUT_LIMIT:
        raise ValueError("Video packet-count verification output exceeded its safety limit.")
    if returncode != 0 or errors.strip():
        raise ValueError(
            "Video frame-count mismatch packet verification reported an error; "
            "source coverage remains uncertain."
        )
    try:
        document = json.loads(output)
        streams = document["streams"]
        if not isinstance(streams, list) or len(streams) != 1:
            raise ValueError
        stream = streams[0]
        codec = str(stream["codec_name"]).lower()
        packet_count = int(stream["nb_read_packets"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Video packet-count verification returned invalid metadata.") from exc
    if codec not in PACKET_FRAME_CODECS:
        raise ValueError(
            f"Video codec {codec!r} does not have a supported one-packet-per-frame verification contract."
        )
    if packet_count != decoded_count:
        raise ValueError(
            "Video packet count does not match the contiguous decoded frame count; "
            "source coverage remains uncertain."
        )
    return {
        "tool": "ffprobe",
        "method": "count_packets",
        "codec_name": codec,
        "codec_tag_string": stream.get("codec_tag_string"),
        "packet_count": packet_count,
        "decoded_frame_count": decoded_count,
        "container_reported_frame_count": reported_count,
        "verified_one_packet_per_frame": True,
    }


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
    bounded_identity = is_bounded_source_identity(checksum)
    if not bounded_identity and not checksum.startswith("sha256:"):
        raise ValueError(
            "Production recipes require a verified source identity registration."
        )
    before = source_revision(path, kind)
    if bounded_identity:
        observed = bounded_source_identity(path, kind, checkpoint=checkpoint)
        if observed != checksum:
            raise ValueError(
                "Registered source no longer matches its bounded source identity."
            )
        if source_revision(path, kind) != before:
            raise ValueError("Registered source changed while its identity was verified.")
        return before

    # Legacy source registrations keep their full-file SHA-256 verification.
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
    frames: Iterator[np.ndarray], count: int, window: int,
    *, allow_insufficient_population: bool = False,
) -> Iterator[tuple[int, np.ndarray, list[np.ndarray], list[int]]]:
    """Decode once to first EOF while retaining a centered, fixed-width window.

    ``count`` is a progress hint reported by the container. The sequential
    decoder defines the actual contiguous frame population.
    """
    if window < 1:
        raise ValueError("Correction window must be positive.")
    cache: dict[int, np.ndarray] = {}
    next_index = 0
    index = 0
    total: int | None = None
    retained_start = 0
    while total is None or index < total:
        tentative_start = max(0, index - (window - 1) // 2)
        # The first EOF can shift the final window back by one position. Retain
        # the preceding start until that boundary is known.
        start = tentative_start
        end = start + window
        if total is not None:
            start = min(tentative_start, total - window)
            end = start + window
        safe_start = max(retained_start, tentative_start - 1)
        for old in list(cache):
            if old < (start if total is not None else safe_start):
                del cache[old]
        while next_index < end and total is None:
            try:
                value = next(frames)
            except StopIteration:
                total = next_index
                break
            image = np.ascontiguousarray(as_grayscale_array(value))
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
        if total is not None:
            if total < window:
                if allow_insufficient_population:
                    break
                raise ValueError(
                    "Correction window must fit the decoded source frame count."
                )
            if index >= total:
                break
            start = min(tentative_start, total - window)
            end = start + window
        retained_start = start
        for old in list(cache):
            if old < start:
                del cache[old]
        yield (
            index,
            cache[index],
            [cache[item] for item in range(start, end)],
            list(range(start, end)),
        )
        index += 1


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
        or str(asset["run_id"]) != str(job["run_id"])
        or body["binding"] != asset_binding(asset)
    ):
        raise InvalidRegisteredRecipeError("Frozen recipe source does not match its job.")
    snapshot = body["preset"]
    revision = ProcessingPresetRepository(repository).get_revision(
        snapshot["preset_revision_id"], project_id=project_id,
    )
    if revision is None or any(
        snapshot.get(key) != revision[key]
        for key in ("config_hash", "pipeline_version", "settings", "compatibility")
    ):
        raise InvalidRegisteredRecipeError("Frozen recipe data does not match its saved preset revision.")
    validate_asset(asset, snapshot)
    from ..processing.recipe_fingerprints import stage_operation_keys

    stage_inputs = dict(
        source_binding=body["binding"], settings=snapshot["settings"],
        storage_policy=snapshot["storage_policy"],
        pipeline_version=snapshot.get("pipeline_version"),
    )
    stage_keys = stage_operation_keys(**stage_inputs)
    reuse = body.get("reuse")
    reuse_matches_implementation = True
    if reuse:
        planned_keys = reuse.get("stage_keys") or {}
        implementation = planned_keys.get("implementation")
        if not implementation or planned_keys != stage_operation_keys(
            **stage_inputs, implementation_digest=implementation,
        ):
            raise InvalidRegisteredRecipeError("Frozen reuse inputs do not match the saved recipe data.")
        reuse_matches_implementation = implementation == stage_keys["implementation"]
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
        job, context, stage=PipelineStage.SEGMENT.value, unit="frames", total=None,
        control_poll_interval_s=0.25, update_summary=False,
    )
    progress.start("Verifying registered source for preset processing")
    with measure_phase("source_verify"):
        source_stat = _verify_source(
            path, str(asset["kind"]), str(asset["checksum"]), progress.checkpoint
        )
        if source_revision(path, str(asset["kind"])) != source_stat:
            raise ValueError("Registered source changed between verification and decoding.")
    reuse_service = None
    if reuse:
        from .recipe_stage_reuse import RecipeStageReuseService

        reuse_service = RecipeStageReuseService(context)
        reuse_service.bind_consumer(job=job, reuse=reuse)
        if reuse["mode"] == "ml_only":
            progress.update(0, current={"phase": "validating_reused_products"},
                            message="Verifying retained ROI products", force=True)
            reuse_service.validate_available_products(
                project_id=project_id, consumer_job_id=str(job["id"]),
                checkpoint=progress.checkpoint,
            )
            return _execute_reused_analysis(job, context, progress, path, source_stat, reuse_service)
    settings = snapshot["settings"]
    ml_capacity = (
        PresetMlCapacityService(context)
        if (settings.get("ml_evidence") or {}).get("enabled")
        else None
    )
    # Keep the hold boundary ahead of decoder advancement. A disabled limit
    # performs no database capacity read.
    if ml_capacity is not None:
        ml_capacity.check(project_id=project_id)
    frame_count_evidence: dict[str, Any] = {}
    loaded_prefix = None
    prefix_checkpoint = None
    if reuse:
        from .recipe_stage_inputs import load_checkpoint_prefix

        producer = repository.get_job(reuse["producer_job_id"], project_id=project_id)
        producer_result = dict(producer.get("result") or {})
        frame_count_evidence.update(producer_result.get("source_frame_count_evidence") or {})
        count = int(producer_result.get("source_frame_count_reported") or 0)

        def retained_inputs():
            nonlocal loaded_prefix, prefix_checkpoint
            for saved in reuse_service.checkpoints(project_id=project_id, consumer_job_id=str(job["id"])):
                progress.checkpoint()
                prefix_checkpoint = saved
                loaded_prefix = load_checkpoint_prefix(context, project_id, saved, reuse["through_stage"])
                recorded = saved["result_metadata"]
                yield int(recorded["execution_input"]["frame_index"]), loaded_prefix.source, [], recorded["correction_window_indices"]

        frame_inputs = retained_inputs()
        frames = frame_inputs
    else:
        count, frames = _frames(path, str(asset["kind"]), source_stat, frame_count_evidence)
        frame_inputs = centered_frames(
            frames, count,
            int((snapshot["settings"].get("preprocessing") or {}).get("correction_window_size", 1))
            if (snapshot["settings"].get("preprocessing") or {}).get("correction_mode", "none") != "none" else 1,
            allow_insufficient_population=str(asset["kind"]) == "video",
        )
    progress.total = count
    pre = settings.get("preprocessing") or {}
    mode = pre.get("correction_mode", "none")
    window = int(pre.get("correction_window_size", 1)) if mode != "none" else 1
    products_repo = ProcessingRecipeProductRepository(repository)
    sequence_members = tuple(source_stat.get("members") or {})
    revision_digest = hashlib.sha256(
        json.dumps(source_stat, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    frame_count = product_count = ml_observation_count = 0
    latest_checkpoint = None
    uniform_stage_keys = reuse_matches_implementation
    review_projection = RecipeObservationProjectionService(repository)
    ml_handoff = _open_ml_handoff(
        context=context,
        project_id=project_id,
        producer_job_id=str(job["id"]),
        request_job_id=str(job["id"]),
        job=job,
        snapshot=snapshot,
    )
    producer_progress = JobProgressReporter(
        job, context, stage=PipelineStage.SEGMENT.value, unit="frames", total=count,
        control_poll_interval_s=0.25,
    )

    def producer_checkpoint(*, force: bool = False):
        return producer_progress.checkpoint(force=force)

    def produce_checkpoints():
        nonlocal loaded_prefix, ml_observation_count, uniform_stage_keys
        try:
            inputs = iter(frame_inputs)
            while True:
                if ml_capacity is not None:
                    ml_capacity.check(project_id=project_id)
                try:
                    index, image, support, indices = next(inputs)
                except StopIteration:
                    break
                producer_checkpoint(force=True)
                decoded_digest = hashlib.sha256(memoryview(image)).hexdigest()
                decoder = _input_decoder(prefix_checkpoint)
                prior = products_repo.get_for_job_unit(
                    str(job["id"]), f"source-frame:{index}", project_id=project_id
                )
                frame_message = (
                    f"Checking saved results for frame {index + 1}"
                    if prior is not None else f"Applying preset {snapshot['name']} to frame {index + 1}"
                )
                progress.update(
                    frame_count,
                    current={"frame_index": index, "last_checkpoint_id": latest_checkpoint},
                    secondary={"products": product_count},
                    message=frame_message,
                    reset_rate=frame_count == 0,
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
                        or ((recorded.get("execution_input") or {}).get("decoder") or {}).get("payload_sha256")
                        != decoder.get("payload_sha256")
                        or (recorded.get("source_revision") or {}).get("manifest_sha256")
                        != revision_digest
                    ):
                        raise ValueError(
                            "Recorded checkpoint differs from this job's frozen recipe/source binding."
                        )
                    uniform_stage_keys = uniform_stage_keys and recorded.get("stage_fingerprints") == stage_keys
                    projected = review_projection.project_checkpoint(
                        project_id=project_id, checkpoint_id=prior["id"],
                        worker_id=str(job["_worker_id"]), lease_token=str(job["_lease_token"]),
                        ml_handoff_id=None if ml_handoff is None else ml_handoff["id"],
                    )
                    ml_observation_count += int(projected["observation_count"])
                    checkpoint_id, published_count = str(prior["id"]), int(prior["product_count"])
                    del prior, recorded, image, support
                    if ml_capacity is not None:
                        ml_capacity.check(project_id=project_id)
                    yield index, checkpoint_id, published_count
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
                if mode == "mean_background" and loaded_prefix is None:
                    accumulator = np.zeros(image.shape, dtype=np.float64)
                    for value in support:
                        accumulator += value
                    corrections = InMemoryCorrectionArtifacts(
                        background=finalize_mean_background(
                            accumulator, value_count=window, source_dtype=image.dtype
                        )
                    )
                elif mode == "flatfield_profile" and loaded_prefix is None:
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
                if mode != "none" and loaded_prefix is None:
                    del accumulator
                frame = _source_frame(
                    context, asset, index, image, policy, job, producer_checkpoint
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
                    return_source=False,
                    reuse_preprocessing=loaded_prefix if reuse and reuse["through_stage"] == "preprocessing" else None,
                    reuse_segmentation=loaded_prefix if reuse and reuse["through_stage"] == "segmentation" else None,
                )
                retained_products = {
                    item["product_key"]: item for item in (prefix_checkpoint or {}).get("products", [])
                    if item["product_key"] == "preprocessed" or (
                        reuse["through_stage"] == "segmentation" and (
                            item["product_key"] in {"threshold_mask", "augmented_mask"}
                            or item["product_key"].startswith("candidate/")
                        )
                    )
                } if reuse else {}
                products = _stage_products(
                    project_hot_store(repository, project_id) or context.hot_storage,
                    result,
                    policy,
                    lambda _: producer_checkpoint(),
                    reused_products=retained_products,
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
                    "stage_fingerprints": stage_keys if reuse_matches_implementation else None,
                    "processing_implementation": stage_keys["implementation"],
                    "reused_from_checkpoint_id": str(prefix_checkpoint["id"]) if prefix_checkpoint else None,
                    "reused_through_stage": reuse["through_stage"] if reuse else None,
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
                    "kind": "retained_source_with_reused_prefix" if reuse else "registered_source_decoded_grayscale",
                    "reused_checkpoint_id": str(prefix_checkpoint["id"]) if prefix_checkpoint else None,
                    "registered_checksum": str(asset["checksum"]),
                    "frame_index": index,
                    "dtype": image.dtype.str,
                    "shape": list(image.shape),
                    "decoded_array_sha256": metadata["decoded_array_sha256"],
                    "archival_representation": "input_binding",
                    "codec_semantics": "project_image_codec_processing_equivalence",
                    "decoder": decoder,
                    "upstream_decoder": (prefix_checkpoint["result_metadata"].get("execution_input") or {}).get("decoder") if prefix_checkpoint else None,
                    "source_frame_count_reported": count or None,
                    "decoder_frame_population": "retained_producer_coverage" if reuse else "contiguous_successful_reads_to_first_failure",
                    "source_frame_count_evidence": json_ready(frame_count_evidence),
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
                producer_checkpoint(force=True)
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
                projected = review_projection.project_checkpoint(
                    project_id=project_id, checkpoint_id=saved["id"],
                    worker_id=str(job["_worker_id"]), lease_token=str(job["_lease_token"]),
                    ml_handoff_id=None if ml_handoff is None else ml_handoff["id"],
                )
                ml_observation_count += int(projected["observation_count"])
                checkpoint_id, published_count = str(saved["id"]), len(products)
                # Neither the suspended producer nor the ML consumer retains a
                # whole completed frame or its candidates/masks. The decoder's
                # correction cache owns only its still-needed source window.
                del result, corrections, products
                del image, support, retained_products
                loaded_prefix = None
                if ml_capacity is not None:
                    ml_capacity.check(project_id=project_id)
                yield index, checkpoint_id, published_count
                del saved
        finally:
            close = getattr(frames, "close", None)
            if close:
                close()
    try:
        produced = produce_checkpoints()
        try:
            for _, checkpoint_id, published_count in produced:
                frame_count += 1
                product_count += published_count
                latest_checkpoint = checkpoint_id
        finally:
            close = getattr(produced, "close", None)
            if close:
                close()

        if _stat(path) != source_stat["root"]:
            raise ValueError(
                "Source changed during processing; previous complete checkpoints remain preserved."
            )
        progress.total = frame_count
        decoded_source_frame_count = int(
            frame_count_evidence.get("source_frame_count_decoded", frame_count)
        )
        mismatch = bool(count and count != decoded_source_frame_count)
        if str(asset["kind"]) == "video":
            frame_count_evidence.update(
                {
                    "source_frame_count_decoded": decoded_source_frame_count,
                    "frame_count_mismatch": mismatch,
                }
            )
        warnings = list(frame_count_evidence.get("warnings") or [])
        if str(asset["kind"]) == "video" and frame_count == 0:
            if decoded_source_frame_count and decoded_source_frame_count < window:
                warnings.append(
                    "Only "
                    f"{decoded_source_frame_count} contiguous source frames decoded, fewer "
                    f"than the configured correction window of {window}; no correction window "
                    "was shrunk or invented, so no valid output frames were produced."
                )
            elif not warnings:
                warnings.append(
                    "No decodable source frames were available; no valid output frames were produced."
                )
            frame_count_evidence["warnings"] = warnings
            frame_count_evidence["valid_output_population"] = 0
        outcome = {
            "execution_contract": CONTRACT,
            "preset_revision_id": snapshot["preset_revision_id"],
            "frame_count": frame_count,
            "source_frame_count_reported": count or None,
            "source_frame_count_decoded": decoded_source_frame_count,
            "frame_count_completion_basis": frame_count_evidence.get(
                "frame_count_completion_basis", "opencv_first_decoder_eof"
            ),
            "frame_count_mismatch": mismatch,
            "source_completeness": frame_count_evidence.get(
                "source_completeness", "not_inferred_from_container_header"
            ),
            "source_frame_count_evidence": json_ready(frame_count_evidence),
            "warnings": warnings,
            "valid_output_population": frame_count,
            "completion": (
                "completed_with_warning_no_valid_outputs"
                if str(asset["kind"]) == "video" and frame_count == 0
                else "completed"
            ),
            "product_count": product_count,
            "latest_checkpoint_id": latest_checkpoint,
            "stage_fingerprints": stage_keys if uniform_stage_keys else None,
            "reused_stages": _reused_stages(reuse),
            "executed_stages": [stage for stage in ("preprocessing", "segmentation", "roi_refinement")
                                if stage in settings and stage not in _reused_stages(reuse)
                                ],
            "reused_frame_count": frame_count if reuse else 0,
            "executed_frame_count": frame_count,
        }
        if ml_handoff is not None:
            handoff = _close_ml_handoff(
                context=context, project_id=project_id, handoff_id=str(ml_handoff["id"]),
                request_job_id=str(job["id"]), job=job,
                expected_checkpoint_count=frame_count,
                expected_observation_count=ml_observation_count,
            )
            outcome["ml_evidence"] = _ml_handoff_outcome(settings["ml_evidence"], handoff)
        else:
            outcome["ml_evidence"] = {"enabled": False, "status": "not_required"}
        progress.finish(
            completed=frame_count, secondary={"products": product_count},
            message=f"Finished applying preset {snapshot['name']}",
        )
        return outcome
    finally:
        # The frame iterator is closed in the nested publication loop.  This
        # outer boundary intentionally remains so failures leave the durable
        # ML handoff open for the dispatcher to resume from committed units.
        pass


def _reused_stages(reuse: Mapping[str, Any] | None) -> list[str]:
    if not reuse:
        return []
    stages = ["preprocessing", "segmentation", "roi_refinement"]
    return stages[:stages.index(reuse["through_stage"]) + 1]


def _pinned_ml_target(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the immutable target consumed by the separate ML worker.

    Evidence must remain attributable to the exact recipe settings and model,
    even when a later preset revision changes the project's production target.
    """
    settings = dict(snapshot.get("settings") or {})
    stage = dict(settings.get("ml_evidence") or {})
    if not stage.get("enabled"):
        return None
    return {
        "model_ref": stage["model_ref"],
        "model_fingerprint_sha256": stage["model_fingerprint_sha256"],
        "preset_revision_id": str(snapshot["preset_revision_id"]),
        "recipe_hash": str(snapshot["config_hash"]),
        "crop_policy": CLASSIFICATION_CROP_POLICY,
        "settings": json_ready(settings),
    }


def _open_ml_handoff(
    *, context: AppContext, project_id: str, producer_job_id: str,
    request_job_id: str, job: Mapping[str, Any], snapshot: Mapping[str, Any],
) -> dict[str, Any] | None:
    target = _pinned_ml_target(snapshot)
    if target is None:
        return None
    from ..storage.preset_ml_handoffs import PresetMlHandoffRepository

    return PresetMlHandoffRepository(context.repository).open_handoff(
        project_id=project_id, producer_job_id=producer_job_id,
        request_job_id=request_job_id, worker_id=str(job["_worker_id"]),
        lease_token=str(job["_lease_token"]), pinned_target=target,
    )


def _close_ml_handoff(
    *, context: AppContext, project_id: str, handoff_id: str, request_job_id: str,
    job: Mapping[str, Any], expected_checkpoint_count: int,
    expected_observation_count: int,
) -> dict[str, Any]:
    from ..storage.preset_ml_handoffs import PresetMlHandoffRepository

    return PresetMlHandoffRepository(context.repository).close_handoff(
        project_id=project_id, handoff_id=handoff_id, request_job_id=request_job_id,
        worker_id=str(job["_worker_id"]), lease_token=str(job["_lease_token"]),
        expected_checkpoint_count=expected_checkpoint_count,
        expected_observation_count=expected_observation_count,
    )


def _ml_handoff_outcome(stage: Mapping[str, Any], handoff: Mapping[str, Any]) -> dict[str, Any]:
    """Expose CPU completion honestly without conflating it with ML completion."""
    status = str(handoff.get("status") or "pending")
    if status in {"open", "closed"}:
        status = "pending"
    return {
        **dict(stage),
        "status": status,
        "handoff_id": str(handoff["id"]),
        "consumer_job_id": (
            None if handoff.get("consumer_job_id") is None else str(handoff["consumer_job_id"])
        ),
        "inference_run_id": (
            None if handoff.get("inference_run_id") is None else str(handoff["inference_run_id"])
        ),
    }


def _input_decoder(checkpoint: Mapping[str, Any] | None) -> dict[str, Any]:
    if checkpoint is None:
        return {"name": "OpenCV", "version": cv2.__version__}
    binding = checkpoint["input_binding"]
    return {
        "name": "Pelagia scientific-array decoder",
        "encoding": binding["encoding"], "format": binding["format"],
        "payload_sha256": binding["source_metadata"]["payload_sha256"],
    }


def _execute_reused_analysis(job, context, progress, path, source_stat, service):
    """Consume a frozen retained ROI population without recreating its records."""
    body = job["payload"]["registered_preset_recipe"]
    reuse, snapshot = body["reuse"], body["preset"]
    project_id, job_id = str(job["project_id"]), str(job["id"])
    producer = context.repository.get_job(reuse["producer_job_id"], project_id=project_id)
    if producer is None:
        raise ValueError("Reused analysis is unavailable in this project.")
    source_result = producer.get("result") or {}
    outcome = {key: source_result[key] for key in (
        "source_frame_count_reported", "source_frame_count_decoded",
        "frame_count_completion_basis", "frame_count_mismatch", "source_completeness",
        "source_frame_count_evidence", "warnings", "completion", "valid_output_population",
    ) if key in source_result}
    outcome.update({
        "execution_contract": CONTRACT, "preset_revision_id": snapshot["preset_revision_id"],
        "frame_count": reuse["frame_count"], "product_count": reuse["product_count"],
        "generation_id": reuse["generation_id"], "reused_stages": _reused_stages(reuse),
        "executed_stages": [], "reused_frame_count": reuse["frame_count"],
        "executed_frame_count": 0, "reused_from_job_id": reuse["producer_job_id"],
    })
    progress.total = int(reuse["frame_count"])
    ml = snapshot["settings"].get("ml_evidence") or {}
    if ml.get("enabled") and reuse.get("evidence_run_id"):
        outcome["ml_evidence"] = {
            **ml, "status": "complete", "inference_run_id": str(reuse["evidence_run_id"]),
        }
        outcome["reused_stages"].append("ml_evidence")
    elif ml.get("enabled"):
        # The reused immutable population is already complete and Review-ready.
        # Attach it to a new model-pinned handoff rather than decoding it under
        # this CPU lease or tying an Oracle outage to a scientific CPU rerun.
        handoff = _open_ml_handoff(
            context=context, project_id=project_id,
            producer_job_id=str(reuse["producer_job_id"]), request_job_id=job_id,
            job=job, snapshot=snapshot,
        )
        assert handoff is not None
        # ``open_handoff`` attaches the immutable producer's already-projected
        # checkpoints in the same transaction that creates the handoff.  Do not
        # re-project them under this consumer's lease: that would incorrectly
        # fence against the old producer job.
        attached = int(reuse["frame_count"])
        handoff = _close_ml_handoff(
            context=context, project_id=project_id, handoff_id=str(handoff["id"]),
            request_job_id=job_id, job=job, expected_checkpoint_count=attached,
            expected_observation_count=int(reuse["observation_count"]),
        )
        outcome["ml_evidence"] = _ml_handoff_outcome(ml, handoff)
        if outcome["ml_evidence"]["status"] == "complete":
            outcome["reused_stages"].append("ml_evidence")
    else:
        outcome["ml_evidence"] = {"enabled": False, "status": "not_required"}
    if source_revision(path, str(body["asset"]["kind"])) != source_stat:
        raise ValueError("Registered source changed while its retained analysis was reused.")
    progress.finish(completed=int(reuse["frame_count"]), message="Reused retained ROI results")
    return outcome
