#!/usr/bin/env python3
"""Disposable packaged Server smoke: PostgreSQL, SkerryKV, API and CPU worker.

This script creates everything below a fresh temporary directory and only ever
signals PIDs it started. It is intentionally an acceptance smoke, not a
scientific processing workflow.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen


def run(command: list[str], **kwargs):
    return subprocess.run(command, check=True, text=True, timeout=kwargs.pop("timeout", 60), **kwargs)


def port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0)); return probe.getsockname()[1]


def request(url: str, token: str, payload: dict | None = None, method: str = "GET") -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    with urlopen(Request(url, data=data, method=method, headers=headers), timeout=10) as response:  # noqa: S310 -- disposable loopback only
        return json.loads(response.read())


def start_idle_sse(url: str, token: str) -> tuple[threading.Thread, threading.Event, dict, dict]:
    """Open an authenticated response whose first event is intentionally 30s away."""

    opened = threading.Event()
    result: dict = {}
    holder: dict = {}

    def consume() -> None:
        started = time.monotonic()
        try:
            incoming = urlopen(  # noqa: S310 -- disposable loopback only
                Request(url, headers={"Authorization": f"Bearer {token}"}),
                timeout=45,
            )
            holder["response"] = incoming
            result["status"] = incoming.status
            opened.set()
            with incoming:
                result["body"] = incoming.read().decode("utf-8", errors="replace")
        except Exception as exc:  # Client-side closure is evidence, retained by type only.
            result["error_type"] = type(exc).__name__
            opened.set()
        finally:
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)

    thread = threading.Thread(target=consume, name="idle-sse-client", daemon=True)
    thread.start()
    if not opened.wait(timeout=15):
        raise RuntimeError("idle SSE response did not open")
    if result.get("status") != 200:
        raise RuntimeError(f"idle SSE response failed before shutdown: {result}")
    return thread, opened, result, holder


def ownership_snapshot(state_path: Path) -> list[dict]:
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    records = [
        {"name": name, **record}
        for name, record in (state.get("services") or {}).items()
        if isinstance(record, dict) and record.get("pid") and record.get("birth_token")
    ]
    supervisor = state.get("supervisor")
    if isinstance(supervisor, dict) and supervisor.get("pid") and supervisor.get("birth_token"):
        records.append({"name": "supervisor", **supervisor})
    return records


def live_owned_records(python: Path, records: list[dict], *, cwd: Path, env: dict[str, str]) -> list[dict]:
    if not records:
        return []
    probe = subprocess.run(
        [str(python), "-c", "import json,sys; from Pelagia.desktop.runtime import _is_same_process; records=json.load(sys.stdin); print(json.dumps([record for record in records if _is_same_process(record)]))"],
        input=json.dumps(records), text=True, capture_output=True, timeout=15, cwd=cwd, env=env, check=True,
    )
    value = json.loads(probe.stdout)
    return value if isinstance(value, list) else []


def archive_failure_logs(root: Path, state_directory: Path) -> Path:
    destination = Path(__file__).resolve().parents[1] / ".cache" / "desktop-stack-failures" / root.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(destination, ignore_errors=True)
    destination.mkdir()
    logs = state_directory / "logs"
    if logs.is_dir():
        shutil.copytree(logs, destination / "logs")
    for source in (state_directory / "runtime.json", root / "postgres.log"):
        if source.is_file():
            shutil.copy2(source, destination / source.name)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resources", type=Path, default=Path("apps/desktop-server/src-tauri/resources"))
    parser.add_argument("--skerry", default=shutil.which("skerry"))
    parser.add_argument("--hold-seconds", type=float, default=0)
    args = parser.parse_args()
    if not 0 <= args.hold_seconds <= 1800: raise SystemExit("--hold-seconds must be between 0 and 1800")
    if os.name == "nt": raise SystemExit("this acceptance harness requires a Unix PostgreSQL socket")
    resources = args.resources.resolve(); manifest = json.loads((resources / "runtime-manifest.json").read_text())
    python = (resources / manifest["python"]).resolve()
    if not python.is_file() or not shutil.which("initdb") or not shutil.which("pg_ctl") or not args.skerry or not Path(args.skerry).is_file():
        raise SystemExit("requires packaged runtime, initdb/pg_ctl, and SkerryKV")
    root = Path(tempfile.mkdtemp(prefix="pelagia-desktop-stack-")); postgres = root / "postgres"; pg_log = root / "postgres.log"
    skerry = None
    runtime = None
    retain_fixture = False
    success = False
    owned_before_stop: list[dict] = []
    sse_thread: threading.Thread | None = None
    sse_result: dict = {}
    sse_holder: dict = {}
    try:
        run(["initdb", "-D", str(postgres), "--username", "pelagia_smoke", "--auth", "trust", "--no-locale", "--encoding=UTF8"])
        run(["pg_ctl", "-D", str(postgres), "-l", str(pg_log), "-o", f"-c listen_addresses='' -c unix_socket_directories='{root}' -p 55432", "-w", "start"])
        dsn = f"postgresql://pelagia_smoke@/{'postgres'}?host={root}&port=55432"
        skerry_root = root / "skerry"; token = "desktop-smoke-token"; skerry_port = port()
        run([args.skerry, "init", "--path", str(skerry_root)])
        env = {key: value for key, value in os.environ.items() if not key.startswith(("PELAGIA_", "PG"))}
        env.update({"SKERRY_LISTEN": f"127.0.0.1:{skerry_port}", "SKERRY_ROOT": str(skerry_root / "data"), "SKERRY_TOKEN": token})
        skerry = subprocess.Popen([args.skerry, "serve", "--config", str(skerry_root / "config.toml")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        endpoint = f"http://127.0.0.1:{skerry_port}"
        for _ in range(80):
            if subprocess.run([args.skerry, "status", "--connect", endpoint], env={**env, "SKERRY_TOKEN": token}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0: break
            time.sleep(.1)
        else: raise RuntimeError("SkerryKV did not become ready")
        api_port = port(); config = root / "config.toml"
        config.write_text(f"[database]\ndsn = '{dsn}'\nschema_name = 'desktop_smoke'\n[cold_storage]\nendpoint = '{endpoint}'\ntoken = '{token}'\n[hot_storage]\nendpoint = '{endpoint}'\ntoken = '{token}'\n[administration]\nworker_control_enabled = true\nstate_directory = '{root / 'administration'}'\n", encoding="utf-8")
        fixture_env = {**env, "PELAGIA_CONFIG": str(config)}
        run([str(python), "-m", "Pelagia.cli.app", "init-system", "--database-dsn", dsn, "--schema", "desktop_smoke", "--kvstore-root", str(root / "kv")], cwd=root, env=fixture_env, stdout=subprocess.DEVNULL)
        login = run([str(python), "-m", "Pelagia.cli.app", "create-dev-login", "--username", "admin", "--password", "smoke-password", "--project-key", "smoke", "--project-name", "Smoke", "--role", "admin", "--database-dsn", dsn, "--schema", "desktop_smoke", "--kvstore-root", str(root / "kv")], cwd=root, env=fixture_env, capture_output=True)
        assert login.returncode == 0
        runtime = root / "runtime.json"; state = root / "state"
        runtime.write_text(json.dumps({"version": 1, "state_directory": str(state), "pelagia_config": str(config), "python": str(python), "api": {"host": "127.0.0.1", "port": api_port, "enabled": True}, "workers": [{"id": "fixed-cpu", "profile": "cpu", "stages": ["preprocess_frames"]}]}), encoding="utf-8")
        run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "start"], cwd=root, env=fixture_env, timeout=120)
        # Login produces a real administrator token; then exercise the API-managed worker lifecycle.
        login_response = request(f"http://127.0.0.1:{api_port}/auth/login", "", {"username": "admin", "password": "smoke-password", "project_key": "smoke"}, "POST")
        bearer = str(login_response.get("access_token") or login_response.get("token") or "")
        if not bearer: raise RuntimeError("dev login did not return an access token")
        worker = request(f"http://127.0.0.1:{api_port}/v2/administration/workers/start", bearer, {"profile": "cpu", "request_id": "smoke-api-worker"}, "POST")["worker"]
        for _ in range(80):
            overview = request(f"http://127.0.0.1:{api_port}/v2/administration/workers", bearer)
            workers = {entry["worker_id"]: entry for entry in overview["workers"]}
            if workers.get("fixed-cpu", {}).get("online") and workers.get(worker["worker_id"], {}).get("online"): break
            time.sleep(.25)
        else: raise RuntimeError("CPU workers did not register an idle heartbeat")
        release_file = root / "continue-acceptance"
        if args.hold_seconds:
            print(json.dumps({"acceptance_ready": True, "url": f"http://127.0.0.1:{api_port}", "runtime_config": str(runtime), "root": str(root), "username": "admin", "release_file": str(release_file), "hold_seconds": args.hold_seconds}), flush=True)
            deadline = time.monotonic() + args.hold_seconds
            while time.monotonic() < deadline and not release_file.exists(): time.sleep(.25)
        request(f"http://127.0.0.1:{api_port}/v2/administration/workers/{worker['worker_id']}/stop", bearer, {"reason": "smoke"}, "POST")
        run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "drain"], cwd=root, env=fixture_env, timeout=90)
        # Hold a real authenticated, project-scoped request across ordinary
        # shutdown.  The cursor is deliberately beyond all existing events,
        # so only the endpoint's 30-second heartbeat could complete it.
        sse_thread, _, sse_result, sse_holder = start_idle_sse(
            f"http://127.0.0.1:{api_port}/jobs/stream?after_id=9007199254740991&wait_seconds=30",
            bearer,
        )
        owned_before_stop = ownership_snapshot(state / "runtime.json")
        if not owned_before_stop:
            raise RuntimeError("runtime ownership ledger was unavailable before stop")
        stopped = run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "stop", "--drain-seconds", "30"], cwd=root, env=fixture_env, timeout=90, capture_output=True)
        stopped_payload = json.loads(stopped.stdout)
        if stopped_payload.get("state") != "stopped":
            raise RuntimeError(f"ordinary runtime stop was incomplete: {stopped_payload}")
        survivors = live_owned_records(python, owned_before_stop, cwd=root, env=fixture_env)
        if survivors:
            raise RuntimeError(f"ordinary runtime stop left owned processes alive: {survivors}")
        sse_thread.join(timeout=15)
        if sse_thread.is_alive():
            raise RuntimeError("idle SSE transport remained open after ordinary runtime stop")
        if sse_result.get("elapsed_seconds", 60) >= 20:
            raise RuntimeError(f"idle SSE transport was not bounded by HTTP shutdown: {sse_result}")
        if sse_result.get("body") not in (None, ""):
            raise RuntimeError(f"idle SSE unexpectedly completed normally during shutdown: {sse_result}")
        # A cooperative drain must not leave durable shutdown flags that poison
        # the next instance. Restart the identical runtime and prove its fixed
        # worker reaches a fresh idle heartbeat before exercising force-stop.
        restarted_after = datetime.now(timezone.utc)
        run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "start"], cwd=root, env=fixture_env, timeout=120)
        restarted_ledger = json.loads((state / "runtime.json").read_text(encoding="utf-8"))
        restarted_record = restarted_ledger["services"]["worker:configured:fixed-cpu"]
        restarted_worker_pid = int(restarted_record["pid"])
        restarted_birth = str(restarted_record["birth_token"])
        login_response = request(f"http://127.0.0.1:{api_port}/auth/login", "", {"username": "admin", "password": "smoke-password", "project_key": "smoke"}, "POST")
        bearer = str(login_response.get("access_token") or login_response.get("token") or "")
        if not bearer: raise RuntimeError("restart login did not return an access token")
        for _ in range(80):
            overview = request(f"http://127.0.0.1:{api_port}/v2/administration/workers", bearer)
            fixed = {entry["worker_id"]: entry for entry in overview["workers"]}.get("fixed-cpu", {})
            heartbeat = fixed.get("last_heartbeat")
            try: heartbeat_at = datetime.fromisoformat(str(heartbeat).replace("Z", "+00:00"))
            except ValueError: heartbeat_at = datetime.min.replace(tzinfo=timezone.utc)
            matching_birth = not live_owned_records(
                python, [{"pid": restarted_worker_pid, "birth_token": restarted_birth}], cwd=root, env=fixture_env
            ) == []
            if (fixed.get("online") and int(fixed.get("pid") or 0) == restarted_worker_pid
                    and matching_birth and heartbeat_at > restarted_after
                    and not fixed.get("shutdown_requested") and fixed.get("status") == "idle"):
                break
            time.sleep(.25)
        else: raise RuntimeError("restarted fixed CPU worker did not reach an idle heartbeat")
        force_snapshot = ownership_snapshot(state / "runtime.json")
        forced = run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "stop", "--drain-seconds", "0", "--force"], cwd=root, env=fixture_env, timeout=90, capture_output=True)
        if json.loads(forced.stdout).get("state") != "stopped": raise RuntimeError("force runtime stop was incomplete")
        survivors = live_owned_records(python, force_snapshot, cwd=root, env=fixture_env)
        if survivors: raise RuntimeError(f"force runtime stop left owned processes alive: {survivors}")
        success = True
    finally:
        response = sse_holder.get("response")
        if response is not None:
            response.close()
        if sse_thread is not None and sse_thread.is_alive():
            sse_thread.join(timeout=2)
        if runtime and runtime.exists():
            cleanup_snapshot = ownership_snapshot(state / "runtime.json") or owned_before_stop
            cleanup = subprocess.run([str(python), "-m", "Pelagia.desktop", "--config", str(runtime), "stop", "--drain-seconds", "0", "--force"], cwd=root, env=locals().get("fixture_env", env if "env" in locals() else os.environ), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            retain_fixture = cleanup.returncode != 0
            if cleanup.returncode == 0:
                try:
                    cleanup_survivors = live_owned_records(python, cleanup_snapshot, cwd=root, env=locals().get("fixture_env", env if "env" in locals() else os.environ))
                    if cleanup_survivors:
                        print(f"runtime cleanup left owned processes alive: {cleanup_survivors}", file=os.sys.stderr)
                        retain_fixture = True
                except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
                    print(f"runtime cleanup ownership check failed: {exc}", file=os.sys.stderr)
                    retain_fixture = True
        if skerry and skerry.poll() is None:
            skerry.terminate()
            try: skerry.wait(timeout=10)
            except subprocess.TimeoutExpired: retain_fixture = True
        if postgres.exists() and (postgres / "postmaster.pid").exists():
            stopped = subprocess.run(["pg_ctl", "-D", str(postgres), "-m", "immediate", "stop"], check=False, stdout=subprocess.DEVNULL, timeout=20)
            retain_fixture = retain_fixture or stopped.returncode != 0
        if not success and "state" in locals():
            archived = archive_failure_logs(root, state)
            print(f"failed runtime logs archived at: {archived}", file=os.sys.stderr)
        if retain_fixture:
            print(f"runtime cleanup failed; fixture retained for inspection: {root}", file=os.sys.stderr)
        else:
            if not success:
                diagnostics = Path(".cache/desktop") / f"stack-failure-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
                diagnostics.mkdir(parents=True, exist_ok=True)
                for source in (state / "runtime.json", state / "logs" / "api.log", state / "logs" / "supervisor.log", state / "logs" / "worker-fixed-cpu.log"):
                    if source.is_file(): shutil.copy2(source, diagnostics / source.name)
                print(f"stack diagnostics retained under {diagnostics}", file=os.sys.stderr)
            shutil.rmtree(root, ignore_errors=True)
    if not success or retain_fixture:
        raise SystemExit("desktop stack smoke did not complete safe cleanup")
    print(json.dumps({"passed": True, "root": str(root), "cleaned": True, "sse_shutdown": sse_result}))


if __name__ == "__main__": main()
