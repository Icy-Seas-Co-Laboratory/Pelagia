#!/usr/bin/env python3
"""Assemble a private Pelagia runtime from managed Python and release wheels."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(command: list[str], *, cwd: Path | None = None, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, check=True, text=True, capture_output=capture)


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def private_interpreter(runtime: Path) -> Path:
    for candidate in (runtime / "bin" / "python", runtime / "bin" / "python3", runtime / "python.exe", runtime / "python"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise ValueError(f"private runtime lacks an executable interpreter: {runtime}")


def managed_interpreter(uv: str, python_version: str) -> Path:
    """Locate an actual uv-managed prefix, never a project-selected Python."""

    managed_directory = Path(run([uv, "python", "dir"], capture=True).stdout.strip())
    requested = tuple(int(part) for part in python_version.split("."))
    candidates: list[tuple[tuple[int, int, int], Path]] = []
    for prefix in managed_directory.iterdir():
        if not prefix.is_dir():
            continue
        try:
            interpreter = private_interpreter(prefix)
            version = tuple(int(part) for part in run(
                [str(interpreter), "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"],
                capture=True,
            ).stdout.strip().split("."))
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
        if version[:len(requested)] == requested:
            candidates.append((version, interpreter))
    if not candidates:
        raise ValueError(f"uv did not install a managed Python {python_version}")
    return sorted(candidates)[-1][1]


def prune_macos_test_data(runtime: Path) -> list[str]:
    """Exclude joblib's legacy pickle fixtures from Apple's archive scanner.

    These upstream test inputs are unused by joblib's runtime. Apple's notary
    service cannot unpack their historical compression formats. Keep production
    code, package metadata and notices; never follow a fixture path outside the
    release-owned prefix.
    """
    if sys.platform != "darwin":
        return []
    root = runtime.resolve(strict=True)
    relative = Path("lib/python3.12/site-packages/joblib/test/data")
    target = root / relative
    if not target.exists() and not target.is_symlink():
        return []
    if target.is_symlink() or not target.resolve(strict=True).is_relative_to(root):
        raise ValueError("joblib test data must remain inside the private runtime")
    shutil.rmtree(target)
    return [relative.as_posix()]


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble a release-owned Pelagia desktop Python runtime.")
    contracts_group = parser.add_mutually_exclusive_group(required=True)
    contracts_group.add_argument("--contracts-wheel", type=Path)
    contracts_group.add_argument(
        "--contracts-wheel-directory",
        type=Path,
        help="Directory containing exactly one built oracle-data-contracts wheel.",
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", type=Path, default=Path.cwd())
    parser.add_argument("--uv", default="uv")
    parser.add_argument("--python-version", default="3.12.16")
    args = parser.parse_args()
    source = args.source.resolve()
    contracts_input = args.contracts_wheel or args.contracts_wheel_directory
    assert contracts_input is not None
    contracts, output = contracts_input.resolve(), args.output.resolve()
    if not (source / "pyproject.toml").is_file():
        raise SystemExit("--source must be the Pelagia repository root")
    if contracts.is_dir():
        candidates = sorted(contracts.glob("oracle_data_contracts-*.whl")) + sorted(contracts.glob("oracle-data-contracts-*.whl"))
        if len(candidates) != 1:
            raise SystemExit("--contracts-wheel directory must contain exactly one oracle-data-contracts wheel")
        contracts = candidates[0]
    if not contracts.is_file() or contracts.suffix != ".whl":
        raise SystemExit("--contracts-wheel must name a built oracle-data-contracts wheel or directory")
    if output.exists() and any(item.name != ".gitkeep" for item in output.iterdir()):
        raise SystemExit("--output must be absent, empty, or contain only .gitkeep; never replace an installed private runtime")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    # Resource roots must remain traversable after a system-wide Linux install.
    # mkdtemp defaults to 0700; this directory contains release code, not secrets.
    staging.chmod(0o755)
    try:
        run([args.uv, "python", "install", args.python_version])
        managed = managed_interpreter(args.uv, args.python_version)
        prefix = Path(run([str(managed), "-c", "import sys; print(sys.prefix)"], capture=True).stdout.strip()).resolve()
        if not prefix.is_dir():
            raise ValueError("uv managed Python did not report a usable prefix")
        # `--output` is the Tauri resource directory itself.  Its interpreter
        # therefore has the stable resource_dir/runtime/bin/python location.
        shutil.copytree(prefix, staging, symlinks=True, dirs_exist_ok=True)
        interpreter = private_interpreter(staging)
        requirements = staging / "requirements.txt"
        run([
            args.uv, "export", "--frozen", "--no-dev", "--no-emit-project",
            "--no-emit-package", "oracle-data-contracts", "--extra", "api",
            "--extra", "cli", "--extra", "postgres", "--extra", "worker-cpu",
            "--output-file", str(requirements),
        ], cwd=source)
        with tempfile.TemporaryDirectory(prefix="pelagia-desktop-wheel-") as temporary:
            wheel_dir = Path(temporary) / "wheels"; wheel_dir.mkdir()
            run([args.uv, "build", "--wheel", "--out-dir", str(wheel_dir)], cwd=source)
            wheels = sorted(wheel_dir.glob("pelagia-*.whl"))
            if len(wheels) != 1:
                raise ValueError("expected exactly one Pelagia wheel")
            staged = staging / "wheels"; staged.mkdir()
            pelagia = staged / wheels[0].name; contract = staged / contracts.name
            shutil.copy2(wheels[0], pelagia); shutil.copy2(contracts, contract)
            # Requirements come from the frozen lock. The two project wheels
            # install without resolution, so no editable sibling checkout or
            # a newer index release can leak into the release runtime.
            # The copied uv prefix retains PEP 668's externally-managed marker.
            # It is safe to override only here: this staging directory is the
            # release-owned copy, never the source managed installation.
            run([args.uv, "pip", "install", "--python", str(interpreter), "--break-system-packages", "--no-sources", "--require-hashes", "-r", str(requirements)], cwd=source)
            run([args.uv, "pip", "install", "--python", str(interpreter), "--break-system-packages", "--no-deps", str(contract), str(pelagia)], cwd=source)
            with tempfile.TemporaryDirectory(prefix="pelagia-desktop-import-") as empty:
                environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "VIRTUAL_ENV"}}
                environment["PYTHONNOUSERSITE"] = "1"
                check = subprocess.run([str(interpreter), "-c", "import Pelagia.desktop, oracle_data_contracts; print(Pelagia.desktop.__file__)"], cwd=empty, env=environment, check=True, text=True, capture_output=True)
        excluded_test_data = prune_macos_test_data(staging)
        version = run([str(interpreter), "--version"], capture=True)
        installed = run([args.uv, "pip", "freeze", "--python", str(interpreter)], capture=True).stdout.splitlines()
        manifest = {"schema": 1, "python": str(interpreter.relative_to(staging)), "python_version": (version.stdout or version.stderr).strip(), "pelagia_wheel": {"name": pelagia.name, "sha256": digest(pelagia)}, "contracts_wheel": {"name": contract.name, "sha256": digest(contract)}, "lock_sha256": digest(source / "uv.lock"), "installed_packages": sorted(installed), "import_check": "Pelagia.desktop and oracle_data_contracts", "source_checkout_required_at_runtime": False}
        if excluded_test_data:
            manifest["excluded_test_data"] = excluded_test_data
        (staging / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if output.exists():
            placeholder = output / ".gitkeep"
            if placeholder.exists():
                placeholder.unlink()
            output.rmdir()
        os.replace(staging, output)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


if __name__ == "__main__":
    main()
