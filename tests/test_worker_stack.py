from __future__ import annotations

import subprocess
import sys
import os
import socket
import tomllib
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
STACK_SCRIPT = ROOT_DIR / "scripts" / "pelagia_stack_from_toml.sh"
V2_DEV_STACK_SCRIPT = ROOT_DIR / "scripts" / "pelagia_v2_dev_stack.sh"


def _venv_path(tmp_path: Path, name: str) -> Path:
    venv_path = tmp_path / name
    python_path = venv_path / "bin" / "python"
    python_path.parent.mkdir(parents=True)
    python_path.symlink_to(Path(sys.executable))
    return venv_path


def _write_stack_config(tmp_path: Path, contents: str) -> Path:
    config_path = tmp_path / "workers.toml"
    config_path.write_text(contents, encoding="utf-8")
    return config_path


def test_worker_stack_example_uses_migrated_skerry_store():
    with (ROOT_DIR / "scripts" / "pelagia_workers.example.toml").open("rb") as config_file:
        config = tomllib.load(config_file)
    assert config["skerry"]["root"] == "./data/skerry-cold"
    assert config["hot_storage"]["endpoint"] == config["cold_storage"]["endpoint"]


def test_stack_validate_selects_venv_by_worker_capability(tmp_path):
    cpu_venv = _venv_path(tmp_path, "cpu")
    config_path = _write_stack_config(
        tmp_path,
        f'''
[stack]
name = "pytest-worker-stack"
run_dir = "{tmp_path / "run"}"

[api]
cors_allow_origin_regex = "https?://(localhost|loopback)"

[worker_profiles]
default = "cpu"

[[worker]]
name = "ingest"
capabilities = ["ingest", "preprocess"]

[[worker]]
name = "refine"
capabilities = ["roi_refinement"]
''',
    )

    result = subprocess.run(
        [str(STACK_SCRIPT), "validate", str(config_path)],
        cwd=ROOT_DIR,
        text=True,
        capture_output=True,
        check=False,
        env={
            **os.environ,
            "PELAGIA_CPU_VENV": str(cpu_venv),
        },
    )

    assert result.returncode == 0, result.stderr
    assert f"worker-ingest profile=cpu stages=extract_frames,preprocess_frames python={cpu_venv}/bin/python" in result.stdout
    assert f"worker-refine profile=cpu stages=roi_refinement python={cpu_venv}/bin/python" in result.stdout


def test_stack_validate_allows_refinement_with_other_cpu_capabilities(tmp_path):
    cpu_venv = _venv_path(tmp_path, "cpu")
    config_path = _write_stack_config(
        tmp_path,
        f'''
[stack]
name = "pytest-worker-stack"
run_dir = "{tmp_path / "run"}"

[[worker]]
name = "combined"
capabilities = ["ingest", "roi_refinement"]
''',
    )

    result = subprocess.run(
        [str(STACK_SCRIPT), "validate", str(config_path)],
        cwd=ROOT_DIR,
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PELAGIA_CPU_VENV": str(cpu_venv)},
    )

    assert result.returncode == 0, result.stderr
    assert f"profile=cpu stages=extract_frames,roi_refinement python={cpu_venv}/bin/python" in result.stdout


def test_stack_validate_accepts_telemetry_capability(tmp_path):
    cpu_venv = _venv_path(tmp_path, "cpu")
    config_path = _write_stack_config(
        tmp_path,
        f'''
[stack]
name = "pytest-worker-stack"
run_dir = "{tmp_path / "run"}"

[[worker]]
name = "telemetry"
capabilities = ["telemetry_import"]
''',
    )

    result = subprocess.run(
        [str(STACK_SCRIPT), "validate", str(config_path)],
        cwd=ROOT_DIR,
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PELAGIA_CPU_VENV": str(cpu_venv)},
    )

    assert result.returncode == 0, result.stderr
    assert f"worker-telemetry profile=cpu stages=telemetry_import python={cpu_venv}/bin/python" in result.stdout


def test_stack_start_refuses_an_api_port_owned_by_another_service(tmp_path):
    cpu_venv = _venv_path(tmp_path, "cpu")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        config_path = _write_stack_config(
            tmp_path,
            f'''
[stack]
name = "pytest-port-collision"
run_dir = "{tmp_path / "run"}"
init_on_start = "never"

[api]
host = "127.0.0.1"
port = {port}

[[worker]]
name = "cpu"
capabilities = ["preprocess"]
''',
        )

        result = subprocess.run(
            [str(STACK_SCRIPT), "start", str(config_path)],
            cwd=ROOT_DIR,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PELAGIA_CPU_VENV": str(cpu_venv)},
        )

    assert result.returncode != 0
    assert f"TCP port {port} is already in use" in result.stderr
    assert not (tmp_path / "run" / "pids" / "api.pid").exists()


