"""Bounded, storage-neutral persistence for scientific arrays.

This module deliberately knows nothing about database rows or job state.  A
caller writes a blob, checkpoints around that write, and only then publishes
the returned :class:`StoredArray` in its own transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from math import prod
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Callable, Literal, Mapping, Protocol

import numpy as np

from ..processing.codec_registry import normalize_image_encoding
from ..processing.frame_codec import decode_array_payload, encode_array_payload
from ..processing.roi_codec import decode_packed_roi, encode_packed_roi, roi_plane_dtype, roi_plane_index
from ..storage.blob_store import read_blobs
from .project_settings import resolve_project_storage_settings, validate_allowed_storage_encodings


ArrayRole = Literal["frame", "roi", "mask", "roi_pair", "background", "profile"]
Checkpoint = Callable[[str], None]
DEFAULT_MAX_DECODED_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_PAYLOAD_BYTES = 512 * 1024 * 1024
# Keep recipe product requests within the same bounded envelope as the native
# SkerryKV batch client.  A single larger scientific product remains valid and
# is sent by itself; the limit bounds aggregation rather than product size.
DEFAULT_WRITE_BATCH_MAX_ITEMS = 250
DEFAULT_WRITE_BATCH_MAX_BYTES = 64 * 1024 * 1024
_LOSSY_ENCODINGS = frozenset({"jpg", "jxl", "jxs"})
_FORMATS_BY_ENCODING = {
    "png": "png",
    "jpg": "jpg",
    "jxl": "jxl",
    "jxs": "jxs",
    "raw": "raw_ndarray_c_order",
    "zstd": "zstd_ndarray_c_order",
}

# Product retention is part of a checkpoint's durable contract, rather than a
# display/storage preference.  Keep the legacy profile available when reading
# old frozen manifests so a retry never silently changes the product set that
# contributed to a published checkpoint fingerprint.
LEGACY_FULL_FRAME_MASK_RETENTION = "full_frame_masks_v1"
ROI_PRODUCT_RETENTION = "roi_products_v2"
_RETENTION_PROFILES = frozenset({
    LEGACY_FULL_FRAME_MASK_RETENTION,
    ROI_PRODUCT_RETENTION,
})


class BlobStore(Protocol):
    def put_store(self, payload: bytes) -> str: ...

    def get_store(self, reference: str) -> bytes: ...


class ScientificArrayIOError(ValueError):
    """An encoded scientific array is invalid, unsafe, or unavailable."""


@dataclass(frozen=True, slots=True)
class StoredArray:
    """JSON-safe description of one encoded array payload.

    ``byte_count`` is the decoded C-order array byte count, not the store
    object's length.  It permits zstd admission checks before decompression.
    ``payload_byte_count`` is retained separately to bound the blob read.
    """

    payload_ref: str
    encoding: str
    format: str
    dtype: str
    shape: tuple[int, ...]
    byte_count: int
    sha256: str
    quality: int | None = None
    payload_byte_count: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.payload_ref, str) or not self.payload_ref:
            raise ScientificArrayIOError("Stored array payload_ref is required.")
        try:
            encoding = normalize_image_encoding(self.encoding)
        except ValueError as exc:
            raise ScientificArrayIOError(str(exc)) from exc
        object.__setattr__(self, "encoding", encoding)
        if not isinstance(self.format, str) or not self.format:
            raise ScientificArrayIOError("Stored array format is required.")
        packed_plane = roi_plane_index(self.format)
        if self.format != _FORMATS_BY_ENCODING[encoding] and not (encoding == "zstd" and packed_plane is not None):
            raise ScientificArrayIOError("Stored array format does not match its codec.")
        try:
            dtype = np.dtype(self.dtype)
        except TypeError as exc:
            raise ScientificArrayIOError("Stored array dtype is invalid.") from exc
        if dtype.hasobject:
            raise ScientificArrayIOError("Object arrays cannot be persisted as scientific arrays.")
        object.__setattr__(self, "dtype", dtype.str)
        shape = tuple(self.shape)
        if not shape or any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in shape):
            raise ScientificArrayIOError("Stored array shape must contain positive integer dimensions.")
        object.__setattr__(self, "shape", shape)
        if packed_plane is not None:
            if len(shape) != 2:
                raise ScientificArrayIOError("Packed ROI descriptors require a two-dimensional logical shape.")
            try:
                roi_plane_dtype(self.format, dtype)
            except (TypeError, ValueError) as exc:
                raise ScientificArrayIOError("Packed ROI descriptor has an invalid dtype.") from exc
        expected = _array_nbytes(dtype, shape)
        if not isinstance(self.byte_count, int) or isinstance(self.byte_count, bool) or self.byte_count != expected:
            raise ScientificArrayIOError("Stored array byte_count does not match dtype and shape.")
        if not isinstance(self.sha256, str) or len(self.sha256) != 64 or any(char not in "0123456789abcdef" for char in self.sha256):
            raise ScientificArrayIOError("Stored array sha256 must be a lowercase SHA-256 digest.")
        if self.quality is not None and (not isinstance(self.quality, int) or isinstance(self.quality, bool) or not 0 <= self.quality <= 100):
            raise ScientificArrayIOError("Stored array quality must be an integer between 0 and 100.")
        if self.payload_byte_count is not None and (
            not isinstance(self.payload_byte_count, int)
            or isinstance(self.payload_byte_count, bool)
            or self.payload_byte_count < 0
        ):
            raise ScientificArrayIOError("Stored array payload_byte_count must be a non-negative integer.")

    def as_dict(self) -> dict[str, Any]:
        return {
            "payload_ref": self.payload_ref,
            "encoding": self.encoding,
            "format": self.format,
            "dtype": self.dtype,
            "shape": list(self.shape),
            "byte_count": self.byte_count,
            "sha256": self.sha256,
            "quality": self.quality,
            "payload_byte_count": self.payload_byte_count,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "StoredArray":
        if not isinstance(value, Mapping):
            raise ScientificArrayIOError("Stored array descriptor must be an object.")
        return cls(
            payload_ref=value.get("payload_ref"),
            encoding=value.get("encoding"),
            format=value.get("format"),
            dtype=value.get("dtype"),
            shape=tuple(value.get("shape", ())),
            byte_count=value.get("byte_count"),
            sha256=value.get("sha256"),
            quality=value.get("quality"),
            payload_byte_count=value.get("payload_byte_count"),
        )


@dataclass(frozen=True, slots=True)
class ArrayEncoding:
    encoding: str
    quality: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"encoding": self.encoding, "quality": self.quality}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ArrayEncoding":
        if not isinstance(value, Mapping):
            raise ScientificArrayIOError("Array encoding policy must be an object.")
        try:
            encoding = normalize_image_encoding(value.get("encoding"))
        except ValueError as exc:
            raise ScientificArrayIOError(str(exc)) from exc
        quality = value.get("quality")
        if quality is not None and (
            not isinstance(quality, int) or isinstance(quality, bool) or not 0 <= quality <= 100
        ):
            raise ScientificArrayIOError("Array encoding quality must be an integer between 0 and 100.")
        return cls(encoding=encoding, quality=quality)


@dataclass(frozen=True, slots=True)
class ProjectArrayStoragePolicy:
    """A project-settings snapshot used for one write batch or work unit."""

    project_id: str
    frame: ArrayEncoding
    small_roi: ArrayEncoding
    large_roi: ArrayEncoding
    large_roi_min_pixels: int
    mask: ArrayEncoding
    auxiliary: ArrayEncoding
    packed_roi: bool = False
    recipe_product_retention: str = LEGACY_FULL_FRAME_MASK_RETENTION

    @classmethod
    def from_context(
        cls,
        context: Any,
        project_id: str,
        *,
        overrides: Mapping[str, Any] | None = None,
    ) -> "ProjectArrayStoragePolicy":
        if not isinstance(project_id, str) or not project_id:
            raise ScientificArrayIOError("A project_id is required for array storage policy resolution.")
        repository = getattr(context, "repository", None)
        project = repository.get_project(project_id) if repository is not None and hasattr(repository, "get_project") else None
        if not isinstance(project, Mapping):
            raise ScientificArrayIOError("Cannot resolve scientific array storage policy for an unknown project.")
        # Legacy codec options are still accepted by planning interfaces.
        # They do not select the format of newly planned ROI products.
        requested = dict(overrides or {})
        requested.update(small_roi_encoding="zstd", large_roi_encoding="zstd", mask_encoding="zstd",
                         roi_quality=75, large_roi_min_pixels=1000)
        settings = resolve_project_storage_settings(context, project_id, **requested)
        # The resolver validates the persisted/project codecs.  Auxiliary
        # scientific arrays are deliberately lossless regardless of image UI
        # preferences, and must remain permitted by deployment policy.
        validate_allowed_storage_encodings(
            context,
            settings.frame_encoding,
            settings.small_roi_encoding,
            settings.large_roi_encoding,
            settings.mask_encoding,
            "zstd",
        )
        return cls(
            project_id=project_id,
            frame=ArrayEncoding(settings.frame_encoding, settings.frame_quality),
            small_roi=ArrayEncoding("zstd"),
            large_roi=ArrayEncoding("zstd"),
            large_roi_min_pixels=settings.large_roi_min_pixels,
            mask=ArrayEncoding(settings.mask_encoding),
            auxiliary=ArrayEncoding("zstd"),
            packed_roi=True,
            recipe_product_retention=ROI_PRODUCT_RETENTION,
        )

    def as_dict(self) -> dict[str, Any]:
        """Persist the resolved snapshot with a recipe/checkpoint, not settings references."""
        result = {
            "project_id": self.project_id,
            "frame": self.frame.as_dict(),
            "small_roi": self.small_roi.as_dict(),
            "large_roi": self.large_roi.as_dict(),
            "large_roi_min_pixels": self.large_roi_min_pixels,
            "mask": self.mask.as_dict(),
            "auxiliary": self.auxiliary.as_dict(),
        }
        if self.packed_roi:
            result["packed_roi"] = True
        # Do not retrofit a field into legacy frozen policy documents.  Some
        # callers compare that exact JSON as part of retry/reuse fencing, and
        # historical checkpoint fingerprints were computed without it.
        if self.recipe_product_retention != LEGACY_FULL_FRAME_MASK_RETENTION:
            result["recipe_product_retention"] = self.recipe_product_retention
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ProjectArrayStoragePolicy":
        """Rehydrate a frozen policy; this deliberately does not consult context."""
        if not isinstance(value, Mapping):
            raise ScientificArrayIOError("Project array storage policy must be an object.")
        packed_roi = value.get("packed_roi", False)
        if not isinstance(packed_roi, bool):
            raise ScientificArrayIOError("Frozen packed ROI policy must be a boolean.")
        project_id = value.get("project_id")
        cutoff = value.get("large_roi_min_pixels")
        if not isinstance(project_id, str) or not project_id:
            raise ScientificArrayIOError("Frozen project array storage policy requires a project_id.")
        if not isinstance(cutoff, int) or isinstance(cutoff, bool) or cutoff < 1:
            raise ScientificArrayIOError("Frozen project array storage policy has an invalid ROI cutoff.")
        retention = value.get("recipe_product_retention", LEGACY_FULL_FRAME_MASK_RETENTION)
        if retention not in _RETENTION_PROFILES:
            raise ScientificArrayIOError("Frozen recipe product retention profile is invalid.")
        result = cls(
            project_id=project_id,
            frame=ArrayEncoding.from_dict(value.get("frame")),
            small_roi=ArrayEncoding.from_dict(value.get("small_roi")),
            large_roi=ArrayEncoding.from_dict(value.get("large_roi")),
            large_roi_min_pixels=cutoff,
            mask=ArrayEncoding.from_dict(value.get("mask")),
            auxiliary=ArrayEncoding.from_dict(value.get("auxiliary")),
            packed_roi=packed_roi,
            recipe_product_retention=retention,
        )
        if result.mask.encoding in _LOSSY_ENCODINGS:
            raise ScientificArrayIOError("Frozen mask storage policy uses a lossy codec.")
        if result.auxiliary.encoding != "zstd":
            raise ScientificArrayIOError("Frozen auxiliary scientific arrays must use zstd.")
        return result

    @property
    def retains_full_frame_masks(self) -> bool:
        """Whether this frozen checkpoint contract persists segmentation masks.

        Candidate ROI masks remain durable in every profile.  The v2 profile
        omits only the two full-frame intermediate masks, which refinement
        reuse does not consume.
        """
        return self.recipe_product_retention == LEGACY_FULL_FRAME_MASK_RETENTION

    def for_role(self, role: ArrayRole, *, shape: tuple[int, ...] | None = None) -> ArrayEncoding:
        if role == "frame":
            return self.frame
        if role == "roi_pair":
            return ArrayEncoding("zstd")
        if role == "mask":
            return self.mask
        if role in {"background", "profile"}:
            return self.auxiliary
        if role == "roi":
            pixels = _pixel_count(shape) if shape is not None else 0
            return self.large_roi if pixels >= self.large_roi_min_pixels else self.small_roi
        raise ScientificArrayIOError(f"Unknown scientific array role: {role}.")


def write_array(
    store: BlobStore,
    array: np.ndarray,
    *,
    policy: ProjectArrayStoragePolicy,
    role: ArrayRole,
    checkpoint: Checkpoint | None = None,
    verify_write: bool = False,
    max_decoded_bytes: int = DEFAULT_MAX_DECODED_BYTES,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
) -> StoredArray:
    """Encode and write an array, returning no descriptor if the write fails."""
    return write_arrays(
        store,
        [(array, role)],
        policy=policy,
        checkpoint=checkpoint,
        verify_write=verify_write,
        max_decoded_bytes=max_decoded_bytes,
        max_payload_bytes=max_payload_bytes,
    )[0]


def write_arrays(
    store: BlobStore,
    arrays: Iterable[tuple[np.ndarray, ArrayRole]],
    *,
    policy: ProjectArrayStoragePolicy,
    checkpoint: Checkpoint | None = None,
    verify_write: bool = False,
    max_decoded_bytes: int = DEFAULT_MAX_DECODED_BYTES,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    batch_max_items: int = DEFAULT_WRITE_BATCH_MAX_ITEMS,
    batch_max_bytes: int = DEFAULT_WRITE_BATCH_MAX_BYTES,
    on_encoded: Callable[[StoredArray, bytes], None] | None = None,
) -> list[StoredArray]:
    """Encode and durably write a bounded sequence of arrays.

    Stores exposing ``put_many`` receive finite batches.  Stores which only
    implement the long-standing ``put_store`` interface retain the exact
    single-object behavior, which keeps lightweight test and deployment stores
    compatible. Successful complete acknowledgements are required for every
    item and each descriptor records the local SHA-256 and payload length.
    ``verify_write=True`` is an explicit diagnostic mode which reads every
    object back. Normal later reads always verify the descriptor checksum.

    ``on_encoded`` runs only after acknowledgement (and optional diagnostic
    readback) with the exact encoded bytes named by the descriptor. It is
    synchronous and scoped to this flush; callers must keep any retention
    bounded.
    """
    if batch_max_items < 1 or batch_max_bytes < 1:
        raise ScientificArrayIOError("Scientific array write batch limits must be positive.")

    results: list[StoredArray] = []
    pending: list[tuple[np.ndarray, ArrayEncoding, bytes, str, str]] = []
    pending_bytes = 0

    def flush() -> None:
        nonlocal pending, pending_bytes
        if not pending:
            return
        if checkpoint is not None:
            for _value, _selected, _payload, _encoding, _format_name in pending:
                checkpoint("before_array_blob_write")
        payloads = [entry[2] for entry in pending]
        put_many = getattr(store, "put_many", None)
        try:
            refs = list(put_many(payloads)) if callable(put_many) else [store.put_store(payload) for payload in payloads]
        except Exception as exc:
            raise ScientificArrayIOError(f"Could not write scientific array payload: {exc}") from exc
        if len(refs) != len(pending) or any(not isinstance(ref, str) or not ref for ref in refs):
            raise ScientificArrayIOError("Scientific array store returned an incorrect payload reference batch.")
        for (value, selected, payload, encoding, format_name), payload_ref in zip(pending, refs, strict=True):
            if verify_write:
                try:
                    verified = bytes(store.get_store(payload_ref))
                except Exception as exc:
                    raise ScientificArrayIOError(f"Could not verify scientific array payload write: {exc}") from exc
                if verified != payload:
                    raise ScientificArrayIOError("Scientific array payload write could not be verified.")
            descriptor = StoredArray(
                payload_ref=payload_ref,
                encoding=encoding,
                format=format_name,
                dtype=value.dtype.str,
                shape=tuple(value.shape),
                byte_count=value.nbytes,
                sha256=sha256(payload).hexdigest(),
                quality=selected.quality,
                payload_byte_count=len(payload),
            )
            if on_encoded is not None:
                on_encoded(descriptor, payload)
            if checkpoint is not None:
                checkpoint("after_array_blob_write")
            results.append(descriptor)
        pending = []
        pending_bytes = 0

    for array, role in arrays:
        value, selected, payload, encoding, format_name = _encode_array(
            array,
            policy=policy,
            role=role,
            max_decoded_bytes=max_decoded_bytes,
            max_payload_bytes=max_payload_bytes,
        )
        if pending and (len(pending) >= batch_max_items or pending_bytes + len(payload) > batch_max_bytes):
            flush()
        pending.append((value, selected, payload, encoding, format_name))
        pending_bytes += len(payload)
        if len(pending) >= batch_max_items or pending_bytes >= batch_max_bytes:
            flush()
    flush()
    return results


def _encode_array(
    array: np.ndarray,
    *,
    policy: ProjectArrayStoragePolicy,
    role: ArrayRole,
    max_decoded_bytes: int,
    max_payload_bytes: int,
) -> tuple[np.ndarray, ArrayEncoding, bytes, str, str]:
    value = _prepare_array(array, max_decoded_bytes)
    selected = policy.for_role(role, shape=tuple(value.shape))
    if role == "mask" and selected.encoding in _LOSSY_ENCODINGS:
        raise ScientificArrayIOError("Mask arrays require a lossless storage codec.")
    _validate_image_array(value, selected.encoding)
    try:
        if role == "roi_pair":
            payload, encoding, format_name = encode_packed_roi(value), "zstd", "zstd_ndarray_c_order"
        else:
            payload, encoding, format_name = encode_array_payload(value, selected.encoding, quality=selected.quality)
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not encode scientific array as {selected.encoding}: {exc}") from exc
    if len(payload) > max_payload_bytes:
        raise ScientificArrayIOError("Encoded scientific array exceeds the payload admission limit.")
    return value, selected, payload, encoding, format_name


def read_array(
    store: BlobStore,
    descriptor: StoredArray | Mapping[str, Any],
    *,
    max_decoded_bytes: int = DEFAULT_MAX_DECODED_BYTES,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    trusted_metadata: bool = False,
) -> np.ndarray:
    """Read, verify, and decode a descriptor without any database access."""
    stored = descriptor if isinstance(descriptor, StoredArray) else StoredArray.from_dict(descriptor)
    _admit_descriptor(stored, max_decoded_bytes, max_payload_bytes)
    try:
        payload = bytes(store.get_store(stored.payload_ref))
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not read scientific array payload: {exc}") from exc
    return _decode_stored_array(
        stored, payload, max_payload_bytes=max_payload_bytes, trusted_metadata=trusted_metadata,
    )


def read_roi_pair(
    store: BlobStore,
    image: StoredArray,
    mask: StoredArray,
    *,
    max_decoded_bytes: int = DEFAULT_MAX_DECODED_BYTES,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    trusted_metadata: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Read both logical planes, fetching and inflating a packed object once."""
    image_index, mask_index = roi_plane_index(image.format), roi_plane_index(mask.format)
    if image_index is None and mask_index is None:
        return (
            read_array(store, image, max_decoded_bytes=max_decoded_bytes,
                       max_payload_bytes=max_payload_bytes, trusted_metadata=trusted_metadata),
            read_array(store, mask, max_decoded_bytes=max_decoded_bytes,
                       max_payload_bytes=max_payload_bytes, trusted_metadata=trusted_metadata),
        )
    physical = roi_plane_dtype(image.format, image.dtype)
    if (
        (image_index, mask_index) != (0, 1)
        or (image.payload_ref, image.sha256, image.payload_byte_count, image.shape)
        != (mask.payload_ref, mask.sha256, mask.payload_byte_count, mask.shape)
        or physical != roi_plane_dtype(mask.format, mask.dtype)
    ):
        raise ScientificArrayIOError("Packed ROI image and mask descriptors do not share one payload.")
    _admit_descriptor(image, max_decoded_bytes, max_payload_bytes)
    try:
        payload = bytes(store.get_store(image.payload_ref))
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not read scientific array payload: {exc}") from exc
    _verify_payload(image, payload, max_payload_bytes)
    try:
        packed = decode_packed_roi(payload, physical, image.shape)
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not decode packed ROI payload: {exc}") from exc
    return (
        packed[..., 0].astype(np.dtype(image.dtype), order="C", copy=True),
        packed[..., 1].astype(np.dtype(mask.dtype), order="C", copy=True),
    )


