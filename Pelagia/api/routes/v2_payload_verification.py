"""Manager-only read-only checks of retained generation payloads."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.refinement_payload_verification import verify_retained_generation_payloads
    from ..auth import require_project_manager
    from ._common import get_repository

    router = APIRouter(prefix="/generations", tags=["v2-payload-verification"])

    class VerifiedPayload(BaseModel):
        reference: str
        recorded_byte_lengths: list[int]
        status: Literal["present", "missing", "size_conflict"]
        observed_byte_length: int | None
        observed_sha256: str | None

    class PayloadVerificationReport(BaseModel):
        generation_id: UUID
        checked_payload_count: int
        present_count: int
        missing_count: int
        size_conflict_count: int
        payloads: list[VerifiedPayload]

    @router.post("/{generation_id}/verify-payloads", response_model=PayloadVerificationReport)
    def verify_payloads(request: Request, generation_id: UUID) -> dict:
        auth = require_project_manager(request)
        try:
            return verify_retained_generation_payloads(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Generation unavailable in this project.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
