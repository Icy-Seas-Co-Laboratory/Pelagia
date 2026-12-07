from __future__ import annotations

import json
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Pelagia.desktop.runtime import DesktopRuntimeError, RuntimeConfig, RuntimeSupervisor, _is_same_process
from Pelagia.desktop import service as desktop_service
from Pelagia.desktop import runtime as desktop_runtime


def _config(tmp_path: Path, **overrides: object) -> Path:
    pelagia = tmp_path / "pelagia.toml"
    # An API subprocess must never attach to a developer's default database.
    pelagia.write_text("[database]\ndsn = 'postgresql://127.0.0.1:1/pelagia_desktop_test?connect_timeout=1'\n", encoding="utf-8")
    document: dict[str, object] = {
        "version": 1,
        "state_directory": str(tmp_path / "state"),
        "pelagia_config": str(pelagia),
        "python": sys.executable,
        "api": {"enabled": False},
    }
    document.update(overrides)
    path = tmp_path / "desktop-runtime.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_preflight_requires_existing_config_and_private_python(tmp_path):
    path = _config(tmp_path, pelagia_config=str(tmp_path / "missing.toml"), python=str(tmp_path / "missing-python"))
    result = RuntimeSupervisor(RuntimeConfig.load(path)).preflight()
    assert result["ready"] is False
    assert "pelagia_config does not exist" in result["errors"]
    assert "python executable does not exist" in result["errors"]


def test_runtime_rejects_non_loopback_api_and_untrusted_worker_shapes(tmp_path):
    path = _config(tmp_path, api={"host": "0.0.0.0", "port": 8000})
    with pytest.raises(DesktopRuntimeError, match="loopback"):
        RuntimeConfig.load(path)

    path = _config(tmp_path, workers=[{"id": "cpu-1", "profile": "cpu", "stages": ["classify"]}])
    with pytest.raises(DesktopRuntimeError, match="cannot contain"):
        RuntimeConfig.load(path)

    path = _config(tmp_path, workers=[{"id": "cpu-1", "profile": "shell", "stages": ["preprocess_frames"]}])
    with pytest.raises(DesktopRuntimeError, match="cpu or ml"):
        RuntimeConfig.load(path)


def test_supervisor_does_not_stop_pid_with_mismatched_birth_identity(tmp_path):
    config = RuntimeConfig.load(_config(tmp_path))
    supervisor = RuntimeSupervisor(config)
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert supervisor._terminate({"pid": process.pid, "birth_token": "wrong"}, force=True) is False
        assert process.poll() is None
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_terminate_reaps_exact_direct_child_before_force_escalation(monkeypatch):
    record = {"pid": 123, "birth_token": "123:1"}
    signals: list[tuple[int, int]] = []
    fake_signal = SimpleNamespace(SIGTERM=15, SIGKILL=9)
    process = SimpleNamespace(poll=Mock(side_effect=(None, -fake_signal.SIGTERM)))
    supervisor = RuntimeSupervisor.__new__(RuntimeSupervisor)
    supervisor._children = {123: ("123:1", process)}
    monkeypatch.setattr(desktop_runtime, "_is_same_process", lambda _record: True)
    monkeypatch.setattr(
        desktop_runtime,
        "os",
        SimpleNamespace(name="posix", killpg=lambda pid, sig: signals.append((pid, sig))),
    )
    monkeypatch.setattr(desktop_runtime, "signal", fake_signal)

    assert supervisor._terminate(record, force=True) is True
    assert signals == [(123, fake_signal.SIGTERM)]
    assert record["exit_code"] == -fake_signal.SIGTERM
    assert 123 not in supervisor._children


def test_owned_popen_poll_requires_exact_birth_identity():
    process = SimpleNamespace(poll=Mock(return_value=0))
    supervisor = RuntimeSupervisor.__new__(RuntimeSupervisor)
    supervisor._children = {123: ("123:1", process)}

    assert supervisor._poll_owned_child({"pid": 123, "birth_token": "mismatch"}) is False
    process.poll.assert_not_called()
    assert supervisor._poll_owned_child({"pid": 123, "birth_token": "123:1"}) is True


