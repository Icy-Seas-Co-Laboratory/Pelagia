"""Project-scoped recovery controls for Oracle Builder dependency outages."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...services.oracle_job_recovery import OracleJobRecoveryService
from ..auth import require_project_read, require_project_write
from ._common import get_context, get_repository


router = APIRouter(tags=["v2-oracle-job-recovery"])


class AutoRecovery(BaseModel):
    enabled: bool
    poll_seconds: float = Field(ge=1)


class OracleRecoverySummary(BaseModel):
    dependency: Literal["oracle_builder"]
    waiting: int = Field(ge=0)
    manual_retry_eligible: int = Field(ge=0)
    total_recoverable: int = Field(ge=0)
    processing_open: bool
    auto_recovery: AutoRecovery


class OracleRecoveryResult(OracleRecoverySummary):
    retried: int = Field(ge=0)


def _scoped_project(auth, project_id: UUID) -> str:
    if str(auth.project_id) != str(project_id):
        raise HTTPException(status_code=403, detail="The selected project does not match this resource.")
    return str(project_id)


def _service(request: Request) -> OracleJobRecoveryService:
    return OracleJobRecoveryService(
        get_repository(request), oracle_config=get_context(request).config.oracle,
    )


@router.get(
    "/projects/{project_id}/oracle-builder/recovery",
    response_model=OracleRecoverySummary,
)
def oracle_recovery_summary(request: Request, project_id: UUID) -> dict:
    project = _scoped_project(require_project_read(request), project_id)
    return _service(request).summary(project_id=project)


@router.post(
    "/projects/{project_id}/oracle-builder/recovery",
    response_model=OracleRecoveryResult,
)
def retry_oracle_jobs(request: Request, project_id: UUID) -> dict:
    auth = require_project_write(request)
    project = _scoped_project(auth, project_id)
    return _service(request).retry_project(
        project_id=project,
        actor_user_id=None if auth.user_id is None else str(auth.user_id),
        actor_username=str(auth.username),
    )

