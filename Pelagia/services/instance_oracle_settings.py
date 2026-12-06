"""Host-local Oracle configuration without exposing connection credentials."""

from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..config import CoreConfig, OracleConfig
from ..processing.oracle_client import OracleInferenceClient
from ..storage.instance_administration import InstanceOracleSettings


ORACLE_EDITABLE_FIELDS = (
    "enabled", "base_url", "connect_timeout_seconds", "read_timeout_seconds",
    "max_items_per_request", "max_payload_bytes",
)


def effective_oracle_config(config: CoreConfig, base: OracleConfig) -> tuple[str, OracleConfig]:
    revision, values = InstanceOracleSettings(config).read()
    allowed = set(ORACLE_EDITABLE_FIELDS) | {"api_token"}
    return revision, replace(base, **{key: value for key, value in values.items() if key in allowed})


class InstanceOracleSettingsService:
    def __init__(self, context):
        self.context = context
        self.store = InstanceOracleSettings(context.config)
        self.base = context._base_oracle_config or replace(context.config.oracle)

    def snapshot(self) -> dict[str, Any]:
        revision, config = effective_oracle_config(self.context.config, self.base)
        result = {
            **{key: getattr(config, key) for key in ORACLE_EDITABLE_FIELDS},
            "has_api_token": bool(config.api_token), "revision": revision,
            "source": "instance_override" if revision != "0" else "server_configuration",
            "applies_to": "New requests and work units on this server host",
        }
        url = urlsplit(config.base_url)
        if url.username is not None or url.password is not None or url.query or url.fragment:
            # Older server config may carry URL credentials. Never echo them
            # into a browser; new writes require explicit token authentication.
            host = url.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            if url.port:
                host += f":{url.port}"
            result["base_url"] = urlunsplit((url.scheme, host, url.path, "", ""))
            result["configuration_warning"] = "Enter a service URL without credentials or query parameters; configure authentication in the token field."
        return result

    def draft(self, values: dict[str, Any]) -> tuple[OracleConfig, dict[str, Any]]:
        _, previous = self.store.read()
        stored = {key: values[key] for key in ORACLE_EDITABLE_FIELDS}
        action = values.get("api_token_action", "keep")
        if action == "replace":
            stored["api_token"] = values["api_token"]
        elif action == "clear":
            stored["api_token"] = None
        elif "api_token" in previous:
            stored["api_token"] = previous["api_token"]
        return replace(self.base, **stored), stored

    def save(self, values: dict[str, Any], *, actor_id: str) -> dict[str, Any]:
        _, stored = self.draft(values)
        self.store.save(revision=values["revision"], settings=stored, actor_id=actor_id)
        self.context.refresh_oracle_config(force=True)
        return self.snapshot()

    def test(self, values: dict[str, Any]) -> dict[str, Any]:
        config, _ = self.draft(values)
        config = replace(config, enabled=True, retry_attempts=0,
                         connect_timeout_seconds=min(config.connect_timeout_seconds, 5),
                         read_timeout_seconds=min(config.read_timeout_seconds, 5))
        client = OracleInferenceClient(config)
        try:
            health = client.health()
            ready = health.get("status") == "ready"
            return {"status": "ready" if ready else "unavailable", "message": "Oracle Builder is ready." if ready else "Oracle Builder is unavailable or not ready."}
        except Exception:
            return {"status": "unavailable", "message": "Oracle Builder could not be reached."}
        finally:
            client.close()
