"""Bounded local worker lifecycle control for trusted administrators."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
from typing import Any

from ..domain import PipelineStage
from ..storage.instance_administration import instance_state_directory
from ..storage.worker_control import WorkerControlStore
from ..workers.registry import default_stage_handlers
from .context import AppContext


class WorkerControlError(RuntimeError):
    """A safe worker lifecycle operation could not be completed."""


class WorkerControlDisabled(WorkerControlError):
    """Local process creation is disabled for this API instance."""


def _profiles() -> dict[str, dict[str, Any]]:
    registered = tuple(stage for stage, _handler in default_stage_handlers())
    # INTERCHANGE_CREATE has a direct handler for compatibility, but it is not
    # a PostgreSQL ``stage_name`` and therefore cannot be passed to claim_jobs.
    # Managed profiles must contain only durable queue stage values.
    non_claimable = {PipelineStage.CLASSIFY, PipelineStage.INTERCHANGE_CREATE}
    cpu = tuple(stage for stage in registered if stage not in non_claimable)
    return {
        "cpu": {
            "id": "cpu",
            "label": "Processing worker",
            "description": "Runs local CPU processing stages.",
            "resource": "cpu",
            "stages": [stage.value for stage in cpu],
        },
        "ml": {
            "id": "ml",
            "label": "ML worker",
            "description": "Dispatches classification batches to Oracle Builder.",
            "resource": "gpu",
            "stages": [PipelineStage.CLASSIFY.value],
        },
    }


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class WorkerControlService:
    """Starts fixed worker profiles and requests cooperative database stops."""

    def __init__(self, context: AppContext):
        if context.repository is None:
            raise WorkerControlError("PostgreSQL is required for worker control.")
        self.context = context
        self.repository = context.repository
        self.settings = context.config.administration
        self.store = WorkerControlStore(instance_state_directory(context.config))

    @property
    def profiles(self) -> dict[str, dict[str, Any]]:
        profiles = _profiles()
        profiles["cpu"]["max_instances"] = int(self.settings.worker_limit)
        profiles["ml"]["max_instances"] = int(self.settings.ml_worker_limit)
        return profiles

    def _is_online(self, row: dict[str, Any]) -> bool:
        # ``starting`` is published before Popen so an immediate stop is not
        # lost. It is not proof the child imported successfully. Readiness
        # begins only with a heartbeat from the worker loop itself.
        if row.get("status") not in {"idle", "working", "draining"}:
            return False
        heartbeat = _parse_time(row.get("last_heartbeat"))
        if heartbeat is None:
            return False
        window = max(60, int(self.context.config.queue.heartbeat_interval_seconds) * 3)
        return heartbeat >= datetime.now(UTC) - timedelta(seconds=window)

    @staticmethod
    def _profile_for_capabilities(capabilities: Any) -> str:
        values = {str(value) for value in (capabilities or [])}
        if values == {PipelineStage.CLASSIFY.value}:
            return "ml"
        if PipelineStage.CLASSIFY.value not in values:
            return "cpu"
        return "custom"

    @staticmethod
    def _pid_start_token(pid: int) -> str | None:
        """Return an OS birth token without invoking a shell or user input."""

        try:
            import psutil

            process = psutil.Process(int(pid))
            if process.status() == psutil.STATUS_ZOMBIE:
                return None
            return f"{int(pid)}:{process.create_time():.6f}"
        except (ImportError, OSError, ValueError):
            # ``ps`` is retained for minimal non-Windows installations where
            # psutil is deliberately unavailable.
            if os.name == "nt":
                return None
        except Exception:  # psutil.Error is not an OSError on all platforms.
            return None

        try:
            result = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(int(pid))],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        token = result.stdout.strip()
        return token or None

    def _desktop_runtime(self):
        """Return the inherited desktop supervisor, if this API is owned by one."""

        value = os.environ.get("PELAGIA_DESKTOP_RUNTIME_CONFIG")
        if not value:
            return None
        try:
            from ..desktop.runtime import RuntimeConfig, RuntimeSupervisor

            return RuntimeSupervisor(RuntimeConfig.load(Path(value)))
        except (OSError, ValueError, RuntimeError) as exc:
            raise WorkerControlError("Desktop runtime ownership configuration is invalid.") from exc

    @staticmethod
    def _stop_unregistered_child(process: subprocess.Popen[bytes]) -> None:
        """Do not leave an API-created child behind if ledger admission fails."""

        try:
            process.terminate()
            process.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
            except OSError:
                pass

    @classmethod
    def _same_process(cls, row: dict[str, Any]) -> bool:
        pid = row.get("pid")
        if not pid:
            return False
        current = cls._pid_start_token(int(pid))
        expected = row.get("pid_start_token")
        return current is not None and expected is not None and current == expected

    def _registry_rows(self) -> list[dict[str, Any]]:
        return self.repository.list_worker_sessions(limit=1000, offset=0)

    def reconcile(self) -> None:
        """Adopt live children after API restart and release dead reservations."""

        sessions = {str(row["worker_id"]): row for row in self._registry_rows()}
        for managed in self.store.list(limit=1000):
            if managed.get("state") not in {"reserved", "starting", "running", "draining"}:
                continue
            worker_id = str(managed["worker_id"])
            session = sessions.get(worker_id)
            if session is not None and session.get("status") == "stopped":
                self.store.update(worker_id, state="exited", release=True)
                continue
            if session is not None and session.get("shutdown_requested"):
                self.store.update(worker_id, state="draining")
                continue
            if session is not None and self._is_online(session):
                self.store.update(worker_id, state="running")
                continue
            if self._same_process(managed):
                # The child may be starting or PostgreSQL may be temporarily
                # unavailable.  Keep its slot; never duplicate a live PID.
                continue
            created_at = _parse_time(managed.get("created_at"))
            if (
                managed.get("state") in {"reserved", "starting"}
                and not managed.get("pid")
                and created_at is not None
                and created_at >= datetime.now(UTC) - timedelta(seconds=60)
            ):
                # Another API process may be between its durable reservation
                # and Popen.  The SQLite transaction is deliberately short;
                # retain this bounded startup grace to avoid double-spawning.
                continue
            self.store.update(
                worker_id,
                state="failed" if managed.get("state") in {"reserved", "starting"} else "exited",
                error="Managed worker process is no longer running.",
                release=True,
            )

    def _capacity(self, registry: list[dict[str, Any]]) -> dict[str, int]:
        # Exclude every process identity ever created by this ledger.  A
        # recently crashed child's stale PostgreSQL heartbeat must not be
        # mistaken for an external worker and consume capacity twice.
        managed_ids = {str(row["worker_id"]) for row in self.store.list(limit=1000)}
        external = [
            row
            for row in registry
            if str(row.get("worker_id")) not in managed_ids and self._is_online(row)
            and row.get("status") != "stopped"
        ]
        return {
            "external_total": len(external),
            "external_ml": sum(
                PipelineStage.CLASSIFY.value in {str(value) for value in (row.get("capabilities") or [])}
                for row in external
            ),
        }

    def _spawn(self, worker_id: str, stages: list[str]) -> subprocess.Popen[bytes]:
        environment = os.environ.copy()
        # Keep database credentials out of argv/process listings.  Values come
        # only from the effective server configuration, never from HTTP input.
        environment["PELAGIA_DATABASE_DSN"] = str(self.context.config.database.dsn)
        environment["PELAGIA_DATABASE_SCHEMA"] = str(self.repository.schema)
        command = [
            sys.executable,
            "-m",
            "Pelagia",
            "worker_run",
            "--worker-id",
            worker_id,
            "--stages",
            ",".join(stages),
        ]
        return subprocess.Popen(
            command,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _reap(self, worker_id: str, process: subprocess.Popen[bytes], desktop_runtime: Any = None, birth_token: str | None = None) -> None:
        return_code = process.wait()
        state = "exited" if return_code == 0 else "failed"
        error = None if return_code == 0 else f"Worker process exited with status {return_code}."
        self.store.update(worker_id, state=state, error=error, release=True)
        if desktop_runtime is not None and birth_token is not None:
            try:
                desktop_runtime.release_api_worker(worker_id=worker_id, pid=process.pid, birth_token=birth_token)
            except RuntimeError:
                # Reconciliation must never leave the persistent worker slot
                # reserved merely because the desktop state file is gone.
                pass

    def start(
        self,
        *,
        profile: str,
        request_id: str,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.settings.worker_control_enabled:
            raise WorkerControlDisabled("Local worker process control is disabled for this API instance.")
        if profile not in self.profiles:
            raise WorkerControlError(f"Unknown worker profile {profile!r}.")
        request_id = str(request_id).strip()
        if not request_id or len(request_id) > 128 or any(ord(char) < 32 for char in request_id):
            raise WorkerControlError("request_id must be 1-128 printable characters.")

        self.reconcile()
        registry = self._registry_rows()
        capacity = self._capacity(registry)
        total_limit = max(0, int(self.settings.worker_limit) - capacity["external_total"])
        profile_limit = int(self.settings.worker_limit)
        if profile == "ml":
            profile_limit = max(0, int(self.settings.ml_worker_limit) - capacity["external_ml"])
        try:
            reservation, created = self.store.reserve(
                profile=profile,
                request_id=request_id,
                profile_limit=profile_limit,
                total_limit=total_limit,
            )
        except ValueError as exc:
            raise WorkerControlError(str(exc)) from exc
        if not created:
            if reservation.get("profile") != profile:
                raise WorkerControlError("request_id was already used for another worker profile.")
            return self._managed_response(reservation, self.repository.get_worker_session(str(reservation["worker_id"])))

        worker_id = str(reservation["worker_id"])
        stages = list(self.profiles[profile]["stages"])
        # Publish the identity before spawning so an immediate stop cannot race
        # the child's first heartbeat and disappear.
        self.repository.touch_worker(
            worker_id,
            status="starting",
            capabilities=stages,
            metadata={
                "managed_by": "pelagia_api",
                "managed_profile": profile,
                "request_id": request_id,
                "started_by": actor_id,
            },
            shutdown_requested=False,
        )
        try:
            process = self._spawn(worker_id, stages)
        except OSError as exc:
            self.store.update(worker_id, state="failed", error=type(exc).__name__, release=True)
            self.repository.touch_worker(
                worker_id,
                status="failed",
                capabilities=stages,
                metadata={
                    "managed_by": "pelagia_api",
                    "managed_profile": profile,
                    "request_id": request_id,
                    "started_by": actor_id,
                },
            )
            raise WorkerControlError("The managed worker process could not be started.") from exc
        token = self._pid_start_token(process.pid)
        desktop_runtime = None
        try:
            desktop_runtime = self._desktop_runtime()
            if desktop_runtime is not None:
                if token is None:
                    raise WorkerControlError("Could not establish an OS identity for the desktop-managed worker.")
                desktop_runtime.register_api_worker(
                    worker_id=worker_id,
                    profile=profile,
                    stages=stages,
                    pid=process.pid,
                    birth_token=token,
                )
        except (RuntimeError, WorkerControlError) as exc:
            self._stop_unregistered_child(process)
            self.store.update(worker_id, state="failed", error="desktop runtime rejected worker admission", release=True)
            self.repository.touch_worker(
                worker_id,
                status="failed",
                capabilities=stages,
                metadata={"managed_by": "pelagia_api", "managed_profile": profile, "request_id": request_id},
            )
            raise WorkerControlError("Desktop runtime rejected worker admission.") from exc
        managed = self.store.update(
            worker_id,
            state="starting",
            pid=process.pid,
            pid_start_token=token,
        )
        Thread(target=self._reap, args=(worker_id, process, desktop_runtime, token), daemon=True).start()
        return self._managed_response(managed or reservation, self.repository.get_worker_session(worker_id))

    def stop(
        self,
        *,
        worker_id: str,
        reason: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if len(worker_id) > 256 or any(ord(char) < 32 for char in worker_id):
            raise WorkerControlError("Invalid worker identifier.")
        if reason is not None and len(reason) > 500:
            raise WorkerControlError("Stop reason must be at most 500 characters.")
        session = self.repository.request_worker_shutdown(
            worker_id,
            reason=reason,
            actor_id=actor_id,
        )
        if session is None:
            raise KeyError(worker_id)
        managed = self.store.get(worker_id)
        if managed is not None and managed.get("state") not in {"exited", "failed"}:
            managed = self.store.update(worker_id, state="draining")
        return self._managed_response(managed, session)

    def _managed_response(
        self,
        managed: dict[str, Any] | None,
        session: dict[str, Any] | None,
    ) -> dict[str, Any]:
        base = dict(session or {})
        metadata = dict(base.get("metadata") or {})
        shutdown = bool(base.get("shutdown_requested"))
        if base.get("status") == "stopped":
            state = (managed or {}).get("state") or "stopped"
        elif shutdown:
            state = "draining"
        else:
            state = (managed or {}).get("state") or base.get("status") or "offline"
        return {
            "worker_id": str((managed or {}).get("worker_id") or base.get("worker_id") or ""),
            "profile": (managed or {}).get("profile") or self._profile_for_capabilities(base.get("capabilities")),
            "managed": managed is not None,
            "state": state,
            "online": self._is_online(base),
            "status": base.get("status"),
            "pid": (managed or {}).get("pid") or base.get("pid"),
            "capabilities": list(base.get("capabilities") or []),
            "leased_job_id": base.get("leased_job_id"),
            "shutdown_requested": shutdown,
            "shutdown_reason": metadata.get("shutdown_reason"),
            "last_heartbeat": base.get("last_heartbeat"),
            "request_id": (managed or {}).get("request_id"),
            "error": (managed or {}).get("error"),
        }

    def overview(self) -> dict[str, Any]:
        self.reconcile()
        registry = self._registry_rows()
        sessions = {str(row["worker_id"]): row for row in registry}
        managed = {str(row["worker_id"]): row for row in self.store.list(limit=500)}
        worker_ids = list(dict.fromkeys([*sessions, *managed]))
        workers = [self._managed_response(managed.get(key), sessions.get(key)) for key in worker_ids]
        online = [worker for worker in workers if worker["online"] and worker["status"] != "stopped"]
        return {
            "control_enabled": bool(self.settings.worker_control_enabled),
            "profiles": list(self.profiles.values()),
            "capacity": {
                "worker_limit": int(self.settings.worker_limit),
                "ml_worker_limit": int(self.settings.ml_worker_limit),
                "online": len(online),
                "online_ml": sum(
                    PipelineStage.CLASSIFY.value in set(worker["capabilities"])
                    for worker in online
                ),
            },
            "workers": workers,
        }