def test_status_reaps_exited_process_local_child_handle(tmp_path):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path, api={"enabled": True, "port": 8765},
    )))
    supervisor._write_state({
        "version": 1,
        "startup_phase": "ready",
        "services": {"api": {"pid": 123, "birth_token": "123:1"}},
    })
    supervisor._children = {123: ("123:1", SimpleNamespace(poll=Mock(return_value=7)))}

    status = supervisor.status()

    assert status["live"] == {"api": False}
    assert status["state"] == "stopped"
    assert not supervisor._children


def test_force_stop_does_not_treat_permission_denial_as_process_exit(monkeypatch):
    supervisor = RuntimeSupervisor.__new__(RuntimeSupervisor)
    supervisor._children = {}
    record = {"pid": 123, "birth_token": "123:1"}
    signals: list[int] = []

    def kill_group(_pid, sent_signal):
        signals.append(sent_signal)
        if sent_signal == fake_signal.SIGKILL:
            raise PermissionError("denied")

    fake_signal = SimpleNamespace(SIGTERM=15, SIGKILL=9)
    monkeypatch.setattr(desktop_runtime, "_is_same_process", lambda _record: True)
    monkeypatch.setattr(
        desktop_runtime,
        "os",
        SimpleNamespace(name="posix", killpg=kill_group),
    )
    monkeypatch.setattr(desktop_runtime, "signal", fake_signal)
    monkeypatch.setattr(desktop_runtime.time, "monotonic", Mock(side_effect=(0, 11)))

    with pytest.raises(PermissionError, match="denied"):
        supervisor._terminate(record, force=True)
    assert signals == [fake_signal.SIGTERM, fake_signal.SIGKILL]


def test_start_records_only_fixed_service_shapes_and_stop_reuses_identity(tmp_path, monkeypatch):
    config = RuntimeConfig.load(_config(tmp_path, workers=[{"id": "cpu-1", "profile": "cpu", "stages": ["preprocess_frames"]}]))
    supervisor = RuntimeSupervisor(config)
    recorded: list[tuple[str, list[str]]] = []

    def fake_start(name, command, _environment):
        recorded.append((name, command))
        return {"pid": 99, "birth_token": "99:0", "command": command, "log": str(tmp_path / f"{name}.log")}

    monkeypatch.setattr(supervisor, "_start_child", fake_start)
    monkeypatch.setattr(supervisor, "_prepare_configured_worker_start", lambda *_args: None)
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda _record: False)
    started = supervisor._start_services()
    assert recorded == [(
        "worker-cpu-1",
        [sys.executable, "-m", "Pelagia.cli.app", "worker_run", "--worker-id", "cpu-1", "--stages", "preprocess_frames", "--idle-sleep-seconds", "2.0", "--requeue-interval-seconds", "30.0"],
    )]
    assert started["state"] == "stopped"
    assert supervisor._read_state()["services"]["worker:configured:cpu-1"]["birth_token"] == "99:0"


def test_api_http_shutdown_is_bounded_inside_supervisor_termination_grace(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        api={"host": "127.0.0.1", "port": 8765, "enabled": True},
    )))
    recorded: list[str] = []

    def fake_start(_name, command, _environment):
        recorded.extend(command)
        return {"pid": 99, "birth_token": "api-live"}

    monkeypatch.setattr(supervisor, "_start_child", fake_start)
    monkeypatch.setattr(supervisor, "_wait_for_api", lambda _record: None)
    monkeypatch.setattr(
        desktop_runtime,
        "_is_same_process",
        lambda record: record.get("birth_token") == "api-live",
    )

    assert supervisor._start_services()["state"] == "running"
    option = recorded.index("--timeout-graceful-shutdown")
    assert recorded[option + 1] == "5"
    assert int(recorded[option + 1]) < 10


