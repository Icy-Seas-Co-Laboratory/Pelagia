"""Portable checks for the signed Pelagia Server scientific-runtime probe."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import plistlib
import subprocess

import pytest


ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "pelagia_signed_scientific_smoke",
    ROOT / "scripts/test_signed_macos_scientific_runtime.py",
)
assert SPEC is not None and SPEC.loader is not None
SMOKE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SMOKE)


def signed_server_fixture(tmp_path):
    app = tmp_path / "Pelagia Server.app"
    contents = app / "Contents"
    runtime = contents / "Resources/resources"
    (runtime / "bin").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": SMOKE.SERVER_IDENTIFIER})
    )
    (runtime / "runtime-manifest.json").write_text(
        '{"schema":1,"python":"bin/python"}'
    )
    (runtime / "bin/python").write_bytes(bytes.fromhex("feedfacf"))
    return app, runtime


def test_probe_checks_seal_before_and_after_isolated_cpu_science(monkeypatch, tmp_path):
    app, _runtime = signed_server_fixture(tmp_path)
    calls = []

    def fake_run(*arguments, env=None):
        calls.append((arguments, env))
        return subprocess.CompletedProcess([], 0, stdout='{"llvmlite_jit":"ok"}\n', stderr="")

    monkeypatch.setattr(SMOKE, "run", fake_run)
    assert SMOKE.scientific_smoke(app) == '{"llvmlite_jit":"ok"}'
    assert calls[0][0][:4] == ("codesign", "--verify", "--strict", "--deep")
    assert calls[2][0][:4] == ("codesign", "--verify", "--strict", "--deep")
    python_call, environment = calls[1]
    assert python_call[1:5] == ("-I", "-B", "-u", "-c")
    assert "check_jit_execution()" in python_call[5]
    assert "@numba.njit(cache=False)" in python_call[5]
    assert "imagecodecs.png_decode(imagecodecs.png_encode(pixels))" in python_call[5]
    assert "cv2.threshold" in python_call[5]
    assert "import torch" not in python_call[5]
    assert environment["PYTHONDONTWRITEBYTECODE"] == "1"
    for name in ("MPLCONFIGDIR", "NUMBA_CACHE_DIR", "XDG_CACHE_HOME"):
        assert not Path(environment[name]).is_relative_to(app)


def test_probe_rechecks_seal_after_runtime_failure(monkeypatch, tmp_path):
    app, _runtime = signed_server_fixture(tmp_path)
    calls = []

    def fake_run(*arguments, env=None):
        calls.append(arguments)
        if Path(arguments[0]).name == "python":
            raise RuntimeError("simulated JIT failure")
        return subprocess.CompletedProcess([], 0, stdout="", stderr="")

    monkeypatch.setattr(SMOKE, "run", fake_run)
    with pytest.raises(RuntimeError, match="simulated JIT failure"):
        SMOKE.scientific_smoke(app)
    assert calls[-1][:4] == ("codesign", "--verify", "--strict", "--deep")


def test_probe_rejects_another_bundle_identifier(tmp_path):
    app, _runtime = signed_server_fixture(tmp_path)
    (app / "Contents/Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": "org.example.other"})
    )
    with pytest.raises(RuntimeError, match="only accepts"):
        SMOKE.validate_app(app)


def test_probe_rejects_symlinked_runtime(tmp_path):
    app = tmp_path / "Pelagia Server.app"
    contents = app / "Contents"
    (contents / "Resources").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": SMOKE.SERVER_IDENTIFIER})
    )
    outside = tmp_path / "outside"
    (outside / "bin").mkdir(parents=True)
    (outside / "runtime-manifest.json").write_text(
        '{"schema":1,"python":"bin/python"}'
    )
    (outside / "bin/python").write_bytes(bytes.fromhex("feedfacf"))
    (contents / "Resources/resources").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="must not be a symbolic link"):
        SMOKE.validate_app(app)


def test_probe_rejects_interpreter_parent_symlink_escape(tmp_path):
    app, runtime = signed_server_fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "python").write_bytes(bytes.fromhex("feedfacf"))
    (runtime / "bin/python").unlink()
    (runtime / "bin").rmdir()
    (runtime / "bin").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="escapes the runtime"):
        SMOKE.validate_app(app)
