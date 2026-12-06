"""Bounded source-frame projections for Process filmstrips.

This adapter deliberately consumes collection membership as ordered assets and
expands only the requested window.  It never decodes source imagery or builds
an in-memory list of every video frame; the client asks the existing bounded
source-preview endpoint for thumbnails of the returned exact frames.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from ..auth import require_project_read
from ._common import as_response, get_repository
from ...storage.review_collections import ReviewCollectionRepository


router = APIRouter(prefix="/media-browser", tags=["v2-media-browser"])
_MAX_WINDOW = 200


class CollectionSourceFrame(BaseModel):
    """One source-frame position in an ordered Process collection."""

    position: int = Field(ge=0)
    asset_id: UUID
    asset_filename: str
    frame_index: int = Field(ge=0)


class CollectionSourceFramePage(BaseModel):
    collection_id: UUID
    # The registered cardinality of the virtual collection timeline.  It is
    # calculated with an aggregate, never by materializing its frames.
    frame_count: int | None = Field(default=None, ge=0)
    frames: list[CollectionSourceFrame]
    next_after_position: int | None = Field(default=None, ge=0)


@router.get("/collections/{collection_id}/frames", response_model=CollectionSourceFramePage)
def collection_source_frames(
    request: Request,
    collection_id: UUID,
    # Logical source-frame offset is resolved in SQL.  It is not a Python
    # enumeration of the preceding video frames.
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=48, ge=1, le=_MAX_WINDOW),
) -> dict[str, Any]:
    """Return a bounded logical concatenation of ordered collection sources."""
    auth = require_project_read(request)
    repository = get_repository(request)
    collections = ReviewCollectionRepository(repository)
    list_frames = collections.list_source_frames

    frame_count = collections.source_frame_count(
        project_id=str(auth.project_id), collection_id=str(collection_id),
    )
    frames = [dict(frame) for frame in list_frames(
        project_id=str(auth.project_id), collection_id=str(collection_id), offset=offset, limit=limit,
    )]

    # The public response keeps the historic simple cursor field.  The exact
    # frame cursor is returned as an extension for callers that page a long
    # video without any eager expansion.
    payload: dict[str, Any] = {
        "collection_id": str(collection_id),
        "frame_count": frame_count,
        "frames": frames,
        "next_after_position": (
            offset + len(frames)
            if len(frames) == limit and (frame_count is None or offset + len(frames) < frame_count)
            else None
        ),
    }
    return as_response(payload)