def test_api_worker_registration_rejects_drain_and_is_not_recreated(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path)))
    supervisor._write_state({"version": 1, "services": {}, "drain_requested": True})
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda _record: True)
    with pytest.raises(DesktopRuntimeError, match="admission is closed"):
        supervisor.register_api_worker(
            worker_id="ui-cpu-1",
            profile="cpu",
            stages=["preprocess_frames"],
            pid=123,
            birth_token="123:1",
        )

    supervisor._write_state({
        "version": 1,
        "services": {"worker:api:ui-cpu-1": {"pid": 123, "birth_token": "123:1", "kind": "api_worker", "worker_id": "ui-cpu-1"}},
    })
    monkeypatch.setattr(supervisor, "preflight", lambda: {"ready": True, "errors": []})
    monkeypatch.setattr(supervisor, "status", lambda: {"state": "stopped"})
    monkeypatch.setattr(supervisor, "_start_child", lambda *_args: pytest.fail("API workers must not be recreated"))
    supervisor._start_services()
    assert "worker:api:ui-cpu-1" in supervisor._read_state()["services"]


def test_alive_api_is_starting_until_persisted_readiness_phase(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path, api={"enabled": True, "port": 8765})))
    supervisor._write_state({
        "version": 1,
        "startup_phase": "starting",
        "services": {"api": {"pid": 123, "birth_token": "api-live"}},
    })
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda record: record.get("birth_token") == "api-live")
    status = supervisor.status()
    assert status["state"] == "starting"
    assert status["startup_phase"] == "starting"
    assert status["api"] == {"url": "http://127.0.0.1:8765", "state": "starting"}


def test_runtime_environment_keeps_scientific_caches_outside_resources(tmp_path, monkeypatch):
    for variable in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        monkeypatch.setenv(variable, "/untrusted/ambient-python")
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path)))
    environment = supervisor._base_environment()
    assert environment["PYTHONDONTWRITEBYTECODE"] == "1"
    assert environment["PYTHONNOUSERSITE"] == "1"
    assert not {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}.intersection(environment)
    assert environment["NUMBA_CACHE_DIR"].startswith(str(supervisor.config.state_directory / "cache"))
    assert environment["MPLCONFIGDIR"].startswith(str(supervisor.config.state_directory / "cache"))


def test_configured_worker_session_is_reopened_before_spawn(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        workers=[{"id": "fixed-cpu", "profile": "cpu", "stages": ["preprocess_frames"]}],
    )))
    worker = supervisor.config.workers[0]
    environment = supervisor._base_environment()
    captured = {}

    def run(command, **kwargs):
        captured.update(command=command, kwargs=kwargs)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(desktop_runtime.subprocess, "run", run)

    supervisor._prepare_configured_worker_start(worker, environment)

    assert captured["command"] == [
        sys.executable,
        "-m",
        "Pelagia.cli.app",
        "worker_resume",
        "fixed-cpu",
        "--stages",
        "preprocess_frames",
    ]
    assert captured["kwargs"]["env"] is environment
    assert captured["kwargs"]["check"] is False


def test_dead_required_api_with_live_ui_worker_is_degraded_and_recovers(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path, api={"enabled": True, "port": 8765})))
    state = {
        "version": 1,
        "services": {
            "api": {"pid": 1, "birth_token": "api-dead"},
            "worker:api:ui-cpu": {"pid": 2, "birth_token": "ui-live", "kind": "api_worker", "worker_id": "ui-cpu"},
        },
        "supervisor": {"pid": 3, "birth_token": "supervisor-live"},
    }
    monkeypatch.setattr(supervisor, "_read_state", lambda: state)
    monkeypatch.setattr(
        "Pelagia.desktop.runtime._is_same_process",
        lambda record: record.get("birth_token") in {"ui-live", "supervisor-live"},
    )
    assert supervisor.status()["state"] == "degraded"
    assert supervisor.status()["missing_services"] == ["api"]

    starts: list[bool] = []
    stopped: list[list[dict]] = []
    statuses = iter(({"state": "degraded", "drain_requested": False}, {"state": "running", "drain_requested": False}))
    monkeypatch.setattr(supervisor, "_start_services", lambda *, recovery=False: starts.append(recovery) or {"state": "running"})
    monkeypatch.setattr(supervisor, "status", lambda: next(statuses))
    monkeypatch.setattr(supervisor, "_stop_services", lambda records, **_kwargs: stopped.append(list(records)))
    sleeps = {"count": 0}

    def sleep(_seconds):
        sleeps["count"] += 1
        if sleeps["count"] == 2:
            state["shutdown_requested"] = True

    monkeypatch.setattr("Pelagia.desktop.runtime.time.sleep", sleep)
    supervisor.serve()
    assert starts == [False, True]
    assert stopped == [[state["services"]["api"], state["services"]["worker:api:ui-cpu"]]]