def read_arrays(
    store: BlobStore, descriptors: Sequence[StoredArray], *, trusted_metadata: bool = False,
) -> Iterator[np.ndarray]:
    """Decode a bounded group of descriptors in their original order."""
    for stored in descriptors:
        _admit_descriptor(stored, DEFAULT_MAX_DECODED_BYTES, DEFAULT_MAX_PAYLOAD_BYTES)
    payloads = read_blobs(store, ((stored.payload_ref, stored.payload_byte_count) for stored in descriptors))
    for stored in descriptors:
        try:
            payload = next(payloads)
        except Exception as exc:
            raise ScientificArrayIOError(f"Could not read scientific array payload: {exc}") from exc
        if payload is None:
            raise ScientificArrayIOError(f"Scientific array payload {stored.payload_ref} is missing.")
        yield _decode_stored_array(
            stored, payload, max_payload_bytes=DEFAULT_MAX_PAYLOAD_BYTES, trusted_metadata=trusted_metadata,
        )


def read_arrays_prefetched(
    store: BlobStore, descriptors: Sequence[StoredArray], *, trusted_metadata: bool = False,
    request_max_items: int = 64, request_max_bytes: int = 8 * 1024 * 1024,
    max_concurrent_requests: int = 4,
) -> Iterator[tuple[int, np.ndarray]]:
    """Decode scientific arrays as bounded payload groups arrive.

    The normal storage-neutral reader remains ordered.  This ML-specific path
    uses SkerryKV's bounded concurrent reader when available, while preserving
    compatibility with existing local stores.
    """
    for stored in descriptors:
        _admit_descriptor(stored, DEFAULT_MAX_DECODED_BYTES, DEFAULT_MAX_PAYLOAD_BYTES)
    read_prefetched = getattr(store, "get_many_prefetched", None)
    if not callable(read_prefetched):
        for index, value in enumerate(read_arrays(store, descriptors, trusted_metadata=trusted_metadata)):
            yield index, value
        return
    objects = [(stored.payload_ref, stored.payload_byte_count) for stored in descriptors]
    for index, payload in read_prefetched(
        objects, request_max_items=request_max_items, request_max_bytes=request_max_bytes,
        max_concurrent_requests=max_concurrent_requests,
    ):
        if payload is None:
            raise ScientificArrayIOError(f"Scientific array payload {descriptors[index].payload_ref} is missing.")
        yield index, _decode_stored_array(
            descriptors[index], payload, max_payload_bytes=DEFAULT_MAX_PAYLOAD_BYTES,
            trusted_metadata=trusted_metadata,
        )


