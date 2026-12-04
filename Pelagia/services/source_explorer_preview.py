"""Read-only Explorer previews of one registered source image or video frame.

This deliberately does not reuse the live-frame sandbox: an Explorer source
preview is decoded from the immutable registered source and is never promoted
to a frame, a product, or a job input.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator
from uuid import UUID

import cv2
import numpy as np

from ..domain import AssetKind
from ..processing.ingest import list_image_frame_files


# These are refusal limits, never implicit scientific resampling parameters.
# A caller must choose a different source/explicit rendering workflow if its
# full-resolution display representation exceeds one of these limits.
MAX_FRAME_INDEX = 100_000
MAX_DECODED_PIXELS = 32_000_000
MAX_DISPLAY_PNG_BYTES = 32 * 1024 * 1024
MAX_SEQUENCE_FILES = 100_000


class SourceExplorerPreviewError(ValueError):
    """A registered source cannot safely provide the requested preview."""


class SourceExplorerPreviewNotFound(SourceExplorerPreviewError):
    """The asset is unavailable to this project (intentionally non-specific)."""


@dataclass(frozen=True, slots=True)
class ResolvedExplorerSource:
    """Server-authorized immutable source descriptor for a bounded reader.

    This descriptor is deliberately not an HTTP contract.  The Explorer
    processing sandbox receives it only after the API has project-scoped the
    raw-asset record, and it contains no repository, credentials, or storage
    client.  The reader opens the path read-only inside its cancellable child.
    """

    path: Path
    asset: dict[str, Any]
    frame_index: int


@dataclass(frozen=True, slots=True)
class SourceExplorerPreview:
    data_url: str
    source: dict[str, Any]
    preview_capabilities: dict[str, bool]

    def view(self) -> dict[str, Any]:
        return {
            "data_url": self.data_url,
            "source": self.source,
            "preview_capabilities": self.preview_capabilities,
        }


class SourceExplorerPreviewService:
    """Decode exactly one bounded source image without mutating Pelagia state."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    def preview(
        self, *, project_id: UUID | str, registered_asset_id: UUID | str, frame_index: int = 0,
    ) -> dict[str, Any]:
        source = self.resolve(
            project_id=project_id,
            registered_asset_id=registered_asset_id,
            frame_index=frame_index,
        )
        image, resolved_index, frame_count = self.decode(source)
        source_view = self.describe(source, image=image, frame_index=resolved_index, frame_count=frame_count)
        encoded = self._encode_display_png(image)
        return SourceExplorerPreview(
            data_url="data:image/png;base64," + base64.b64encode(encoded).decode("ascii"),
            source=source_view,
            # The source can feed the in-memory recipe sandbox.  Whether a
            # particular recipe can run still depends on its artifact bindings
            # and algorithm availability, which the processing-preview route
            # reports explicitly.
            preview_capabilities={"raw": True, "advanced": True},
        ).view()

    def resolve(
        self, *, project_id: UUID | str, registered_asset_id: UUID | str, frame_index: int = 0,
    ) -> ResolvedExplorerSource:
        """Authorize one registered source without decoding it in the API process."""
        if isinstance(frame_index, bool) or not isinstance(frame_index, int) or not 0 <= frame_index <= MAX_FRAME_INDEX:
            raise SourceExplorerPreviewError(
                f"frame_index must be an integer between 0 and {MAX_FRAME_INDEX}."
            )
        project = str(UUID(str(project_id)))
        asset = self.repository.get_asset(str(UUID(str(registered_asset_id))), project_id=project)
        if asset is None:
            raise SourceExplorerPreviewNotFound("Registered asset is unavailable in this project.")
        metadata = dict(asset.get("metadata") or {})
        # Assets registered before the v2 Import workflow do not have its
        # request-id marker. The durable, project-scoped raw-assets record is
        # the registration authority; Explorer must not require processing or
        # a particular registration UI generation to inspect its source.
        if isinstance(metadata.get("asset_archive"), dict):
            raise SourceExplorerPreviewNotFound("Registered asset is unavailable in this project.")

        source_path = self._registered_path(asset, kind=str(asset.get("kind") or ""))
        return ResolvedExplorerSource(path=source_path, asset=dict(asset), frame_index=frame_index)

    @classmethod
    def centered_window(
        cls, source: ResolvedExplorerSource, *, window_size: int,
    ) -> tuple[ResolvedExplorerSource, ...]:
        """Resolve a fixed-width window centered on a frame, shifting at edges.

        Interior even widths intentionally include one additional later frame.
        A source shorter than the requested window is refused rather than
        shortening or repeating frames, so every correction has one explicit
        population size.
        """
        if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size < 1:
            raise SourceExplorerPreviewError("correction window_size must be a positive integer.")
        frame_count = cls.frame_count(source)
        if source.frame_index >= frame_count:
            raise SourceExplorerPreviewError(
                "The current registered source frame is outside the available frame count."
            )
        if frame_count < window_size:
            raise SourceExplorerPreviewError(
                f"Registered source has {frame_count} frames, fewer than the requested "
                f"correction window of {window_size}."
            )
        left = (window_size - 1) // 2
        right = window_size - 1 - left
        start = source.frame_index - left
        end = source.frame_index + right
        if start < 0:
            end -= start
            start = 0
        if end >= frame_count:
            start -= end - (frame_count - 1)
            end = frame_count - 1
        return tuple(
            ResolvedExplorerSource(
                path=source.path,
                asset=dict(source.asset),
                frame_index=index,
            )
            for index in range(start, end + 1)
        )

    @staticmethod
    def frame_count(source: ResolvedExplorerSource) -> int:
        """Read the bounded source's frame count without materializing frames."""
        kind = str(source.asset.get("kind") or "")
        if kind == AssetKind.IMAGE.value:
            return 1
        if kind == AssetKind.IMAGE_SEQUENCE.value:
            root = source.path if source.path.is_dir() else source.path.parent
            try:
                files = list_image_frame_files(root, recursive=False)
            except (FileNotFoundError, NotADirectoryError) as exc:
                raise SourceExplorerPreviewError(
                    "Registered image-sequence source is no longer available."
                ) from exc
            if len(files) > MAX_SEQUENCE_FILES:
                raise SourceExplorerPreviewError(
                    f"Registered image sequence exceeds the {MAX_SEQUENCE_FILES} file preview bound."
                )
            if not files:
                raise SourceExplorerPreviewError("Registered image sequence has no readable frames.")
            return len(files)
        if kind == AssetKind.VIDEO.value:
            capture = cv2.VideoCapture(str(source.path))
            try:
                if not capture.isOpened():
                    raise SourceExplorerPreviewError("Registered video source could not be opened.")
                count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if count < 1:
                    raise SourceExplorerPreviewError(
                        "Registered video does not report a frame count required for a centered correction window."
                    )
                return count
            finally:
                capture.release()
        raise SourceExplorerPreviewError(
            "Explorer correction windows support registered image, video, and image-sequence assets only."
        )

    @classmethod
    def decode_many(
        cls, sources: tuple[ResolvedExplorerSource, ...] | list[ResolvedExplorerSource],
    ) -> Iterator[tuple[int, tuple[np.ndarray, int, int | None]]]:
        """Decode selected frames from one registered source without scanning the movie."""
        if not sources:
            return
        first = sources[0]
        if any(
            item.path != first.path or str(item.asset.get("id")) != str(first.asset.get("id"))
            for item in sources
        ):
            raise SourceExplorerPreviewError("decode_many requires one registered source asset.")
        indices = sorted({int(item.frame_index) for item in sources})
        kind = str(first.asset.get("kind") or "")
        if kind != AssetKind.VIDEO.value:
            for item in sources:
                yield item.frame_index, cls.decode(item)
            return
        capture = cv2.VideoCapture(str(first.path))
        try:
            if not capture.isOpened():
                raise SourceExplorerPreviewError("Registered video source could not be opened.")
            reported_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            last_index: int | None = None
            for index in indices:
                if reported_count > 0 and index >= reported_count:
                    raise SourceExplorerPreviewError(
                        f"frame_index {index} is outside the registered video frame count ({reported_count})."
                    )
                if last_index is None or index != last_index + 1:
                    if index and not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                        raise SourceExplorerPreviewError(
                            "Registered video source does not support selecting a correction frame."
                        )
                decoded, image = capture.read()
                if not decoded or image is None:
                    raise SourceExplorerPreviewError(
                        "Requested registered video correction frame could not be decoded."
                    )
                value = np.ascontiguousarray(image)
                cls._geometry(value)
                yield index, (value, index, reported_count or None)
                last_index = index
        finally:
            capture.release()

    @classmethod
    def decode(cls, source: ResolvedExplorerSource) -> tuple[np.ndarray, int, int | None]:
        """Read one authorized source frame in the caller's bounded runtime."""
        image, resolved_index, frame_count = cls._decode_one(
            source.path, kind=str(source.asset.get("kind") or ""), frame_index=source.frame_index,
        )
        cls._geometry(image)
        return image, resolved_index, frame_count

    @staticmethod
    def source_snapshot(source: ResolvedExplorerSource) -> dict[str, Any]:
        """Bind a selected source to its observed filesystem revision.

        This cheap change detector is not a verification of the registered
        checksum. Materialized results additionally bind their decoded-array
        hash. Callers compare snapshots around decoding to reject changes
        during a read; they must not call a stat fingerprint a content hash.
        """
        asset = source.asset
        path = source.path
        member = None
        if str(asset.get("kind")) == AssetKind.IMAGE_SEQUENCE.value:
            root = path if path.is_dir() else path.parent
            try:
                files = list_image_frame_files(root, recursive=False)
            except (FileNotFoundError, NotADirectoryError) as exc:
                raise SourceExplorerPreviewError("Registered image-sequence source is no longer available.") from exc
            if len(files) > MAX_SEQUENCE_FILES:
                raise SourceExplorerPreviewError(
                    f"Registered image sequence exceeds the {MAX_SEQUENCE_FILES} file preview bound."
                )
            if source.frame_index >= len(files):
                raise SourceExplorerPreviewError("Requested image-sequence frame is no longer available.")
            path = files[source.frame_index]
            member = path.name
        try:
            stat = path.stat()
        except OSError as exc:
            raise SourceExplorerPreviewError("Selected source content is no longer available.") from exc
        metadata = dict(asset.get("metadata") or {})
        return {
            "registered_asset_id": str(asset["id"]),
            "registered_checksum": str(asset["checksum"]),
            "registered_size_bytes": int(asset["size_bytes"]),
            "frame_index": source.frame_index,
            "selected_member": member,
            "source_scan_mode": metadata.get("source_scan_mode"),
            "source_foreground_polarity": metadata.get("source_foreground_polarity"),
            "line_scan_geometry": metadata.get("line_scan_geometry"),
            "stat": {
                # Nanosecond timestamps and inode IDs can exceed JavaScript's
                # exact integer range. Decimal strings survive browser saves.
                "device": str(stat.st_dev), "inode": str(stat.st_ino),
                "size": str(stat.st_size), "mtime_ns": str(stat.st_mtime_ns),
                "ctime_ns": str(stat.st_ctime_ns),
            },
        }

    @classmethod
    def describe(
        cls,
        source: ResolvedExplorerSource,
        *,
        image: np.ndarray,
        frame_index: int,
        frame_count: int | None,
    ) -> dict[str, Any]:
        """Return source identity and decoded geometry without serializing pixels."""
        asset = source.asset
        source_path = source.path
        source_height, source_width, channels = cls._geometry(image)
        metadata = dict(asset.get("metadata") or {})
        line_geometry = metadata.get("line_scan_geometry")
        return {
            "registered_asset_id": str(asset["id"]),
            "filename": str(asset.get("filename") or source_path.name),
            "kind": str(asset["kind"]),
            "checksum": str(asset["checksum"]),
            "size_bytes": int(asset["size_bytes"]),
            "frame_index": frame_index,
            "frame_count": frame_count,
            "width_px": source_width,
            "height_px": source_height,
            "channels": channels,
            "dtype": str(image.dtype),
            "scan_mode": metadata.get("source_scan_mode"),
            "line_scan_axis": line_geometry.get("scan_axis") if isinstance(line_geometry, dict) else None,
            "source_foreground_polarity": metadata.get("source_foreground_polarity"),
        }

    @staticmethod
    def _registered_path(asset: dict[str, Any], *, kind: str) -> Path:
        value = asset.get("path")
        if not isinstance(value, str) or not value:
            raise SourceExplorerPreviewError("Registered source path is unavailable.")
        path = Path(value).expanduser().resolve()
        if kind == AssetKind.IMAGE_SEQUENCE.value:
            if not (path.is_file() or path.is_dir()):
                raise SourceExplorerPreviewError("Registered image-sequence source is no longer available.")
        elif not path.is_file():
            raise SourceExplorerPreviewError("Registered source file is no longer available.")
        try:
            registered_size = int(asset["size_bytes"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceExplorerPreviewError("Registered source size is unavailable.") from exc
        # A sequence may be registered by directory; its stored byte count is
        # the source analysis total, not the directory inode size. Its identity
        # is still the project-scoped, server-resolved recorded path.
        if path.is_file() and path.stat().st_size != registered_size:
            raise SourceExplorerPreviewError(
                "Registered source file size has changed; re-register it before previewing."
            )
        return path

    @staticmethod
    def _decode_one(path: Path, *, kind: str, frame_index: int) -> tuple[np.ndarray, int, int | None]:
        if kind == AssetKind.IMAGE.value:
            if frame_index != 0:
                raise SourceExplorerPreviewError("frame_index must be 0 for an image source.")
            image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise SourceExplorerPreviewError("Registered image source could not be decoded.")
            return np.ascontiguousarray(image), 0, 1
        if kind == AssetKind.VIDEO.value:
            return SourceExplorerPreviewService._decode_video_frame(path, frame_index)
        if kind == AssetKind.IMAGE_SEQUENCE.value:
            return SourceExplorerPreviewService._decode_sequence_frame(path, frame_index)
        raise SourceExplorerPreviewError("Explorer source preview supports registered image, video, and image-sequence assets only.")

    @staticmethod
    def _decode_video_frame(path: Path, frame_index: int) -> tuple[np.ndarray, int, int | None]:
        capture = cv2.VideoCapture(str(path))
        try:
            if not capture.isOpened():
                raise SourceExplorerPreviewError("Registered video source could not be opened.")
            reported_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if reported_count > 0 and frame_index >= reported_count:
                raise SourceExplorerPreviewError(
                    f"frame_index {frame_index} is outside the registered video frame count ({reported_count})."
                )
            if frame_index and not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
                raise SourceExplorerPreviewError("Registered video source does not support selecting that frame.")
            decoded, image = capture.read()
            if not decoded or image is None:
                raise SourceExplorerPreviewError("Requested registered video frame could not be decoded.")
            return np.ascontiguousarray(image), frame_index, reported_count or None
        finally:
            capture.release()

    @staticmethod
    def _decode_sequence_frame(path: Path, frame_index: int) -> tuple[np.ndarray, int, int]:
        root = path if path.is_dir() else path.parent
        try:
            files = list_image_frame_files(root, recursive=False)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise SourceExplorerPreviewError("Registered image-sequence source is no longer available.") from exc
        if len(files) > MAX_SEQUENCE_FILES:
            raise SourceExplorerPreviewError(
                f"Registered image sequence exceeds the {MAX_SEQUENCE_FILES} file preview bound."
            )
        if frame_index >= len(files):
            raise SourceExplorerPreviewError(
                f"frame_index {frame_index} is outside the registered image-sequence frame count ({len(files)})."
            )
        image = cv2.imread(str(files[frame_index]), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SourceExplorerPreviewError("Requested registered image-sequence frame could not be decoded.")
        return np.ascontiguousarray(image), frame_index, len(files)

    @staticmethod
    def _geometry(image: np.ndarray) -> tuple[int, int, int]:
        if image.ndim not in (2, 3) or image.shape[0] < 1 or image.shape[1] < 1:
            raise SourceExplorerPreviewError("Decoded source must be a non-empty 2D image.")
        height, width = int(image.shape[0]), int(image.shape[1])
        channels = 1 if image.ndim == 2 else int(image.shape[2])
        if channels not in (1, 3, 4):
            raise SourceExplorerPreviewError("Decoded source must have 1, 3, or 4 channels.")
        if height * width > MAX_DECODED_PIXELS:
            raise SourceExplorerPreviewError(
                f"Decoded source has {height * width} pixels, exceeding the {MAX_DECODED_PIXELS} pixel preview bound."
            )
        return height, width, channels

    @staticmethod
    def _encode_display_png(image: np.ndarray) -> bytes:
        # OpenCV's PNG writer accepts several NumPy dtypes but silently
        # downcasts unsupported values. A source preview must either preserve
        # the decoded representation or decline it; display normalization is
        # an explicit Explorer operation, not a transport side effect.
        if image.dtype not in (np.dtype("uint8"), np.dtype("uint16")):
            raise SourceExplorerPreviewError(
                "Decoded source dtype must be uint8 or uint16 for an exact PNG display preview."
            )
        try:
            encoded_ok, encoded = cv2.imencode(".png", image)
        except cv2.error as exc:
            raise SourceExplorerPreviewError("Decoded source cannot be represented as a PNG display preview.") from exc
        if not encoded_ok:
            raise SourceExplorerPreviewError("Decoded source cannot be represented as a PNG display preview.")
        payload = encoded.tobytes()
        if len(payload) > MAX_DISPLAY_PNG_BYTES:
            raise SourceExplorerPreviewError(
                f"PNG display preview exceeds the {MAX_DISPLAY_PNG_BYTES} byte response bound."
            )
        return payload