def test_recovery_starts_missing_api_without_signaling_live_configured_worker(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        api={"enabled": True, "port": 8765},
        workers=[{"id": "cpu-1", "profile": "cpu", "stages": ["preprocess_frames"]}],
    )))
    live_worker = {
        "pid": 2,
        "birth_token": "worker-live",
        "kind": "configured_worker",
        "worker_id": "cpu-1",
        "restart_policy": "always",
    }
    supervisor._write_state({
        "version": 1,
        "instance_id": "stable-instance",
        "startup_phase": "ready",
        "services": {"api": {"pid": 1, "birth_token": "api-dead"}, "worker:configured:cpu-1": live_worker},
    })
    live_tokens = {"worker-live", "api-new"}
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda record: record.get("birth_token") in live_tokens)
    started: list[str] = []

    def start_child(name, _command, _environment):
        started.append(name)
        return {"pid": 3, "birth_token": "api-new"}

    monkeypatch.setattr(supervisor, "_start_child", start_child)
    monkeypatch.setattr(supervisor, "_wait_for_api", lambda _record: None)
    monkeypatch.setattr(supervisor, "_stop_services", lambda *_args, **_kwargs: pytest.fail("successful recovery must not stop live services"))

    result = supervisor._start_services(recovery=True)

    assert result["state"] == "running"
    assert started == ["api"]
    recovered = supervisor._read_state()
    assert recovered["instance_id"] == "stable-instance"
    assert recovered["services"]["worker:configured:cpu-1"] == live_worker


def test_recovery_retains_live_api_and_ignores_its_occupied_port(tmp_path, monkeypatch):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
            tmp_path,
            api={"host": "127.0.0.1", "port": port, "enabled": True},
            workers=[{"id": "cpu-1", "profile": "cpu", "stages": ["preprocess_frames"]}],
        )))
        live_api = {"pid": 1, "birth_token": "api-live"}
        supervisor._write_state({"version": 1, "startup_phase": "ready", "services": {"api": live_api}})
        live_tokens = {"api-live", "worker-new"}
        monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda record: record.get("birth_token") in live_tokens)
        assert supervisor.preflight()["ready"] is False
        assert supervisor.preflight(allow_owned_api_port=True)["ready"] is True

        started: list[str] = []

        def start_child(name, _command, _environment):
            started.append(name)
            return {"pid": 2, "birth_token": "worker-new"}

        monkeypatch.setattr(supervisor, "_start_child", start_child)
        monkeypatch.setattr(
            supervisor,
            "_prepare_configured_worker_start",
            lambda *_args: pytest.fail("automatic recovery must preserve a new administrator shutdown request"),
        )
        result = supervisor._start_services(recovery=True)

    assert result["state"] == "running"
    assert started == ["worker-cpu-1"]
    assert supervisor._read_state()["services"]["api"] == live_api


@pytest.mark.parametrize(("os_name", "expects_reuse"), [("posix", True), ("nt", False)])
def test_api_port_probe_matches_platform_listener_reuse(tmp_path, monkeypatch, os_name, expects_reuse):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        api={"host": "127.0.0.1", "port": 8765, "enabled": True},
    )))
    options = []
    bound = []

    class Probe:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def setsockopt(self, *args): options.append(args)
        def bind(self, address): bound.append(address)

    monkeypatch.setattr(desktop_runtime.os, "name", os_name)
    monkeypatch.setattr(desktop_runtime.socket, "socket", lambda *_args: Probe())

    assert supervisor.preflight()["ready"] is True
    assert bool(options) is expects_reuse
    if expects_reuse:
        assert options == [(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)]
    assert bound == [("127.0.0.1", 8765)]


