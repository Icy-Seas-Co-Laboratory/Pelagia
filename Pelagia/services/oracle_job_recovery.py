"""Application service and bounded readiness watcher for Oracle job recovery."""

from __future__ import annotations

from typing import Any

from ..processing.oracle_client import OracleInferenceClient, OracleUnavailableError
from ..storage.oracle_job_recovery import OracleJobRecoveryRepository


class OracleJobRecoveryService:
    def __init__(self, repository: Any, *, oracle_config: Any) -> None:
        self.storage = OracleJobRecoveryRepository(repository)
        self.oracle_config = oracle_config

    def summary(self, *, project_id: str) -> dict[str, Any]:
        counts = self.storage.summary(project_id=project_id)
        poll_seconds = max(1.0, float(self.oracle_config.recovery_poll_seconds))
        return {
            "dependency": "oracle_builder",
            **counts,
            "auto_recovery": {
                "enabled": bool(self.oracle_config.enabled),
                "poll_seconds": poll_seconds,
            },
        }

    def retry_project(
        self, *, project_id: str, actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        retried = self.storage.retry_project(
            project_id=project_id, actor_user_id=actor_user_id,
            actor_username=actor_username,
        )
        return {**self.summary(project_id=project_id), "retried": retried}


class OracleJobRecoveryWatcher:
    """Probe readiness only while newly held jobs exist."""

    def __init__(self, repository: Any, *, oracle_config: Any, client: Any | None = None) -> None:
        self.storage = OracleJobRecoveryRepository(repository)
        self.oracle_config = oracle_config
        self.client = client or OracleInferenceClient(oracle_config)
        self._owns_client = client is None

    def poll_once(self) -> int:
        if not self.oracle_config.enabled or not self.storage.has_waiting_jobs():
            return 0
        try:
            health = self.client.health()
        except OracleUnavailableError:
            return 0
        if not isinstance(health, dict) or health.get("status") != "ready":
            return 0
        return self.storage.release_waiting_jobs()

    def close(self) -> None:
        if self._owns_client and hasattr(self.client, "close"):
            self.client.close()

