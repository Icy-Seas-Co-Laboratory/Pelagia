"""Safe, fixed-shape supervision for a local Pelagia desktop runtime.

This is not a general process runner.  Its JSON configuration names only the
Pelagia API, fixed worker profiles, and an optional operator-installed SkerryKV
binary.  Every child is recorded with a process birth token before it can be
stopped again, which prevents PID reuse from targeting an unrelated process.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..domain import PipelineStage


class DesktopRuntimeError(RuntimeError):
    """A desktop runtime cannot safely perform the requested operation."""


_PROFILES = {"cpu", "ml"}
_STAGES = {stage.value for stage in PipelineStage} - {PipelineStage.INTERCHANGE_CREATE.value}
# HTTP requests drain before application lifespan shutdown.  Keep this below
# the supervisor's 10-second child termination budget so an idle bounded SSE
# or download cannot make an otherwise cooperative runtime stop look failed.
_API_GRACEFUL_SHUTDOWN_SECONDS = 5


def _absolute_path(value: object, name: str) -> Path:
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        raise DesktopRuntimeError(f"{name} must be an absolute path")
    return path


def _birth_token(pid: int) -> str | None:
    """Return an OS process birth identity without using shell interpolation."""

    try:
        import psutil

        process = psutil.Process(pid)
        if process.status() == psutil.STATUS_ZOMBIE:
            return None
        return f"{int(pid)}:{process.create_time():.6f}"
    except (ImportError, OSError, ValueError):
        return None
    except psutil.Error:
        return None


def _is_same_process(record: dict[str, Any]) -> bool:
    try:
        pid = int(record["pid"])
    except (KeyError, TypeError, ValueError):
        return False
    expected = record.get("birth_token")
    if not expected:
        return False
    return _birth_token(pid) == expected


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class WorkerConfig:
    identifier: str
    profile: str
    stages: tuple[str, ...]
    idle_sleep_seconds: float = 2.0
    requeue_interval_seconds: float = 30.0
    restart_policy: str = "always"

    @classmethod
    def from_mapping(cls, value: object) -> "WorkerConfig":
        if not isinstance(value, dict):
            raise DesktopRuntimeError("each worker must be an object")
        identifier = str(value.get("id", ""))
        if not identifier or identifier.startswith("-") or any(char.isspace() for char in identifier):
            raise DesktopRuntimeError("worker id must be a non-empty whitespace-free identifier")
        profile = str(value.get("profile", ""))
        if profile not in _PROFILES:
            raise DesktopRuntimeError("worker profile must be cpu or ml")
        stages = tuple(str(stage) for stage in value.get("stages", ()))
        if not stages or any(stage not in _STAGES for stage in stages):
            raise DesktopRuntimeError("worker stages must be durable Pelagia pipeline stages")
        if profile == "ml" and stages != (PipelineStage.CLASSIFY.value,):
            raise DesktopRuntimeError("ml workers must contain only the classify stage")
        if profile == "cpu" and PipelineStage.CLASSIFY.value in stages:
            raise DesktopRuntimeError("cpu workers cannot contain the classify stage")
        restart_policy = str(value.get("restart_policy", "always"))
        if restart_policy not in {"always", "never"}:
            raise DesktopRuntimeError("worker restart_policy must be always or never")
        return cls(
            identifier=identifier,
            profile=profile,
            stages=stages,
            idle_sleep_seconds=float(value.get("idle_sleep_seconds", 2.0)),
            requeue_interval_seconds=float(value.get("requeue_interval_seconds", 30.0)),
            restart_policy=restart_policy,
        )


@dataclass(frozen=True)
class ApiConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    enabled: bool = True

    @classmethod
    def from_mapping(cls, value: object) -> "ApiConfig":
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise DesktopRuntimeError("api must be an object")
        host = str(value.get("host", "127.0.0.1"))
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise DesktopRuntimeError("desktop API host must be loopback")
        port = int(value.get("port", 8000))
        if not 1 <= port <= 65535:
            raise DesktopRuntimeError("api port must be between 1 and 65535")
        return cls(host=host, port=port, enabled=bool(value.get("enabled", True)))


@dataclass(frozen=True)
class SkerryConfig:
    mode: str = "external"
    executable: Path | None = None
    root: Path | None = None

    @classmethod
    def from_mapping(cls, value: object) -> "SkerryConfig":
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise DesktopRuntimeError("skerry must be an object")
        mode = str(value.get("mode", "external"))
        if mode not in {"external", "managed"}:
            raise DesktopRuntimeError("skerry mode must be external or managed")
        if mode == "external":
            return cls(mode=mode)
        executable = _absolute_path(value.get("executable", ""), "skerry.executable")
        root = _absolute_path(value.get("root", ""), "skerry.root")
        return cls(mode=mode, executable=executable, root=root)


@dataclass(frozen=True)
class RuntimeConfig:
    source_path: Path
    state_directory: Path
    pelagia_config: Path
    python: Path
    api: ApiConfig = field(default_factory=ApiConfig)
    workers: tuple[WorkerConfig, ...] = ()
    skerry: SkerryConfig = field(default_factory=SkerryConfig)

    @classmethod
    def load(cls, path: Path, *, state_directory: Path | None = None) -> "RuntimeConfig":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise DesktopRuntimeError(f"cannot read runtime config: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise DesktopRuntimeError(f"runtime config is not JSON: {exc}") from exc
        if not isinstance(data, dict) or data.get("version") != 1:
            raise DesktopRuntimeError("runtime config must be a version 1 object")
        configured_state = _absolute_path(data.get("state_directory", ""), "state_directory")
        if state_directory is not None and configured_state != state_directory:
            raise DesktopRuntimeError("--state-directory does not match runtime config")
        pelagia_config = _absolute_path(data.get("pelagia_config", ""), "pelagia_config")
        python_value = data.get("python") or os.environ.get("PELAGIA_DESKTOP_PYTHON") or sys.executable
        python = _absolute_path(python_value, "python")
        workers = tuple(WorkerConfig.from_mapping(item) for item in data.get("workers", ()))
        if len({worker.identifier for worker in workers}) != len(workers):
            raise DesktopRuntimeError("worker ids must be unique")
        return cls(path.resolve(), configured_state, pelagia_config, python, ApiConfig.from_mapping(data.get("api")), workers, SkerryConfig.from_mapping(data.get("skerry")))


class RuntimeSupervisor:
    """Own the fixed desktop local service graph and nothing outside it."""

    def __init__(self, config: RuntimeConfig):
        self.config = config
        self.state_path = config.state_directory / "runtime.json"
        self.lock_path = config.state_directory / "runtime.lock"
        self.log_directory = config.state_directory / "logs"
        # Popen handles are process-local reaping capabilities, never durable
        # ownership. The JSON ledger remains authoritative across CLI calls.
        self._children: dict[int, tuple[str, subprocess.Popen[Any]]] = {}

    def _read_state(self) -> dict[str, Any] | None:
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def _write_state(self, state: dict[str, Any]) -> None:
        self.config.state_directory.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, self.state_path)

    def _lock(self) -> int:
        self.config.state_directory.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            raise DesktopRuntimeError(f"desktop runtime lock could not be opened: {exc}") from exc
        deadline = time.monotonic() + 5.0
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    if os.fstat(descriptor).st_size == 0:
                        os.write(descriptor, b"\0")
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    os.close(descriptor)
                    raise DesktopRuntimeError(
                        "another desktop runtime operation did not finish within 5 seconds"
                    ) from exc
                time.sleep(0.05)

        owner = {"pid": os.getpid(), "birth_token": _birth_token(os.getpid()), "created_at": time.time()}
        payload = json.dumps(owner, sort_keys=True).encode("utf-8")
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.write(descriptor, payload)
            os.ftruncate(descriptor, len(payload))
            os.fsync(descriptor)
        except OSError:
            self._unlock(descriptor)
            raise
        return descriptor

    def _unlock(self, descriptor: int) -> None:
        try:
            if os.name == "nt":
                import msvcrt
                try:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(descriptor)

    def _base_environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        for variable in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            environment.pop(variable, None)
        environment["PYTHONNOUSERSITE"] = "1"
        cache_directory = self.config.state_directory / "cache"
        cache_directory.mkdir(parents=True, exist_ok=True)
        (cache_directory / "numba").mkdir(exist_ok=True)
        (cache_directory / "matplotlib").mkdir(exist_ok=True)
        environment["PELAGIA_CONFIG"] = str(self.config.pelagia_config)
        # The local API passes this immutable, operator-owned path to its
        # WorkerControlService so UI-created workers join this same ledger.
        environment["PELAGIA_DESKTOP_RUNTIME_CONFIG"] = str(self.config.source_path)
        environment["PYTHONUNBUFFERED"] = "1"
        # The bundled private runtime lives in signed/read-only resources.
        # Scientific imports must never attempt bytecode or JIT cache writes
        # beside that interpreter.
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["NUMBA_CACHE_DIR"] = str(cache_directory / "numba")
        environment["MPLCONFIGDIR"] = str(cache_directory / "matplotlib")
        environment["XDG_CACHE_HOME"] = str(cache_directory)
        return environment

    def _start_child(self, name: str, command: list[str], environment: dict[str, str]) -> dict[str, Any]:
        self.log_directory.mkdir(parents=True, exist_ok=True)
        log_path = self.log_directory / f"{name}.log"
        stream = log_path.open("ab", buffering=0)
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env=environment,
            start_new_session=True,
            close_fds=True,
            creationflags=_creation_flags(),
        )
        stream.close()
        token = _birth_token(process.pid)
        if token is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            raise DesktopRuntimeError(f"could not record process identity for {name}")
        self._children[process.pid] = (token, process)
        return {"pid": process.pid, "birth_token": token, "command": command, "log": str(log_path)}

    def preflight(self, *, allow_owned_api_port: bool = False) -> dict[str, Any]:
        errors: list[str] = []
        if not self.config.pelagia_config.is_file():
            errors.append("pelagia_config does not exist")
        if not self.config.python.is_file():
            errors.append("python executable does not exist")
        if self.config.python.is_file() and not os.access(self.config.python, os.X_OK):
            errors.append("python executable is not executable")
        owned_api: object = None
        if allow_owned_api_port:
            state = self._read_state() or {}
            owned_api = (state.get("services") or {}).get("api")
        if self.config.api.enabled and not (isinstance(owned_api, dict) and _is_same_process(owned_api)):
            try:
                with socket.socket(socket.AF_INET6 if self.config.api.host == "::1" else socket.AF_INET) as probe:
                    # Match Uvicorn's POSIX listener semantics so a completed
                    # stop can restart immediately while old connections are
                    # still in TIME_WAIT. An active listener still owns the
                    # address and makes bind fail. Windows keeps its stricter
                    # default exclusivity.
                    if os.name != "nt":
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    probe.bind((self.config.api.host, self.config.api.port))
            except OSError as exc:
                errors.append(f"api port unavailable: {exc}")
        if self.config.skerry.mode == "managed":
            assert self.config.skerry.executable is not None and self.config.skerry.root is not None
            if not self.config.skerry.executable.is_file() or not os.access(self.config.skerry.executable, os.X_OK):
                errors.append("managed SkerryKV executable is unavailable")
            if not (self.config.skerry.root / "config.toml").is_file():
                errors.append("managed SkerryKV root must contain an existing config.toml; desktop runtime will not initialize storage")
        return {"ready": not errors, "errors": errors, "config": {"state_directory": str(self.config.state_directory), "pelagia_config": str(self.config.pelagia_config), "api": asdict(self.config.api)}}

    def status(self) -> dict[str, Any]:
        state = self._read_state()
        api_host = f"[{self.config.api.host}]" if self.config.api.host == "::1" else self.config.api.host
        api = {"url": f"http://{api_host}:{self.config.api.port}", "state": "stopped" if self.config.api.enabled else "disabled"}
        if state is None:
            return {"state": "stopped", "owned": False, "services": {}, "api": api}
        services = state.get("services", {})
        live = {
            name: not self._poll_owned_child(record) and _is_same_process(record)
            for name, record in services.items()
            if isinstance(record, dict)
        }
        supervisor_live = _is_same_process(state["supervisor"]) if isinstance(state.get("supervisor"), dict) else False
        required = self._required_service_names()
        missing = [name for name in required if not live.get(name, False)]
        drain_requested = bool(state.get("drain_requested"))
        startup_phase = str(state.get("startup_phase", "ready"))
        if drain_requested:
            lifecycle = "draining" if any(live.values()) or supervisor_live else "stopped"
        elif startup_phase in {"launching", "starting"}:
            # A child PID is not readiness. In particular, cold scientific
            # imports may keep uvicorn alive well before its HTTP factory is
            # ready, while this same supervisor operation still owns the lock.
            lifecycle = "starting" if any(live.values()) or supervisor_live else "stopped"
        elif startup_phase == "failed":
            lifecycle = "degraded" if any(live.values()) or supervisor_live else "stopped"
        elif missing:
            lifecycle = "degraded" if any(live.values()) or supervisor_live else "stopped"
        elif required or any(live.values()) or supervisor_live:
            lifecycle = "running"
        else:
            lifecycle = "stopped"
        if self.config.api.enabled and live.get("api"):
            api["state"] = "running" if startup_phase == "ready" else "starting" if startup_phase in {"launching", "starting"} else "unverified"
        return {"state": lifecycle, "owned": True, "instance_id": state.get("instance_id"), "services": services, "live": live, "supervisor_live": supervisor_live, "required_services": required, "missing_services": missing, "drain_requested": drain_requested, "startup_phase": startup_phase, "api": api}

    def _required_service_names(self) -> list[str]:
        required: list[str] = []
        if self.config.skerry.mode == "managed":
            required.append("skerry")
        if self.config.api.enabled:
            required.append("api")
        required.extend(
            f"worker:configured:{worker.identifier}"
            for worker in self.config.workers
            if worker.restart_policy == "always"
        )
        return required

    def _wait_for_api(self, record: dict[str, Any], timeout_seconds: float = 90.0) -> None:
        """Require an owned API readiness response before reporting success."""
        deadline = time.monotonic() + timeout_seconds
        last_error = "API did not accept a connection"
        while time.monotonic() < deadline:
            if not _is_same_process(record):
                raise DesktopRuntimeError("API exited before becoming ready")
            host = f"[{self.config.api.host}]" if self.config.api.host == "::1" else self.config.api.host
            try:
                with urlopen(f"http://{host}:{self.config.api.port}/health/ready", timeout=0.5) as response:  # noqa: S310 - fixed loopback configuration.
                    if response.status == 200:
                        return
                    last_error = f"health returned {response.status}"
            except (OSError, URLError) as exc:
                last_error = str(exc)
                time.sleep(0.1)
        raise DesktopRuntimeError(f"API did not become ready: {last_error}")

    def _start_services(self, *, recovery: bool = False) -> dict[str, Any]:
        descriptor = self._lock()
        try:
            current = self.status()
            if current["state"] == "running":
                raise DesktopRuntimeError("desktop runtime is already running")
            readiness = self.preflight(allow_owned_api_port=True) if recovery else self.preflight()
            if not readiness["ready"]:
                raise DesktopRuntimeError("preflight failed: " + "; ".join(readiness["errors"]))
            environment = self._base_environment()
            prior = self._read_state() or {}
            prior_services: dict[str, dict[str, Any]] = {
                name: record
                for name, record in (prior.get("services") or {}).items()
                if isinstance(record, dict)
            }
            # Recovery is additive: every old record remains available for
            # process-identity checks, and live children are never replaced.
            services = dict(prior_services)
            state = {
                "version": 1,
                "instance_id": prior.get("instance_id") or str(uuid.uuid4()),
                "started_at": prior.get("started_at") or time.time(),
                "startup_phase": "starting",
                "drain_requested": False,
                "services": services,
                **({"supervisor": prior["supervisor"]} if isinstance(prior.get("supervisor"), dict) else {}),
            }
            # Persist the retained graph before the first new child. A killed
            # launcher therefore leaves inspectable ownership, never an orphan.
            self._write_state(state)
            created: dict[str, dict[str, Any]] = {}
            try:
                if self.config.skerry.mode == "managed" and not _is_same_process(services.get("skerry", {})):
                    assert self.config.skerry.executable is not None and self.config.skerry.root is not None
                    services["skerry"] = self._start_child("skerry", [str(self.config.skerry.executable), "serve", "--config", str(self.config.skerry.root / "config.toml")], environment)
                    created["skerry"] = services["skerry"]
                    self._write_state(state)
                if self.config.api.enabled and not _is_same_process(services.get("api", {})):
                    services["api"] = self._start_child(
                        "api",
                        [
                            str(self.config.python),
                            "-m",
                            "uvicorn",
                            "Pelagia.api.app:create_app",
                            "--factory",
                            "--host",
                            self.config.api.host,
                            "--port",
                            str(self.config.api.port),
                            "--workers",
                            "1",
                            "--timeout-graceful-shutdown",
                            str(_API_GRACEFUL_SHUTDOWN_SECONDS),
                        ],
                        environment,
                    )
                    created["api"] = services["api"]
                    self._write_state(state)
                    self._wait_for_api(services["api"])
                elif self.config.api.enabled and recovery and prior.get("startup_phase") != "ready":
                    # A retained API from an interrupted/failed attempt is
                    # owned, but it is not ready until health is revalidated.
                    self._wait_for_api(services["api"])
                for worker in self.config.workers:
                    name = f"worker:configured:{worker.identifier}"
                    if _is_same_process(services.get(name, {})):
                        continue
                    if recovery and worker.restart_policy == "never":
                        continue
                    worker_environment = {**environment, "PELAGIA_WORKER_PROFILE": worker.profile}
                    # Only an explicit new runtime epoch clears the durable
                    # stop left by the prior epoch. Automatic repair must not
                    # undo a new administrator shutdown request.
                    if not recovery:
                        self._prepare_configured_worker_start(worker, worker_environment)
                    services[name] = {
                        **self._start_child(
                            f"worker-{worker.identifier}",
                            [str(self.config.python), "-m", "Pelagia.cli.app", "worker_run", "--worker-id", worker.identifier, "--stages", ",".join(worker.stages), "--idle-sleep-seconds", str(worker.idle_sleep_seconds), "--requeue-interval-seconds", str(worker.requeue_interval_seconds)],
                            worker_environment,
                        ),
                        "kind": "configured_worker",
                        "worker_id": worker.identifier,
                        "restart_policy": worker.restart_policy,
                    }
                    created[name] = services[name]
                    self._write_state(state)
            except Exception:
                self._stop_services(created.values(), force=True)
                # Never erase an old live identity on a failed partial repair.
                # A newly created child that resisted forceful cleanup also
                # stays recorded so a later stop cannot orphan it.
                state["services"] = {
                    **prior_services,
                    **{
                        name: record
                        for name, record in created.items()
                        if _is_same_process(record)
                    },
                }
                state["startup_phase"] = "failed"
                self._write_state(state)
                raise
            state["startup_phase"] = "ready"
            state["ready_at"] = time.time()
            self._write_state(state)
            return self.status()
        finally:
            self._unlock(descriptor)

    def start(self) -> dict[str, Any]:
        """Launch a detached persistent supervisor and wait for its ledger."""
        descriptor = self._lock()
        try:
            current = self.status()
            if current["state"] in {"running", "starting"}:
                raise DesktopRuntimeError("desktop runtime is already running or starting")
            readiness = self.preflight()
            if not readiness["ready"]:
                raise DesktopRuntimeError("preflight failed: " + "; ".join(readiness["errors"]))
            self.log_directory.mkdir(parents=True, exist_ok=True)
            log_path = self.log_directory / "supervisor.log"
            stream = log_path.open("ab", buffering=0)
            command = [str(self.config.python), "-m", "Pelagia.desktop", "--config", str(self.config.source_path), "serve"]
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, env=self._base_environment(), start_new_session=True, close_fds=True, creationflags=_creation_flags())
            stream.close()
            token = _birth_token(process.pid)
            if token is None:
                process.terminate()
                raise DesktopRuntimeError("could not record desktop supervisor process identity")
            self._write_state({"version": 1, "instance_id": str(uuid.uuid4()), "launching_at": time.time(), "startup_phase": "launching", "services": {}, "supervisor": {"pid": process.pid, "birth_token": token, "command": command, "log": str(log_path)}})
        finally:
            self._unlock(descriptor)
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            status = self.status()
            if status["state"] == "running" and status.get("startup_phase") == "ready":
                return status
            if not status.get("supervisor_live"):
                raise DesktopRuntimeError("desktop supervisor exited before services became ready")
            time.sleep(0.1)
        raise DesktopRuntimeError("desktop supervisor did not complete readiness within 100 seconds")

    def register_api_worker(
        self,
        *,
        worker_id: str,
        profile: str,
        stages: Iterable[str],
        pid: int,
        birth_token: str,
    ) -> None:
        """Atomically admit a fixed-profile worker launched by the local API."""

        worker = WorkerConfig.from_mapping({"id": worker_id, "profile": profile, "stages": list(stages)})
        record = {"pid": int(pid), "birth_token": birth_token}
        if not _is_same_process(record):
            raise DesktopRuntimeError("API worker exited before runtime ownership could be recorded")
        descriptor = self._lock()
        try:
            state = self._read_state()
            if state is None or state.get("shutdown_requested") or state.get("drain_requested"):
                raise DesktopRuntimeError("desktop runtime is draining or stopped; worker admission is closed")
            services = state.setdefault("services", {})
            name = f"worker:api:{worker.identifier}"
            existing = services.get(name)
            if isinstance(existing, dict) and _is_same_process(existing):
                raise DesktopRuntimeError("desktop runtime already owns this API worker id")
            services[name] = {
                **record,
                "kind": "api_worker",
                "worker_id": worker.identifier,
                "profile": worker.profile,
                "stages": list(worker.stages),
                "registered_at": time.time(),
            }
            self._write_state(state)
        finally:
            self._unlock(descriptor)

    def release_api_worker(self, *, worker_id: str, pid: int, birth_token: str) -> None:
        """Record an exact child exit while retaining its audit ledger."""

        descriptor = self._lock()
        try:
            state = self._read_state()
            if state is None:
                return
            record = (state.get("services") or {}).get(f"worker:api:{worker_id}")
            if isinstance(record, dict) and record.get("pid") == pid and record.get("birth_token") == birth_token:
                record["exited_at"] = time.time()
                self._write_state(state)
        finally:
            self._unlock(descriptor)

    @staticmethod
    def _worker_entries(services: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        return [
            (name, record)
            for name, record in services.items()
            if isinstance(record, dict)
            and (record.get("kind") in {"configured_worker", "api_worker"} or name.startswith("worker:"))
        ]

    def serve(self) -> dict[str, Any]:
        """Run as the durable supervisor process until explicitly stopped."""
        initial = self._start_services()
        restart_attempts = 0
        stopping = False

        def request_stop(_signum: int, _frame: object) -> None:
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGINT, request_stop)
        signal.signal(signal.SIGTERM, request_stop)
        while not stopping:
            time.sleep(1.0)
            status = self.status()
            state = self._read_state() or {}
            if state.get("shutdown_requested"):
                stopping = True
                break
            if status.get("drain_requested"):
                continue
            if status["state"] != "running":
                restart_attempts += 1
                if restart_attempts > 8:
                    state = self._read_state() or {}
                    state["supervisor_error"] = "restart budget exhausted after 8 failed recovery attempts"
                    state["restart_attempts"] = restart_attempts
                    self._write_state(state)
                    break
                try:
                    self._start_services(recovery=True)
                except DesktopRuntimeError as exc:
                    state = self._read_state() or {}
                    state["supervisor_error"] = str(exc)
                    state["restart_attempts"] = restart_attempts
                    self._write_state(state)
        state = self._read_state() or {}
        self._stop_services((record for record in state.get("services", {}).values() if isinstance(record, dict)), force=False)
        state["services"] = state.get("services", {})
        state["startup_phase"] = "stopped"
        state["supervisor_stopped_at"] = time.time()
        self._write_state(state)
        return {"state": "stopped", "restart_attempts": restart_attempts, "initial": initial}

    def _request_worker_drain(self, workers: Iterable[str], reason: str) -> list[str]:
        failures: list[str] = []
        environment = self._base_environment()
        for worker_id in workers:
            command = [str(self.config.python), "-m", "Pelagia.cli.app", "worker_shutdown", worker_id, "--reason", reason]
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment, check=False, timeout=15)
            if result.returncode != 0:
                failures.append(worker_id)
        return failures

    def _prepare_configured_worker_start(self, worker: WorkerConfig, environment: dict[str, str]) -> None:
        """Reopen one configured worker session before its process can start.

        A cooperative runtime stop leaves a durable shutdown request in the
        worker registry. Clearing it synchronously while this supervisor holds
        the runtime lock prevents a newly spawned fixed worker from inheriting
        the prior instance's stop request.
        """

        command = [
            str(self.config.python),
            "-m",
            "Pelagia.cli.app",
            "worker_resume",
            worker.identifier,
            "--stages",
            ",".join(worker.stages),
        ]
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=environment,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise DesktopRuntimeError(
                f"could not prepare configured worker session: {worker.identifier}"
            ) from exc
        if result.returncode != 0:
            raise DesktopRuntimeError(f"could not prepare configured worker session: {worker.identifier}")

    def drain(self, *, reason: str = "desktop runtime drain") -> dict[str, Any]:
        descriptor = self._lock()
        try:
            state = self._read_state()
            if state is None:
                return {"state": "stopped", "drain_requested": False, "workers": []}
            worker_entries = self._worker_entries(state.get("services", {}))
            workers = [str(record.get("worker_id") or name.rsplit(":", 1)[-1]) for name, record in worker_entries]
            failures = self._request_worker_drain(workers, reason)
            state["drain_requested"] = True
            state["drain_requested_at"] = time.time()
            state["drain_failures"] = failures
            self._write_state(state)
            return {"state": "draining", "drain_requested": True, "workers": workers, "failures": failures}
        finally:
            self._unlock(descriptor)

    def _poll_owned_child(self, record: dict[str, Any]) -> bool:
        """Poll and reap only the exact Popen child created by this instance."""

        try:
            pid = int(record["pid"])
            expected = str(record["birth_token"])
        except (KeyError, TypeError, ValueError):
            return False
        owned = self._children.get(pid)
        if owned is None or owned[0] != expected:
            return False
        process = owned[1]
        returncode = process.poll()
        if returncode is None:
            return False
        self._children.pop(pid, None)
        record["exit_code"] = int(returncode)
        record["exited_at"] = time.time()
        return True

    def _terminate(self, record: dict[str, Any], *, force: bool) -> bool:
        if self._poll_owned_child(record):
            return True
        if not _is_same_process(record):
            return False
        pid = int(record["pid"])
        try:
            if os.name == "nt":
                # A dedicated process group permits a cooperative Ctrl-Break
                # first.  Some background launch contexts have no console;
                # then psutil is the bounded fallback and never invokes a
                # shell/taskkill command.
                import psutil

                process = psutil.Process(pid)
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                except (AttributeError, OSError, psutil.Error):
                    descendants = process.children(recursive=True)
                    for child in descendants:
                        child.terminate()
                    process.terminate()
            else:
                os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self._poll_owned_child(record):
                return True
            if not _is_same_process(record):
                return True
            time.sleep(0.1)
        if force and not self._poll_owned_child(record) and _is_same_process(record):
            try:
                if os.name == "nt":
                    import psutil

                    process = psutil.Process(pid)
                    descendants = process.children(recursive=True)
                    for child in descendants:
                        child.kill()
                    process.kill()
                else:
                    os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if self._poll_owned_child(record) or not _is_same_process(record):
                    break
                time.sleep(0.05)
        return self._poll_owned_child(record) or not _is_same_process(record)

    def _stop_services(self, services: Iterable[dict[str, Any]], *, force: bool) -> None:
        for record in reversed(list(services)):
            self._terminate(record, force=force)

    def stop(self, *, force: bool = False, drain_seconds: float = 60.0) -> dict[str, Any]:
        descriptor = self._lock()
        try:
            state = self._read_state()
            if state is None:
                return {"state": "stopped", "stopped": []}
            services = state.get("services", {})
            worker_entries = self._worker_entries(services)
            worker_ids = [str(record.get("worker_id") or name.rsplit(":", 1)[-1]) for name, record in worker_entries]
            failures = self._request_worker_drain(worker_ids, "desktop runtime stop") if worker_ids else []
            deadline = time.monotonic() + min(max(float(drain_seconds), 0.0), 300.0)
            worker_records = [record for _name, record in worker_entries]
            while any(_is_same_process(record) for record in worker_records) and time.monotonic() < deadline:
                time.sleep(0.2)
            still_draining = [
                str(record.get("worker_id") or name.rsplit(":", 1)[-1])
                for name, record in worker_entries
                if _is_same_process(record)
            ]
            if still_draining and not force:
                state["drain_requested"] = True
                state["drain_requested_at"] = time.time()
                state["drain_failures"] = failures
                state["draining_workers"] = still_draining
                self._write_state(state)
                return {
                    "state": "draining",
                    "stopped": [],
                    "drain_failures": failures,
                    "still_draining": still_draining,
                    "next_action": "wait for workers or issue an explicit force stop",
                }
            if still_draining and force:
                for _name, record in worker_entries:
                    if _is_same_process(record):
                        self._terminate(record, force=True)
            supervisor = state.get("supervisor")
            if isinstance(supervisor, dict) and _is_same_process(supervisor):
                state["shutdown_requested"] = True
                state["drain_requested"] = True
                self._write_state(state)
                try:
                    os.kill(int(supervisor["pid"]), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and _is_same_process(supervisor):
                    time.sleep(0.1)
                if force and _is_same_process(supervisor):
                    self._terminate(supervisor, force=True)
                supervisor_live = _is_same_process(supervisor)
                # The supervisor performs its own cooperative child pass, but
                # its exit alone is not proof that those children exited. Read
                # the durable birth-checked ledger again before reporting a
                # completed stop, and apply the caller's force request to any
                # exact survivors after the supervisor has relinquished them.
                latest = self._read_state()
                if isinstance(latest, dict):
                    state = latest
                    services = state.get("services", {})
                ordered = [name for name, _record in self._worker_entries(services)] + [
                    name for name in ("api", "skerry") if name in services
                ]
                stopped: list[str] = []
                if force:
                    for name in ordered:
                        record = services.get(name)
                        if isinstance(record, dict) and _is_same_process(record):
                            if self._terminate(record, force=True):
                                stopped.append(name)
                still_live = {
                    name: _is_same_process(record)
                    for name, record in services.items()
                    if isinstance(record, dict)
                }
                any_child_live = any(still_live.values())
                if not supervisor_live:
                    state["services"] = services
                    state["stopped_at"] = time.time()
                    state["stop_failures"] = failures
                    self._write_state(state)
                return {
                    "state": "stopping" if supervisor_live or any_child_live else "stopped",
                    "stopped": stopped,
                    "drain_failures": failures,
                    "supervisor_live": supervisor_live,
                    "still_live": still_live,
                    **({"next_action": "wait for shutdown or issue an explicit force stop"} if supervisor_live or any_child_live else {}),
                }
            stopped: list[str] = []
            # Stop worker processes first, then API and finally owned storage.
            ordered = [name for name, _record in worker_entries] + [name for name in ("api", "skerry") if name in services]
            for name in ordered:
                if self._terminate(services[name], force=force):
                    stopped.append(name)
            state["stopped_at"] = time.time()
            state["stop_failures"] = failures
            state["services"] = services
            self._write_state(state)
            still_live = self.status().get("live", {})
            return {
                "state": "stopping" if any(still_live.values()) else "stopped",
                "stopped": stopped,
                "drain_failures": failures,
                "still_live": still_live,
                **({"next_action": "wait for shutdown or issue an explicit force stop"} if any(still_live.values()) else {}),
            }
        finally:
            self._unlock(descriptor)