def test_recovery_does_not_restart_dead_never_policy_worker(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        api={"enabled": True, "port": 8765},
        workers=[{
            "id": "one-shot",
            "profile": "cpu",
            "stages": ["preprocess_frames"],
            "restart_policy": "never",
        }],
    )))
    supervisor._write_state({
        "version": 1,
        "startup_phase": "ready",
        "services": {
            "api": {"pid": 1, "birth_token": "api-dead"},
            "worker:configured:one-shot": {
                "pid": 2,
                "birth_token": "worker-dead",
                "kind": "configured_worker",
                "worker_id": "one-shot",
                "restart_policy": "never",
            },
        },
    })
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda record: record.get("birth_token") == "api-new")
    started: list[str] = []

    def start_child(name, _command, _environment):
        started.append(name)
        return {"pid": 3, "birth_token": "api-new"}

    monkeypatch.setattr(supervisor, "_start_child", start_child)
    monkeypatch.setattr(supervisor, "_wait_for_api", lambda _record: None)
    supervisor._start_services(recovery=True)

    assert started == ["api"]
    assert supervisor._read_state()["services"]["worker:configured:one-shot"]["birth_token"] == "worker-dead"


def test_failed_recovery_cleans_up_only_new_children_and_restores_live_ledger(tmp_path, monkeypatch):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(
        tmp_path,
        api={"enabled": True, "port": 8765},
        workers=[{"id": "cpu-1", "profile": "cpu", "stages": ["preprocess_frames"]}],
    )))
    live_worker = {
        "pid": 2,
        "birth_token": "worker-live",
        "kind": "configured_worker",
        "worker_id": "cpu-1",
        "restart_policy": "always",
    }
    supervisor._write_state({
        "version": 1,
        "instance_id": "stable-instance",
        "startup_phase": "ready",
        "services": {"api": {"pid": 1, "birth_token": "api-dead"}, "worker:configured:cpu-1": live_worker},
    })
    live_tokens = {"worker-live", "api-new"}
    monkeypatch.setattr("Pelagia.desktop.runtime._is_same_process", lambda record: record.get("birth_token") in live_tokens)
    monkeypatch.setattr(supervisor, "_start_child", lambda *_args: {"pid": 3, "birth_token": "api-new"})
    monkeypatch.setattr(supervisor, "_wait_for_api", lambda _record: (_ for _ in ()).throw(DesktopRuntimeError("not ready")))
    stopped: list[list[dict]] = []

    def stop_services(records, *, force):
        stopped.append(list(records))
        assert force is True
        live_tokens.remove("api-new")

    monkeypatch.setattr(supervisor, "_stop_services", stop_services)

    with pytest.raises(DesktopRuntimeError, match="not ready"):
        supervisor._start_services(recovery=True)

    assert stopped == [[{"pid": 3, "birth_token": "api-new"}]]
    failed = supervisor._read_state()
    assert failed["startup_phase"] == "failed"
    assert failed["instance_id"] == "stable-instance"
    assert failed["services"]["worker:configured:cpu-1"] == live_worker
    assert failed["services"]["api"]["birth_token"] == "api-dead"


def test_managed_skerry_never_initializes_missing_storage(tmp_path):
    executable = tmp_path / "skerry"
    executable.write_text("", encoding="utf-8")
    executable.chmod(0o755)
    root = tmp_path / "skerry-root"
    root.mkdir()
    config = RuntimeConfig.load(_config(tmp_path, skerry={"mode": "managed", "executable": str(executable), "root": str(root)}))
    result = RuntimeSupervisor(config).preflight()
    assert result["ready"] is False
    assert any("config.toml" in item for item in result["errors"])