def _verify_payload(stored: StoredArray, payload: bytes, max_payload_bytes: int) -> None:
    if len(payload) > max_payload_bytes or (
        stored.payload_byte_count is not None and len(payload) != stored.payload_byte_count
    ):
        raise ScientificArrayIOError("Scientific array payload length does not match its descriptor.")
    if sha256(payload).hexdigest() != stored.sha256:
        raise ScientificArrayIOError("Scientific array payload hash does not match its descriptor.")


def _decode_stored_array(
    stored: StoredArray, payload: bytes, *, max_payload_bytes: int, trusted_metadata: bool,
) -> np.ndarray:
    _verify_payload(stored, payload, max_payload_bytes)
    _admit_compressed_payload(stored, payload)
    _admit_image_payload(stored, payload, trusted_metadata=trusted_metadata)
    try:
        decoded = decode_array_payload(
            payload,
            {
                "kvstore_encoding": stored.encoding,
                "kvstore_format": stored.format,
                "dtype": stored.dtype,
                "shape": list(stored.shape),
            },
        )
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not decode scientific array payload: {exc}") from exc
    value = np.asarray(decoded)
    if value.dtype != np.dtype(stored.dtype) or tuple(value.shape) != stored.shape or value.nbytes != stored.byte_count:
        raise ScientificArrayIOError("Decoded scientific array does not match descriptor dtype, shape, or byte_count.")
    return np.ascontiguousarray(value)


