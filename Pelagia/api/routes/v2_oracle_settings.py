"""Administrator-only Oracle connection settings and bounded readiness probes."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from ...services.instance_oracle_settings import InstanceOracleSettingsService
from ...storage.instance_administration import InstanceSettingsConflict
from ..auth import require_admin
from ._common import get_context


class RedactedSettingsRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                # Validation payloads must not echo a submitted credential.
                raise HTTPException(422, detail=[{
                    key: error[key] for key in ("loc", "msg", "type")
                } for error in exc.errors()]) from None
        return handle


router = APIRouter(prefix="/administration/oracle-builder", tags=["v2-oracle-settings"],
                   dependencies=[Depends(require_admin)], route_class=RedactedSettingsRoute)


class OracleSettingsDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(default="0", pattern=r"^(0|[1-9][0-9]{0,18})$")
    enabled: bool = True
    base_url: str = Field(min_length=1, max_length=2048)
    api_token_action: Literal["keep", "replace", "clear"] = "keep"
    api_token: SecretStr | None = Field(default=None, json_schema_extra={"writeOnly": True})
    connect_timeout_seconds: float = Field(default=5, ge=0.1, le=30, allow_inf_nan=False)
    read_timeout_seconds: float = Field(default=120, ge=1, le=600, allow_inf_nan=False)
    max_items_per_request: int = Field(default=1024, ge=1, le=1024)
    max_payload_bytes: int = Field(default=32 * 1024**2, ge=1024, le=256 * 1024**2)

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        try:
            url = urlsplit(value)
            port = url.port
            valid = (url.scheme in {"http", "https"} and url.hostname
                     and url.username is None and url.password is None
                     and not url.query and not url.fragment
                     and not any(char.isspace() or char == "\\" for char in value)
                     and (port is None or 1 <= port <= 65535))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Use an HTTP(S) service URL without credentials, query parameters or fragments.")
        return value

    @model_validator(mode="after")
    def validate_token(self):
        value = self.api_token.get_secret_value() if self.api_token is not None else ""
        if self.api_token_action == "replace":
            if not 1 <= len(value) <= 4096 or any(not 33 <= ord(char) <= 126 for char in value):
                raise ValueError("A replacement token must be 1–4096 printable characters without spaces.")
        elif value:
            raise ValueError("A token value requires the replace action.")
        return self

    def values(self) -> dict:
        result = self.model_dump(exclude={"api_token"})
        if self.api_token is not None:
            result["api_token"] = self.api_token.get_secret_value()
        return result


class OracleSettingsResponse(BaseModel):
    enabled: bool
    base_url: str
    has_api_token: bool
    revision: str
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_items_per_request: int
    max_payload_bytes: int
    source: str
    applies_to: str
    configuration_warning: str | None = None


@router.get("", response_model=OracleSettingsResponse)
def settings(request: Request):
    try:
        return InstanceOracleSettingsService(get_context(request)).snapshot()
    except Exception:
        raise HTTPException(503, "Oracle Builder settings could not be read.") from None


@router.put("", response_model=OracleSettingsResponse)
def save_settings(request: Request, body: OracleSettingsDraft):
    auth = require_admin(request)
    try:
        return InstanceOracleSettingsService(get_context(request)).save(body.values(), actor_id=auth.user_id)
    except InstanceSettingsConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(503, "Oracle Builder settings could not be saved.") from None


@router.post("/test")
def test_settings(request: Request, body: OracleSettingsDraft):
    try:
        return InstanceOracleSettingsService(get_context(request)).test(body.values())
    except Exception:
        raise HTTPException(503, "Oracle Builder connection settings could not be tested.") from None