def test_stale_lock_metadata_does_not_lock_after_os_owner_releases(tmp_path):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path)))
    supervisor.config.state_directory.mkdir(parents=True)
    supervisor.lock_path.write_text(json.dumps({"pid": 999_999, "birth_token": "999999:0"}), encoding="utf-8")
    descriptor = supervisor._lock()
    try:
        assert supervisor.lock_path.exists()
    finally:
        supervisor._unlock(descriptor)
    assert supervisor.lock_path.exists()

    second = supervisor._lock()
    supervisor._unlock(second)
    assert supervisor.lock_path.exists()


def test_real_concurrent_lock_contender_cannot_own_lock_until_release(tmp_path):
    config_path = _config(tmp_path)
    supervisor = RuntimeSupervisor(RuntimeConfig.load(config_path))
    descriptor = supervisor._lock()
    ready = tmp_path / "contender-ready"
    acquired = tmp_path / "contender-acquired"
    script = """
import sys
from pathlib import Path
from Pelagia.desktop.runtime import RuntimeConfig, RuntimeSupervisor
config_path, ready, acquired = map(Path, sys.argv[1:])
supervisor = RuntimeSupervisor(RuntimeConfig.load(config_path))
ready.write_text('ready', encoding='utf-8')
descriptor = supervisor._lock()
try:
    acquired.write_text('acquired', encoding='utf-8')
finally:
    supervisor._unlock(descriptor)
"""
    contender = subprocess.Popen([
        sys.executable, "-c", script, str(config_path), str(ready), str(acquired),
    ])
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and contender.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists()
        time.sleep(0.2)
        assert not acquired.exists()
    finally:
        supervisor._unlock(descriptor)
        try:
            contender.wait(timeout=5)
        except subprocess.TimeoutExpired:
            contender.terminate()
            contender.wait(timeout=5)

    assert contender.returncode == 0
    assert acquired.exists()


