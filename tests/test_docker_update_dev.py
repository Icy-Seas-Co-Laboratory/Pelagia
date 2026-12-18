from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy/docker/update-dev.py"
SPEC = importlib.util.spec_from_file_location("pelagia_update_dev", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
update_dev = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(update_dev)


def test_oracle_readiness_waits_through_slow_catalog_scan(monkeypatch, capsys) -> None:
    attempts = 0

    def compose(_file, *args, **_kwargs):
        nonlocal attempts
        if args[0] == "ps":
            return "orchestrator-id"
        assert args[0] == "exec"
        attempts += 1
        if attempts <= 24:
            raise subprocess.CalledProcessError(1, "readiness")
        return ""

    monkeypatch.setattr(update_dev, "compose", compose)
    monkeypatch.setattr(update_dev, "run", lambda *_args, **_kwargs: "running")
    monkeypatch.setattr(update_dev.time, "sleep", lambda _seconds: None)
    update_dev.wait_for_oracle_readiness()

    assert attempts == 25
    assert "Startup catalog reconciliation" in capsys.readouterr().out


def test_oracle_readiness_reports_a_container_exit(monkeypatch) -> None:
    def compose(_file, *args, **_kwargs):
        assert args[0] == "ps"
        return "orchestrator-id"

    monkeypatch.setattr(update_dev, "compose", compose)
    monkeypatch.setattr(update_dev, "run", lambda *_args, **_kwargs: "exited")

    with pytest.raises(RuntimeError, match="exited. The selected image is still configured"):
        update_dev.wait_for_oracle_readiness()


def test_update_refuses_active_oracle_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        update_dev,
        "oracle_request",
        lambda *_args: {"leases": [{"lease_id": "one", "status": "active"}]},
    )
    with pytest.raises(RuntimeError, match="active worker lease"):
        update_dev.require_idle_oracle()


def test_update_refuses_unmanaged_running_oracle_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        update_dev,
        "oracle_request",
        lambda *_args: {"deployments": [
            {"deployment_id": "one", "provider": "local", "desired_state": "running"}
        ]},
    )
    with pytest.raises(RuntimeError, match="non-Docker"):
        update_dev.running_oracle_deployments()


def test_stopped_oracle_container_is_removed_before_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def request(method: str, path: str, body: dict | None = None) -> dict:
        calls.append((method, path))
        assert body == {"timeout_seconds": 120}
        return {}

    def run(*args: str, **_kwargs: object) -> str:
        calls.append(args)
        return ""

    monkeypatch.setattr(update_dev, "oracle_request", request)
    monkeypatch.setattr(update_dev, "run", run)
    update_dev.stop_oracle_deployments(["deploy-one"])
    assert calls == [
        ("POST", "/v1/worker-deployments/deploy-one:stop"),
        ("docker", "rm", "oracle-worker-deploy-one"),
    ]


def test_compose_uses_the_stack_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[tuple[str, ...]] = []

    def run(*args: str, **_kwargs: object) -> str:
        commands.append(args)
        return ""

    monkeypatch.setattr(update_dev, "run", run)
    update_dev.compose(update_dev.ORACLE_COMPOSE, "config", "--quiet")
    assert commands[0][2:6] == (
        "--env-file", str(update_dev.ORACLE_COMPOSE.parent / ".env"),
        "-f", str(update_dev.ORACLE_COMPOSE),
    )


@pytest.mark.parametrize("existing_ml_workers", [0, 2])
def test_update_manages_ml_workers_independently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, existing_ml_workers: int,
) -> None:
    calls: list[tuple[str, ...]] = []

    def compose(file: Path, *args: str, capture: bool = False) -> str:
        if file == update_dev.PELAGIA_COMPOSE:
            calls.append(args)
        if args == ("ps", "-q", "worker"):
            return "cpu-1\ncpu-2\ncpu-3"
        if args == ("ps", "-q", "ml-worker"):
            return "\n".join(f"ml-{i}" for i in range(existing_ml_workers))
        return ""

    env_file = tmp_path / ".env"
    env_file.touch()
    monkeypatch.setattr(update_dev, "HERE", tmp_path)
    monkeypatch.setattr(update_dev, "ORACLE_COMPOSE", tmp_path / "oracle.yaml")
    monkeypatch.setattr(update_dev, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(update_dev, "compose", compose)
    monkeypatch.setattr(update_dev, "run", lambda *_args: "")
    monkeypatch.setattr(update_dev, "running_oracle_deployments", lambda: [])
    for name in ("check_repositories", "fetch_and_fast_forward", "require_idle_oracle", "verify_health", "record_manifest"):
        monkeypatch.setattr(update_dev, name, lambda: None)

    update_dev.update()

    assert next(call for call in calls if call[:3] == ("stop", "-t", "86400"))[3:] == (
        ("worker", "ml-worker") if existing_ml_workers else ("worker",)
    )
    assert (
        "up", "-d", "--scale", "worker=3", "--scale", f"ml-worker={existing_ml_workers or 1}",
        "api", "worker", "ml-worker", "view", "proxy",
    ) in calls