def test_v2_dev_stack_refuses_an_occupied_web_port_before_starting_backend(tmp_path):
    cpu_venv = _venv_path(tmp_path, "cpu")
    run_dir = tmp_path / "run"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as web_listener:
        web_listener.bind(("127.0.0.1", 0))
        web_listener.listen()
        web_port = web_listener.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as api_socket:
            api_socket.bind(("127.0.0.1", 0))
            api_port = api_socket.getsockname()[1]
        result = subprocess.run(
            [str(V2_DEV_STACK_SCRIPT)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            env={
                **os.environ,
                "PELAGIA_CPU_VENV": str(cpu_venv),
                "PELAGIA_RUN_DIR": str(run_dir),
                "PELAGIA_API_HOST": "127.0.0.1",
                "PELAGIA_API_PORT": str(api_port),
                "PELAGIA_WEB_PORT": str(web_port),
            },
        )

    assert result.returncode != 0
    assert f"cannot start Pelagia web: TCP port {web_port} is already in use" in result.stderr
    assert not list((run_dir / "pids").glob("*.pid"))


def test_v2_dev_stack_stop_does_not_request_shutdown_without_a_worker_pid(tmp_path):
    cpu_venv = tmp_path / "cpu"
    python_path = cpu_venv / "bin" / "python"
    python_path.parent.mkdir(parents=True)
    python_path.write_text('#!/bin/sh\necho "unexpected worker shutdown" >&2\nexit 1\n')
    python_path.chmod(0o755)
    run_dir = tmp_path / "run"
    subprocess.run(
        [str(V2_DEV_STACK_SCRIPT), "stop"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
        env={
            **os.environ,
            "PELAGIA_CPU_VENV": str(cpu_venv),
            "PELAGIA_RUN_DIR": str(run_dir),
            "PELAGIA_WORKER_STAGES": "versioned_roi_refinement",
        },
    )
    assert not list((run_dir / "logs").glob("*.shutdown.log"))


def test_v2_dev_stack_stop_includes_workers_from_a_previous_count_override(tmp_path):
    cpu_venv = tmp_path / "cpu"
    python_path = cpu_venv / "bin" / "python"
    python_path.parent.mkdir(parents=True)
    python_path.write_text('#!/bin/sh\nexit 0\n')
    python_path.chmod(0o755)
    run_dir = tmp_path / "run"
    pid_dir = run_dir / "pids"
    pid_dir.mkdir(parents=True)
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (pid_dir / "pelagia-v2-segment-3.pid").write_text(str(worker.pid))
        result = subprocess.run(
            [str(V2_DEV_STACK_SCRIPT), "stop"], cwd=tmp_path,
            capture_output=True, text=True, timeout=10,
            env={**os.environ, "PELAGIA_CPU_VENV": str(cpu_venv),
                 "PELAGIA_RUN_DIR": str(run_dir), "PELAGIA_WORKER_STAGES": "segment",
                 "PELAGIA_WORKER_COUNT": "1", "PELAGIA_WORKER_COUNTS": ""},
        )
        assert result.returncode == 0, result.stderr
        assert worker.wait(timeout=2) is not None
        assert not (pid_dir / "pelagia-v2-segment-3.pid").exists()
        assert (run_dir / "logs" / "pelagia-v2-segment-3.shutdown.log").exists()
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=2)


def test_ml_dispatch_count_is_independent_of_cpu_pool_size():
    source = (ROOT_DIR / "scripts" / "pelagia_dev_stack.sh").read_text()
    functions = source[source.index("is_positive_integer() {"):source.index("worker_name_for_stage() {")]
    result = subprocess.run(
        ["bash", "-c", functions + "\nworker_count_for_stage segment\nworker_count_for_stage classify\n"],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PELAGIA_WORKER_COUNT": "4", "PELAGIA_ML_WORKER_COUNT": "1", "PELAGIA_WORKER_COUNTS": ""},
    )
    assert result.stdout.splitlines() == ["4", "1"]
    override = subprocess.run(
        ["bash", "-c", functions + "\nworker_count_for_stage segment\nworker_count_for_stage classify\n"],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PELAGIA_WORKER_COUNT": "4", "PELAGIA_ML_WORKER_COUNT": "1", "PELAGIA_WORKER_COUNTS": "segment=3,classify=2"},
    )
    assert override.stdout.splitlines() == ["3", "2"]


def test_example_enables_one_dedicated_ml_dispatch_worker():
    with (ROOT_DIR / "scripts" / "pelagia_workers.example.toml").open("rb") as source:
        config = tomllib.load(source)
    dispatch = [worker for worker in config["worker"] if worker.get("enabled", True) and "classify" in worker["capabilities"]]
    assert len(dispatch) == 1
    assert dispatch[0]["capabilities"] == ["classify"]