def test_real_api_child_reaches_http_readiness_and_stops(tmp_path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config = RuntimeConfig.load(_config(tmp_path, api={"host": "127.0.0.1", "port": port, "enabled": True}))
    supervisor = RuntimeSupervisor(config)
    started = supervisor._start_services()
    assert started["state"] == "running"
    result = supervisor.stop(force=True, drain_seconds=0)
    assert "api" in result["stopped"]


@pytest.mark.parametrize("force", [False, True])
def test_stop_rechecks_children_after_supervisor_exit(tmp_path, monkeypatch, force):
    supervisor = RuntimeSupervisor(RuntimeConfig.load(_config(tmp_path, api={"enabled": True, "port": 8765})))
    state = {
        "version": 1,
        "services": {"api": {"pid": 102, "birth_token": "api-live"}},
        "supervisor": {"pid": 101, "birth_token": "supervisor-live"},
    }
    supervisor._write_state(state)
    live = {"api-live", "supervisor-live"}
    monkeypatch.setattr(
        "Pelagia.desktop.runtime._is_same_process",
        lambda record: record.get("birth_token") in live,
    )

    def signal_supervisor(pid, _signal):
        assert pid == 101
        live.discard("supervisor-live")

    terminated = []

    def terminate(record, *, force):
        terminated.append((record["birth_token"], force))
        live.discard(record["birth_token"])
        return True

    monkeypatch.setattr("Pelagia.desktop.runtime.os.kill", signal_supervisor)
    monkeypatch.setattr(supervisor, "_terminate", terminate)

    result = supervisor.stop(force=force, drain_seconds=0)

    if force:
        assert result["state"] == "stopped"
        assert result["still_live"]["api"] is False
        assert terminated == [("api-live", True)]
    else:
        assert result["state"] == "stopping"
        assert result["still_live"]["api"] is True
        assert terminated == []


def test_cli_start_detaches_a_supervisor_and_stop_drains_owned_graph(tmp_path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config_path = _config(tmp_path, api={"host": "127.0.0.1", "port": port, "enabled": True})
    command = [sys.executable, "-m", "Pelagia.desktop", "--config", str(config_path)]
    started = subprocess.run([*command, "start"], text=True, capture_output=True, check=True, timeout=120)
    assert json.loads(started.stdout)["state"] == "running"
    status = subprocess.run([*command, "status"], text=True, capture_output=True, check=True, timeout=10)
    assert json.loads(status.stdout)["supervisor_live"] is True
    state = RuntimeSupervisor(RuntimeConfig.load(config_path))._read_state()
    owned = [state["supervisor"], *state["services"].values()]
    stopped = subprocess.run([*command, "stop", "--drain-seconds", "0", "--force"], text=True, capture_output=True, check=True, timeout=30)
    stopped_payload = json.loads(stopped.stdout)
    assert stopped_payload["state"] == "stopped"
    assert stopped_payload["supervisor_live"] is False
    assert not any(_is_same_process(record) for record in owned)

    restarted = subprocess.run([*command, "start"], text=True, capture_output=True, check=True, timeout=120)
    assert json.loads(restarted.stdout)["state"] == "running"
    restarted_state = RuntimeSupervisor(RuntimeConfig.load(config_path))._read_state()
    restarted_owned = [restarted_state["supervisor"], *restarted_state["services"].values()]
    forced = subprocess.run([*command, "stop", "--drain-seconds", "0", "--force"], text=True, capture_output=True, check=True, timeout=45)
    assert json.loads(forced.stdout)["state"] == "stopped"
    assert not any(_is_same_process(record) for record in restarted_owned)


def test_service_render_uses_fixed_supervisor_command(tmp_path, monkeypatch):
    config_path = _config(tmp_path)
    config = RuntimeConfig.load(config_path)
    destination = tmp_path / "org.icyseas.pelagia-server.plist"
    monkeypatch.setattr(desktop_service, "_paths", lambda _label: (tmp_path, destination))
    monkeypatch.setattr(desktop_service.sys, "platform", "darwin")
    rendered = desktop_service.render(config, "org.icyseas.pelagia-server")
    assert rendered == destination
    payload = __import__("plistlib").loads(destination.read_bytes())
    assert payload["ProgramArguments"] == [sys.executable, "-m", "Pelagia.desktop", "--config", str(config_path.resolve()), "serve"]


def test_service_render_supports_systemd_user_and_windows_task_scheduler(tmp_path, monkeypatch):
    config = RuntimeConfig.load(_config(tmp_path))
    label = "org.icyseas.pelagia-server"
    linux_destination = tmp_path / f"{label}.service"
    monkeypatch.setattr(desktop_service, "_paths", lambda _label: (tmp_path, linux_destination))
    monkeypatch.setattr(desktop_service.sys, "platform", "linux")
    monkeypatch.setattr(desktop_service.os, "name", "posix")
    desktop_service.render(config, label)
    assert "ExecStart=" + __import__("shlex").join([sys.executable, "-m", "Pelagia.desktop", "--config", str(config.source_path), "serve"]) in linux_destination.read_text(encoding="utf-8")

    windows_destination = tmp_path / f"{label}.xml"
    monkeypatch.setattr(desktop_service, "_paths", lambda _label: (tmp_path, windows_destination))
    monkeypatch.setattr(desktop_service.os, "name", "nt")
    monkeypatch.setattr(desktop_service, "_windows_sid", lambda: "S-1-5-21-12345")
    desktop_service.render(config, label)
    assert "Pelagia.desktop" in windows_destination.read_text(encoding="utf-16")
    assert desktop_service._is_owned_definition(windows_destination)


def test_service_refuses_to_replace_an_unowned_definition(tmp_path, monkeypatch):
    config = RuntimeConfig.load(_config(tmp_path))
    destination = tmp_path / "foreign.service"
    destination.write_text("[Service]\nExecStart=/usr/bin/foreign\n", encoding="utf-8")
    monkeypatch.setattr(desktop_service, "_paths", lambda _label: (tmp_path, destination))
    with pytest.raises(DesktopRuntimeError, match="non-Pelagia"):
        desktop_service.render(config, "org.icyseas.pelagia-server")
