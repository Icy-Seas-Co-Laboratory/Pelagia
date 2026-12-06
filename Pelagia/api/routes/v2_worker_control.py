"""Administrative worker lifecycle endpoints for the v2 application."""

from __future__ import annotations

from typing import Literal
from datetime import datetime

try:
    from fastapi import APIRouter, Depends, HTTPException, Request, status
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.worker_control import (
        WorkerControlDisabled,
        WorkerControlError,
        WorkerControlService,
    )
    from ..auth import require_admin
    from ._common import as_response, get_context

    router = APIRouter(
        prefix="/administration/workers",
        tags=["v2-administration"],
        dependencies=[Depends(require_admin)],
    )

    class WorkerStartRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        profile: Literal["cpu", "ml"]
        request_id: str = Field(min_length=1, max_length=128)

    class WorkerStopRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        reason: str | None = Field(default=None, max_length=500)

    class WorkerProfileResponse(BaseModel):
        id: Literal["cpu", "ml"]
        label: str
        description: str
        resource: str
        stages: list[str]
        max_instances: int

    class WorkerResponse(BaseModel):
        worker_id: str
        profile: str
        managed: bool
        state: str
        online: bool
        status: str | None = None
        pid: int | None = None
        capabilities: list[str] = Field(default_factory=list)
        leased_job_id: str | None = None
        shutdown_requested: bool
        shutdown_reason: str | None = None
        last_heartbeat: datetime | None = None
        request_id: str | None = None
        error: str | None = None

    class WorkerCapacityResponse(BaseModel):
        worker_limit: int
        ml_worker_limit: int
        online: int
        online_ml: int

    class WorkersResponse(BaseModel):
        control_enabled: bool
        profiles: list[WorkerProfileResponse]
        capacity: WorkerCapacityResponse
        workers: list[WorkerResponse]

    class WorkerActionResponse(BaseModel):
        worker: WorkerResponse

    def _service(request: Request) -> WorkerControlService:
        try:
            return WorkerControlService(get_context(request))
        except WorkerControlError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    @router.get("", response_model=WorkersResponse)
    def workers(request: Request) -> dict:
        require_admin(request)
        return as_response(_service(request).overview())

    @router.post("/start", status_code=status.HTTP_202_ACCEPTED, response_model=WorkerActionResponse)
    def start_worker(request: Request, body: WorkerStartRequest) -> dict:
        auth = require_admin(request)
        try:
            worker = _service(request).start(
                profile=body.profile,
                request_id=body.request_id,
                actor_id=auth.user_id,
            )
        except WorkerControlDisabled as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except WorkerControlError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return as_response({"worker": worker})

    @router.post("/{worker_id}/stop", status_code=status.HTTP_202_ACCEPTED, response_model=WorkerActionResponse)
    def stop_worker(request: Request, worker_id: str, body: WorkerStopRequest | None = None) -> dict:
        auth = require_admin(request)
        try:
            worker = _service(request).stop(
                worker_id=worker_id,
                reason=None if body is None else body.reason,
                actor_id=auth.user_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worker was not found.") from exc
        except WorkerControlError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return as_response({"worker": worker})