def _prepare_array(array: np.ndarray, max_decoded_bytes: int) -> np.ndarray:
    value = np.asarray(array)
    if value.dtype.hasobject or value.ndim < 1 or any(size < 1 for size in value.shape):
        raise ScientificArrayIOError("Scientific arrays must be non-empty numeric arrays.")
    if value.dtype.kind not in "biufc":
        raise ScientificArrayIOError("Scientific arrays must have a numeric dtype.")
    value = np.ascontiguousarray(value)
    if value.nbytes > max_decoded_bytes:
        raise ScientificArrayIOError("Scientific array exceeds the decoded-byte admission limit.")
    return value


def _validate_image_array(value: np.ndarray, encoding: str) -> None:
    if encoding == "png" and value.dtype not in {np.dtype("uint8"), np.dtype("uint16")}:
        raise ScientificArrayIOError("PNG scientific arrays must be uint8 or uint16; use zstd for other dtypes.")
    if encoding == "jpg" and value.dtype != np.dtype("uint8"):
        raise ScientificArrayIOError("JPEG scientific arrays must be uint8; use zstd for other dtypes.")
    if encoding in {"png", "jpg", "jxl", "jxs"} and value.ndim not in {2, 3}:
        raise ScientificArrayIOError("Image scientific arrays must be 2D or 3D; use zstd for other shapes.")


