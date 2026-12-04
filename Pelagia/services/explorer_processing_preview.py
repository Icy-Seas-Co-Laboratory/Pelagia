"""Bounded, storage-free execution for Explorer processing previews.

The API process authorizes a registered source and an immutable preset before
this module starts a child.  The child receives only that read-only descriptor
and a normalized recipe: it has no application context, database handle,
storage client, or inherited Pelagia credentials.  This is process isolation
for trusted Pelagia algorithms, not a general OS security sandbox.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID

import psutil

from ..services.source_explorer_preview import (
    ResolvedExplorerSource,
    SourceExplorerPreviewService,
)
from ..utils.serialization import json_ready
from ..workers.memory import available_memory
from .explorer_ram_runtime import (
    ExplorerRuntimeScope,
    ExplorerSessionBusy,
    ExplorerSessionWorker,
    explorer_ram_runtime,
)


MAX_INPUT_BYTES = 256 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_STAGE_BYTES = 32 * 1024 * 1024
MAX_ARRAY_BYTES = 192 * 1024 * 1024
MAX_CANDIDATES = None
WALL_CLOCK_SECONDS = 12.0
MAX_CONCURRENT_PREVIEWS = 2
# This is a parent-polled operational guard, not an OS-enforced memory
# sandbox.  Core array budgets bound expected scientific buffers separately.
MAX_CHILD_RSS_BYTES = 1 * 1024 * 1024 * 1024
# Admission reserves the bounded arrays, rendered response, and native decode
# headroom for every active child.  RSS remains a separate parent-polled guard.
MIN_AVAILABLE_BYTES = 256 * 1024 * 1024
CHILD_MEMORY_RESERVATION_BYTES = MAX_ARRAY_BYTES + MAX_RESPONSE_BYTES + 256 * 1024 * 1024


class ExplorerPreviewError(ValueError):
    """The requested bounded preview cannot be run."""


class ExplorerPreviewBusy(ExplorerPreviewError):
    """All bounded interactive preview slots are currently in use."""


class ExplorerPreviewTimedOut(ExplorerPreviewError):
    """The bounded child did not finish before its deadline."""


@dataclass(frozen=True, slots=True)
class PreparedExplorerPreview:
    """Authorized recipe document plus its running isolated child."""

    process: "ExplorerPreviewProcess"
    provenance: dict[str, Any]
    warnings: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class AuthorizedExplorerCorrectionInput:
    """Project-scoped support frames passed to the credential-free child."""

    method: str
    support_sources: tuple[ResolvedExplorerSource, ...]
    expectations: tuple[dict[str, Any], ...]
    flatfield_axis: int | None = None
    binding_mode: str = "explicit_support_frames"
    requested_window_size: int | None = None
    actual_window_start: int | None = None
    actual_window_end: int | None = None


_slots = threading.BoundedSemaphore(MAX_CONCURRENT_PREVIEWS)
_memory_reservation_lock = threading.Lock()
_reserved_preview_memory_bytes = 0


def _reserve_preview_memory() -> int:
    """Reserve operational headroom without claiming an OS memory sandbox."""
    global _reserved_preview_memory_bytes
    with _memory_reservation_lock:
        available = available_memory().available_bytes
        required = (
            MIN_AVAILABLE_BYTES + CHILD_MEMORY_RESERVATION_BYTES
            + _reserved_preview_memory_bytes + explorer_ram_runtime.resident_bytes()
        )
        if available < required:
            raise ExplorerPreviewBusy(
                "Explorer preview is waiting for available memory; try again after active work completes."
            )
        _reserved_preview_memory_bytes += CHILD_MEMORY_RESERVATION_BYTES
    return CHILD_MEMORY_RESERVATION_BYTES


def _release_preview_memory(value: int) -> None:
    global _reserved_preview_memory_bytes
    with _memory_reservation_lock:
        _reserved_preview_memory_bytes = max(0, _reserved_preview_memory_bytes - value)


def _worker_environment() -> dict[str, str]:
    """Allow only runtime basics required by the CPU scientific child."""
    allowed = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "WINDIR") if key in os.environ}
    allowed.update({
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "OPENCV_FOR_THREADS_NUM": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    return allowed


@dataclass(slots=True)
class ExplorerPreviewProcess:
    """One reaped child and its bounded stdout reader."""

    process: subprocess.Popen[bytes]
    _reader: threading.Thread
    _output: bytearray
    _read_error: list[BaseException]
    _writer: threading.Thread
    _write_error: list[BaseException]
    _started: float
    _reservation_bytes: int
    _session_worker: ExplorerSessionWorker | None = None
    _session_cache_lost: bool = False
    _session_status: str | None = None
    _released: bool = False

    def poll(self) -> dict[str, Any] | None:
        if self._reader.is_alive():
            return None
        self._reader.join()
        if len(self._output) > MAX_RESPONSE_BYTES:
            self.cancel()
            raise ExplorerPreviewError("Explorer preview response exceeded its 64 MiB transport budget.")
        return self._finish()

    def deadline_exceeded(self) -> bool:
        return time.monotonic() - self._started > WALL_CLOCK_SECONDS

    def rss_exceeded(self) -> bool:
        """Return whether the child exceeds the operational RSS guard."""
        try:
            return psutil.Process(self.process.pid).memory_info().rss > MAX_CHILD_RSS_BYTES
        except psutil.Error:
            return False

    def cancel(self) -> None:
        if self._released:
            return
        try:
            # A writer may hold the buffered stdin lock while a child is stuck
            # before reading.  Kill first so its write gets EPIPE; closing
            # first can block behind that lock and prevent cancellation.
            if self._session_worker is not None:
                explorer_ram_runtime.evict(self._session_worker)
            elif self.process.poll() is None:
                self.process.kill()
            if self.process.stdin is not None:
                try:
                    self.process.stdin.close()
                except (OSError, ValueError):
                    pass
            self._reader.join(timeout=1)
            self._writer.join(timeout=1)
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                # Killing/reaping is best effort on cancellation.  Capacity
                # must never stay stuck because an OS process is slow to reap.
                pass
        finally:
            self._release()

    def _finish(self) -> dict[str, Any]:
        self._writer.join(timeout=1)
        if self._session_worker is not None:
            return self._finish_persistent()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.cancel()
            raise ExplorerPreviewTimedOut("Explorer preview child did not exit after its response.")
        self._release()
        if self._read_error or self._write_error:
            cause = (self._read_error or self._write_error)[0]
            raise ExplorerPreviewError("Explorer preview transport failed.") from cause
        if self.process.returncode != 0:
            raise ExplorerPreviewError("Explorer preview child exited without a usable result.")
        try:
            message = json.loads(bytes(self._output))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExplorerPreviewError("Explorer preview child returned an invalid response.") from exc
        if not isinstance(message, dict):
            raise ExplorerPreviewError("Explorer preview child returned an invalid response.")
        if message.get("ok") is not True:
            raise ExplorerPreviewError(str(message.get("error") or "Explorer recipe could not run."))
        result = message.get("result")
        if not isinstance(result, dict):
            raise ExplorerPreviewError("Explorer preview child returned no result.")
        return result

    def _finish_persistent(self) -> dict[str, Any]:
        worker = self._session_worker
        assert worker is not None
        if self._read_error or self._write_error:
            cause = (self._read_error or self._write_error)[0]
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError("Explorer preview transport failed.") from cause
        if self.process.poll() is not None and not self._output:
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError("Explorer session worker exited without a usable result.")
        try:
            message = json.loads(bytes(self._output).rstrip(b"\n"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError("Explorer preview child returned an invalid response.") from exc
        if not isinstance(message, dict):
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError("Explorer preview child returned an invalid response.")
        if message.get("ok") is not True:
            # The worker may have computed and installed a new chain before a
            # rendering/serialization failure. Evict it so the parent ledger
            # and reuse claims cannot diverge from worker-owned RAM.
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError(str(message.get("error") or "Explorer recipe could not run."))
        result = message.get("result")
        if not isinstance(result, dict):
            explorer_ram_runtime.evict(worker)
            self._release()
            raise ExplorerPreviewError("Explorer preview child returned no result.")
        resident_bytes = int(result.pop("resident_cache_bytes", 0) or 0)
        explorer_ram_runtime.release(worker, resident_bytes=resident_bytes)
        reuse = dict(result.get("reuse") or {})
        reuse.update({
            "preview_session_id": worker.scope.preview_session_id,
            "runtime_id": explorer_ram_runtime.runtime_id,
            "worker_id": worker.worker_id,
            "cache_lost": self._session_cache_lost,
            "cache_status": self._session_status,
            "topology": "api_process_local_worker_owned",
        })
        result["reuse"] = reuse
        self._release()
        return result

    def _release(self) -> None:
        if not self._released:
            _release_preview_memory(self._reservation_bytes)
            _slots.release()
            self._released = True


class ExplorerProcessingPreviewService:
    """Start an isolated in-memory recipe without durable side effects."""

    def prepare(
        self,
        *,
        context: Any,
        project_id: str,
        registered_asset_id: UUID | str,
        frame_index: int,
        preset_revision_id: UUID | str | None,
        settings_draft: Mapping[str, Any] | None,
        expected_source_array_hash: str | None = None,
        expected_source_revision: Mapping[str, Any] | None = None,
        compatibility_draft: Mapping[str, Any] | None = None,
        user_id: str | None = None,
        preview_session_id: str | None = None,
        authority_id: str | None = None,
        target_stage: str | None = None,
        target_product: str | None = None,
        correction_input: Mapping[str, Any] | None = None,
    ) -> PreparedExplorerPreview:
        """Authorize and normalize in the service layer before child startup."""
        from .processing_presets import (
            PRESET_PIPELINE_VERSION,
            PRESET_SETTINGS_SCHEMA_VERSION,
            ProcessingPresetService,
            normalize_compatibility,
            normalize_preset_settings,
        )
        from .source_explorer_preview import SourceExplorerPreviewService
        from ..storage.processing_presets import ProcessingPresetRepository, preset_config_hash

        if context.repository is None:
            raise ExplorerPreviewError("Explorer preview requires the project repository.")
        source = SourceExplorerPreviewService(context.repository).resolve(
            project_id=project_id,
            registered_asset_id=registered_asset_id,
            frame_index=frame_index,
        )
        revision = None
        compatibility: dict[str, Any] = {}
        if preset_revision_id is not None:
            revision = ProcessingPresetRepository(context.repository).get_revision(
                preset_revision_id, project_id=project_id,
            )
            if revision is None:
                raise KeyError("Processing preset revision unavailable in this project.")
            compatibility = dict(revision["compatibility"])
        compatibility = normalize_compatibility(
            compatibility_draft if compatibility_draft is not None else compatibility
        )
        compatibility_result = ProcessingPresetService(context)._compatibility(
            project_id=project_id,
            asset_ids=[str(registered_asset_id)],
            constraints=compatibility,
        )
        warnings: list[dict[str, Any]] = [
            {
                "code": "declared_compatibility_mismatch",
                "field": str(issue.get("field") or "compatibility"),
                "message": str(issue.get("message") or "Source differs from declared preset compatibility."),
                "actual": issue.get("actual"),
                "allowed": list(issue.get("allowed") or []),
            }
            for issue in compatibility_result["issues"]
        ]
        source_only = target_stage == "source" or target_product == "source"
        if not source_only:
            source_facts = dict(source.asset.get("metadata") or {})
            if source_facts.get("source_scan_mode") not in {"area_scan", "line_scan"}:
                # The current array functions do not consume scan mode. Keep
                # the missing acquisition fact visible, but do not prevent an
                # intentionally exploratory operation. Production preset
                # application remains strict at its own service boundary.
                warnings.append({
                    "code": "missing_acquisition_context",
                    "field": "scan_mode",
                    "message": "Registered source scan mode is missing; preview execution continues because this operation does not consume it.",
                    "actual": source_facts.get("source_scan_mode"),
                    "allowed": ["area_scan", "line_scan"],
                })
            if source_facts.get("source_foreground_polarity") not in {"dark", "bright"}:
                raise ExplorerPreviewError(
                    "Processing preview requires an explicit registered foreground polarity."
                )
        if settings_draft is None and revision is None and not source_only:
            raise ExplorerPreviewError(
                "Explorer preview requires either settings_draft/settings or preset_revision_id."
            )
        settings = (
            normalize_preset_settings(settings_draft, context)
            if settings_draft is not None else (
                dict(revision["settings"]) if revision is not None else {}
            )
        )
        preprocessing_settings = settings.get("preprocessing")
        preprocessing_mode = (
            preprocessing_settings.get("correction_mode")
            if isinstance(preprocessing_settings, Mapping) else None
        )
        if (
            correction_input is None
            and not source_only
            and preprocessing_mode in {"mean_background", "flatfield_profile"}
        ):
            correction_input = {
                "method": preprocessing_mode,
                "window_size": preprocessing_settings.get("correction_window_size", 1),
            }
        authorized_correction = self._authorize_correction_input(
            context=context,
            project_id=project_id,
            source=source,
            settings=settings,
            correction_input=correction_input,
        )
        if authorized_correction is not None:
            expected_scan_mode = (
                "area_scan" if authorized_correction.method == "mean_background" else "line_scan"
            )
            observed_sources = (("source", source),) + tuple(
                (f"correction_input.support_frames[{index}]", support)
                for index, support in enumerate(authorized_correction.support_sources)
            )
            warned_identities: set[str] = set()
            for field, observed in observed_sources:
                # Acquisition facts belong to the asset. A correction window
                # should not repeat the same applicability warning per frame.
                observed_identity = str(observed.asset.get("id"))
                if observed_identity in warned_identities:
                    continue
                warned_identities.add(observed_identity)
                actual_scan_mode = dict(observed.asset.get("metadata") or {}).get("source_scan_mode")
                if actual_scan_mode in {"area_scan", "line_scan"} and actual_scan_mode != expected_scan_mode:
                    warnings.append({
                        "code": "correction_applicability",
                        "field": f"{field}.scan_mode",
                        "message": (
                            f"{authorized_correction.method} is normally used with "
                            f"{expected_scan_mode.replace('_', ' ')} sources; Explorer will run the "
                            "explicit experiment binding anyway."
                        ),
                        "actual": actual_scan_mode,
                        "allowed": [expected_scan_mode],
                    })
        # Fail before starting a child or decoding a source when a recipe
        # needs artifact bindings that this initial memory-only adapter cannot
        # supply (for example a correction field or external Oracle backend).
        from ..processing.memory_recipe import memory_recipe_capabilities
        product_stage = {
            "source": "source", "preprocessed": "preprocessing",
            "threshold_mask": "segmentation", "augmented_mask": "segmentation",
            "candidates": "segmentation", "segmentation_frame": "segmentation",
            "refined_mask": "roi_refinement",
            "refinements": "roi_refinement",
        }
        resolved_target = target_stage or product_stage.get(target_product or "") or (
            "roi_refinement" if "roi_refinement" in settings else
            "segmentation" if "segmentation" in settings else "preprocessing"
        )
        stage_order = {"source": 0, "preprocessing": 1, "segmentation": 2, "roi_refinement": 3}
        unsupported = [
            item for item in memory_recipe_capabilities(
                settings,
                correction_artifacts_bound=authorized_correction is not None,
            )
            if not item.get("supported")
            and stage_order.get(str(item.get("stage")), 99) <= stage_order.get(resolved_target, -1)
        ]
        if unsupported:
            raise ExplorerPreviewError("; ".join(
                str(item.get("reason") or item["stage"]) for item in unsupported
            ))
        pipeline_version = (
            str(revision["pipeline_version"]) if revision is not None else PRESET_PIPELINE_VERSION
        )
        schema_version = (
            str(revision["settings_schema_version"])
            if revision is not None else PRESET_SETTINGS_SCHEMA_VERSION
        )
        provenance = {
            "preset_revision_id": None if revision is None else str(revision["id"]),
            "stored_revision_config_hash": None if revision is None else str(revision["config_hash"]),
            "settings_hash": preset_config_hash(
                pipeline_version=pipeline_version,
                settings_schema_version=schema_version,
                settings=settings,
                compatibility=compatibility,
            ),
            "draft": settings_draft is not None,
            "pipeline_version": pipeline_version,
            "settings_schema_version": schema_version,
            "resolved_settings": settings,
            "compatibility": compatibility,
        }
        return PreparedExplorerPreview(
            process=self.start(
                source=source, settings=settings, provenance=provenance,
                expected_source_array_hash=expected_source_array_hash,
                expected_source_revision=expected_source_revision,
                user_id=user_id, project_id=project_id,
                authority_id=authority_id,
                preview_session_id=preview_session_id,
                target_stage=target_stage, target_product=target_product,
                correction_input=authorized_correction,
            ),
            provenance=provenance,
            warnings=tuple(warnings),
        )

    def start(
        self,
        *,
        source: ResolvedExplorerSource,
        settings: Mapping[str, Any],
        provenance: Mapping[str, Any],
        expected_source_array_hash: str | None = None,
        expected_source_revision: Mapping[str, Any] | None = None,
        user_id: str | None = None,
        project_id: str | None = None,
        preview_session_id: str | None = None,
        authority_id: str | None = None,
        target_stage: str | None = None,
        target_product: str | None = None,
        render_max_edge: int | None = None,
        correction_input: AuthorizedExplorerCorrectionInput | None = None,
    ) -> ExplorerPreviewProcess:
        if not _slots.acquire(blocking=False):
            raise ExplorerPreviewBusy("Explorer preview capacity is full; wait for an active preview to finish.")
        reservation = 0
        try:
            reservation = _reserve_preview_memory()
            document = {
                "source": {
                    "path": str(source.path),
                    "asset": json_ready(source.asset),
                    "frame_index": source.frame_index,
                },
                "settings": dict(settings),
                "provenance": dict(provenance),
                "expectations": {
                    "source_array_hash": expected_source_array_hash,
                    "source_revision": dict(expected_source_revision) if expected_source_revision is not None else None,
                },
                "execution": {
                    "target_stage": target_stage,
                    "target_product": target_product,
                    "render_max_edge": render_max_edge,
                },
                "correction_input": (
                    None
                    if correction_input is None
                    else {
                        "method": correction_input.method,
                        "flatfield_axis": correction_input.flatfield_axis,
                        "selection": {
                            "mode": correction_input.binding_mode,
                            "requested_window_size": correction_input.requested_window_size,
                            "actual_start_frame": correction_input.actual_window_start,
                            "actual_end_frame": correction_input.actual_window_end,
                            "actual_frame_count": len(correction_input.support_sources),
                        },
                        "support_frames": [
                            {
                                "source": {
                                    "path": str(support.path),
                                    "asset": json_ready(support.asset),
                                    "frame_index": support.frame_index,
                                },
                                "expectations": dict(expectations),
                            }
                            for support, expectations in zip(
                                correction_input.support_sources,
                                correction_input.expectations,
                                strict=True,
                            )
                        ],
                    }
                ),
                "limits": {
                    "max_array_bytes": MAX_ARRAY_BYTES,
                    "max_stage_bytes": MAX_STAGE_BYTES,
                    "max_response_bytes": MAX_RESPONSE_BYTES,
                    "max_candidates": MAX_CANDIDATES,
                },
            }
            encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(encoded) > MAX_INPUT_BYTES:
                raise ExplorerPreviewError("Explorer preview request exceeded its 1 MiB control-message budget.")
            started = time.monotonic()
            session_worker = None
            cache_lost = False
            session_status = None
            if preview_session_id is not None:
                if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", preview_session_id):
                    raise ExplorerPreviewError(
                        "preview_session_id must be 1-128 opaque URL-safe characters."
                    )
                if not authority_id or not user_id or not project_id:
                    raise ExplorerPreviewError(
                        "A preview session requires application, user, and project scope."
                    )
                try:
                    session_worker, cache_lost, session_status = explorer_ram_runtime.acquire(
                        ExplorerRuntimeScope(
                            authority_id=str(authority_id),
                            user_id=str(user_id), project_id=str(project_id),
                            preview_session_id=preview_session_id,
                        ),
                        cwd=Path(__file__).resolve().parents[2],
                        environment=_worker_environment(),
                    )
                except ExplorerSessionBusy as exc:
                    raise ExplorerPreviewBusy(str(exc)) from exc
                process = session_worker.process
            else:
                process = subprocess.Popen(
                    [sys.executable, "-m", "Pelagia.services.explorer_preview_worker"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=str(Path(__file__).resolve().parents[2]),
                    env=_worker_environment(),
                )
            assert process.stdout is not None
            output = bytearray()
            errors: list[BaseException] = []
            write_errors: list[BaseException] = []

            def read_bounded() -> None:
                try:
                    chunk = (
                        process.stdout.readline(MAX_RESPONSE_BYTES + 2)
                        if session_worker is not None
                        else process.stdout.read(MAX_RESPONSE_BYTES + 1)
                    )
                    output.extend(chunk)
                except BaseException as exc:  # reader must report through the owner
                    errors.append(exc)

            reader = threading.Thread(target=read_bounded, name="pelagia-explorer-preview-reader", daemon=True)
            reader.start()
            assert process.stdin is not None

            def write_control() -> None:
                try:
                    assert process.stdin is not None
                    process.stdin.write(encoded + (b"\n" if session_worker is not None else b""))
                    if session_worker is not None:
                        process.stdin.flush()
                    else:
                        process.stdin.close()
                except BaseException as exc:
                    write_errors.append(exc)

            writer = threading.Thread(target=write_control, name="pelagia-explorer-preview-writer", daemon=True)
            writer.start()
            return ExplorerPreviewProcess(
                process, reader, output, errors, writer, write_errors, started, reservation,
                session_worker, cache_lost, session_status,
            )
        except Exception:
            if "session_worker" in locals() and session_worker is not None:
                explorer_ram_runtime.evict(session_worker)
            elif "process" in locals() and process.poll() is None:
                process.kill()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            if reservation:
                _release_preview_memory(reservation)
            _slots.release()
            raise

    @staticmethod
    def _authorize_correction_input(
        *,
        context: Any,
        project_id: str,
        source: ResolvedExplorerSource,
        settings: Mapping[str, Any],
        correction_input: Mapping[str, Any] | None,
    ) -> AuthorizedExplorerCorrectionInput | None:
        """Resolve every auxiliary frame through the same project boundary as the source."""
        preprocessing = settings.get("preprocessing")
        mode = preprocessing.get("correction_mode") if isinstance(preprocessing, Mapping) else None
        if correction_input is None:
            return None
        if not isinstance(correction_input, Mapping):
            raise ExplorerPreviewError("correction_input must be an object.")
        unknown = sorted(
            set(correction_input) - {"method", "support_frames", "flatfield_axis", "window_size"}
        )
        if unknown:
            raise ExplorerPreviewError(
                "Unsupported correction_input field(s): " + ", ".join(unknown) + "."
            )
        method = correction_input.get("method")
        if method not in {"mean_background", "flatfield_profile"}:
            raise ExplorerPreviewError(
                "correction_input.method must be mean_background or flatfield_profile."
            )
        if method != mode:
            raise ExplorerPreviewError(
                "correction_input.method must match settings.preprocessing.correction_mode."
            )
        support_frames = correction_input.get("support_frames")
        window_size = correction_input.get("window_size")
        if (support_frames is None) == (window_size is None):
            raise ExplorerPreviewError(
                "correction_input must choose either window_size or support_frames, not both."
            )
        axis = correction_input.get("flatfield_axis")
        if window_size is not None:
            if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size < 1:
                raise ExplorerPreviewError("correction_input.window_size must be a positive integer.")
            configured_window = preprocessing.get("correction_window_size", 1)
            if window_size != configured_window:
                raise ExplorerPreviewError(
                    "correction_input.window_size must match settings.preprocessing.correction_window_size."
                )
            if axis is not None:
                raise ExplorerPreviewError(
                    "A centered correction window uses the project flatfield axis; omit flatfield_axis."
                )
            if method == "flatfield_profile":
                axis = int(context.config.processing.flatfield.flatfield_axis)
                if axis not in {0, 1}:
                    raise ExplorerPreviewError("The configured production flatfield axis must be 0 or 1.")
            else:
                axis = None
            sources = SourceExplorerPreviewService.centered_window(
                source,
                window_size=window_size,
            )
            return AuthorizedExplorerCorrectionInput(
                method=str(method),
                support_sources=sources,
                expectations=tuple({} for _ in sources),
                flatfield_axis=axis,
                binding_mode="centered_window",
                requested_window_size=window_size,
                actual_window_start=sources[0].frame_index,
                actual_window_end=sources[-1].frame_index,
            )

        if method == "flatfield_profile":
            if isinstance(axis, bool) or axis not in {0, 1}:
                raise ExplorerPreviewError(
                    "Legacy explicit flatfield support requires flatfield_axis 0 or 1."
                )
            axis = int(axis)
        elif axis is not None:
            raise ExplorerPreviewError(
                "correction_input.flatfield_axis is only valid for flatfield_profile."
            )
        if not isinstance(support_frames, list) or not support_frames:
            raise ExplorerPreviewError(
                "correction_input.support_frames must contain at least one explicit frame."
            )
        resolver = SourceExplorerPreviewService(context.repository)
        sources: list[ResolvedExplorerSource] = []
        expectations: list[dict[str, Any]] = []
        identities: set[tuple[str, int]] = set()
        for index, value in enumerate(support_frames):
            if not isinstance(value, Mapping):
                raise ExplorerPreviewError(
                    f"correction_input.support_frames[{index}] must be an object."
                )
            unknown_ref = sorted(set(value) - {
                "registered_asset_id", "frame_index", "expected_source_array_hash",
                "expected_source_revision",
            })
            if unknown_ref:
                raise ExplorerPreviewError(
                    f"Unsupported correction support-frame field(s): {', '.join(unknown_ref)}."
                )
            try:
                asset_id = str(UUID(str(value.get("registered_asset_id"))))
            except (TypeError, ValueError) as exc:
                raise ExplorerPreviewError(
                    f"correction_input.support_frames[{index}].registered_asset_id must be a UUID."
                ) from exc
            frame_index = value.get("frame_index")
            if isinstance(frame_index, bool) or not isinstance(frame_index, int):
                raise ExplorerPreviewError(
                    f"correction_input.support_frames[{index}].frame_index must be an integer."
                )
            identity = (asset_id, frame_index)
            if identity in identities:
                raise ExplorerPreviewError(
                    "correction_input.support_frames must not contain duplicate frames."
                )
            identities.add(identity)
            sources.append(resolver.resolve(
                project_id=project_id,
                registered_asset_id=asset_id,
                frame_index=frame_index,
            ))
            expected_hash = value.get("expected_source_array_hash")
            if expected_hash is not None and (
                not isinstance(expected_hash, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None
            ):
                raise ExplorerPreviewError(
                    f"correction_input.support_frames[{index}].expected_source_array_hash "
                    "must be a lowercase SHA-256 digest."
                )
            expected_revision = value.get("expected_source_revision")
            if expected_revision is not None and not isinstance(expected_revision, Mapping):
                raise ExplorerPreviewError(
                    f"correction_input.support_frames[{index}].expected_source_revision must be an object."
                )
            expectations.append({
                "source_array_hash": expected_hash,
                "source_revision": (
                    dict(expected_revision) if isinstance(expected_revision, Mapping) else None
                ),
            })
        return AuthorizedExplorerCorrectionInput(
            method=str(method),
            support_sources=tuple(sources),
            expectations=tuple(expectations),
            flatfield_axis=axis,
        )
