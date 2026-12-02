"""Authenticated, bounded PNG previews of immutable versioned observations."""

from __future__ import annotations

from math import prod
from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Query, Request, Response
except ImportError:  # pragma: no cover
    router = None
else:
    import numpy as np

    from ...storage.refinement_generations import RefinementGenerationRepository
    from ..auth import require_project_read
    from ._common import get_repository
    from ._images import preview_image
    from ...processing.codec_registry import encode_image_response

    router = APIRouter(tags=["v2"])
    _MAX_STORED_BYTES = 64 * 1024 * 1024
    _MAX_ORIGINAL_PIXELS = 16 * 1024 * 1024
    _MAX_ORIGINAL_SIDE = 8192

    def _missing() -> HTTPException:
        return HTTPException(status_code=404, detail="Observation image unavailable in this project.")

    def _array_from_output(output: dict, kind: Literal["roi", "mask"], repository) -> np.ndarray:
        prefix = "roi" if kind == "roi" else "mask"
        payload_ref = output.get(f"{prefix}_payload_ref")
        payload_bytes = output.get(f"{prefix}_payload_bytes")
        if not isinstance(payload_ref, str) or not payload_ref:
            raise _missing()
        if not isinstance(payload_bytes, int) or payload_bytes < 1 or payload_bytes > _MAX_STORED_BYTES:
            raise HTTPException(status_code=422, detail="Observation payload size is invalid for preview.")
        if output.get(f"{prefix}_encoding") != "raw" or output.get(f"{prefix}_format") != "raw_ndarray_c_order":
            raise HTTPException(status_code=422, detail="Observation image is not stored in the versioned raw format.")
        shape = output.get(f"{prefix}_shape")
        dtype_value = output.get(f"{prefix}_dtype")
        if (
            not isinstance(shape, list)
            or len(shape) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) or value < 1 for value in shape)
            or not isinstance(dtype_value, str)
        ):
            raise HTTPException(status_code=422, detail="Observation image metadata is invalid.")
        try:
            dtype = np.dtype(dtype_value)
        except TypeError as exc:
            raise HTTPException(status_code=422, detail="Observation image dtype is invalid.") from exc
        if dtype.hasobject or dtype.itemsize < 1 or dtype.kind not in {"b", "u", "i", "f"}:
            raise HTTPException(status_code=422, detail="Observation image dtype is unsupported.")
        expected_bytes = prod(shape) * dtype.itemsize
        if expected_bytes != payload_bytes:
            raise HTTPException(status_code=422, detail="Observation payload metadata does not match its byte length.")
        store = repository.hot_store
        if store is None:
            raise HTTPException(status_code=503, detail="Hot object storage is unavailable.")
        try:
            payload = bytes(store.get_store(payload_ref))
        except Exception as exc:
            raise _missing() from exc
        if len(payload) != expected_bytes:
            raise HTTPException(status_code=422, detail="Observation payload bytes do not match frozen metadata.")
        return np.frombuffer(payload, dtype=dtype).reshape(tuple(shape)).copy(order="C")

    @router.get(
        "/observations/{observation_id}/image", response_class=Response,
        responses={200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def observation_image(
        request: Request,
        observation_id: UUID,
        kind: Literal["roi", "mask"] = Query("roi"),
        max_edge: int = Query(512, ge=1, le=512),
        original: bool = Query(False),
    ) -> Response:
        """Return a bounded PNG preview or an explicitly requested original-size rendition."""
        auth = require_project_read(request)
        repository = get_repository(request)
        output = RefinementGenerationRepository(repository).get_output(
            observation_id, project_id=UUID(auth.project_id),
        )
        if output is None:
            raise _missing()
        source = _array_from_output(output, kind, repository)
        height, width = source.shape
        if original:
            if source.size > _MAX_ORIGINAL_PIXELS or max(source.shape) > _MAX_ORIGINAL_SIDE:
                raise HTTPException(status_code=422, detail="The original crop exceeds the interactive image limit.")
            # Render binary masks with visible white foreground. Keep the
            # retained mask bytes and the existing preview path unchanged.
            image = ((np.isfinite(source) & (source > 0)).astype(np.uint8) * 255) if kind == "mask" else source
        else:
            image = preview_image(source, max_dim=max_edge)
        payload, media_type = encode_image_response(image, "png")
        return Response(content=payload, media_type=media_type, headers={
            "Cache-Control": "no-store",
            "X-Pelagia-Source-Width": str(width),
            "X-Pelagia-Source-Height": str(height),
            "X-Pelagia-Image-Width": str(image.shape[1]),
            "X-Pelagia-Image-Height": str(image.shape[0]),
        })