def _array_nbytes(dtype: np.dtype[Any], shape: tuple[int, ...]) -> int:
    try:
        return int(dtype.itemsize * prod(shape))
    except OverflowError as exc:
        raise ScientificArrayIOError("Stored array shape is too large.") from exc


def _pixel_count(shape: tuple[int, ...]) -> int:
    return int(prod(shape[:2])) if len(shape) >= 2 else int(prod(shape))


def _admit_descriptor(stored: StoredArray, max_decoded_bytes: int, max_payload_bytes: int) -> None:
    if max_decoded_bytes < 1 or max_payload_bytes < 1:
        raise ScientificArrayIOError("Array admission limits must be positive.")
    if _physical_byte_count(stored) > max_decoded_bytes:
        raise ScientificArrayIOError("Scientific array exceeds the decoded-byte admission limit.")
    if stored.payload_byte_count is not None and stored.payload_byte_count > max_payload_bytes:
        raise ScientificArrayIOError("Scientific array exceeds the payload admission limit.")


def _physical_byte_count(stored: StoredArray) -> int:
    if roi_plane_index(stored.format) is None:
        return stored.byte_count
    return 2 * prod(stored.shape) * roi_plane_dtype(stored.format, stored.dtype).itemsize


def _admit_compressed_payload(stored: StoredArray, payload: bytes) -> None:
    """Reject zstd frames whose declared expansion differs before decompressing."""
    if stored.encoding != "zstd":
        return
    try:
        import zstandard as zstd

        declared = zstd.frame_content_size(payload)
        unknown = getattr(zstd, "CONTENTSIZE_UNKNOWN", -1)
        error = getattr(zstd, "CONTENTSIZE_ERROR", -2)
    except Exception as exc:
        raise ScientificArrayIOError(f"Could not inspect zstd scientific array payload: {exc}") from exc
    if declared in {unknown, error} or declared != _physical_byte_count(stored):
        raise ScientificArrayIOError("Zstd scientific array expansion does not match its descriptor.")


def _admit_image_payload(stored: StoredArray, payload: bytes, *, trusted_metadata: bool) -> None:
    """Check dimensions exposed by common image containers before image decode."""
    if stored.encoding == "png":
        if len(payload) < 24 or payload[:8] != b"\x89PNG\r\n\x1a\n" or payload[12:16] != b"IHDR":
            raise ScientificArrayIOError("PNG scientific array payload has no valid IHDR header.")
        width = int.from_bytes(payload[16:20], "big")
        height = int.from_bytes(payload[20:24], "big")
    elif stored.encoding == "jpg":
        width, height = _jpeg_dimensions(payload)
    elif stored.encoding in {"jxl", "jxs"} and not trusted_metadata:
        # The frame codec has no bounded header decoder for these optional
        # codecs. Refuse an unbounded decode rather than relying on post hoc
        # shape checks.
        raise ScientificArrayIOError(f"Bounded pre-decode admission is unavailable for {stored.encoding} arrays.")
    elif stored.encoding in {"jxl", "jxs"}:
        return
    else:
        return
    if len(stored.shape) < 2 or (height, width) != stored.shape[:2]:
        raise ScientificArrayIOError("Image payload dimensions do not match its descriptor.")


def _jpeg_dimensions(payload: bytes) -> tuple[int, int]:
    if len(payload) < 4 or payload[:2] != b"\xff\xd8":
        raise ScientificArrayIOError("JPEG scientific array payload has no valid SOI header.")
    index = 2
    while index + 9 <= len(payload):
        if payload[index] != 0xFF:
            index += 1
            continue
        while index < len(payload) and payload[index] == 0xFF:
            index += 1
        if index >= len(payload):
            break
        marker = payload[index]
        index += 1
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            continue
        if index + 2 > len(payload):
            break
        length = int.from_bytes(payload[index:index + 2], "big")
        if length < 2 or index + length > len(payload):
            break
        if marker in {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }:
            if length < 8:
                break
            return (
                int.from_bytes(payload[index + 5:index + 7], "big"),
                int.from_bytes(payload[index + 3:index + 5], "big"),
            )
        index += length
    raise ScientificArrayIOError("JPEG scientific array payload has no supported frame header.")
