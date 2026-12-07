#!/usr/bin/env python3
"""Assemble an offline private Pelagia runtime for a desktop installer.

Inputs are release artifacts: either an already extracted Python distribution
or a Python-build-standalone archive, plus a closed wheelhouse.  The script
never contacts an index, reads a sibling checkout, or writes scientific data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _interpreter(root: Path) -> Path:
    candidates = (root / "bin" / "python", root / "bin" / "python3", root / "python.exe", root / "python")
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise ValueError(f"no executable Python was found under {root}")


def _copy_runtime(source: Path, destination: Path) -> Path:
    if destination.exists():
        raise ValueError("output runtime already exists; stage into a fresh directory")
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True)
        return destination
    with tempfile.TemporaryDirectory(prefix="pelagia-desktop-runtime-") as temporary:
        unpacked = Path(temporary) / "unpacked"
        shutil.unpack_archive(str(source), str(unpacked))
        entries = [entry for entry in unpacked.iterdir() if entry.is_dir()]
        root = entries[0] if len(entries) == 1 else unpacked
        shutil.copytree(root, destination, symlinks=True)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage verified Pelagia desktop runtime artifacts.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--python-runtime", type=Path, help="extracted private Python root")
    source.add_argument("--python-build-standalone", type=Path, help="verified Python-build-standalone archive")
    parser.add_argument("--pelagia-wheel", required=True, type=Path)
    parser.add_argument("--wheelhouse", required=True, type=Path, help="closed release wheelhouse, including oracle-data-contracts")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    source_path = (args.python_runtime or args.python_build_standalone).resolve()
    wheel = args.pelagia_wheel.resolve()
    wheelhouse = args.wheelhouse.resolve()
    if not source_path.exists():
        raise SystemExit("private Python source does not exist")
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise SystemExit("--pelagia-wheel must name a built Pelagia wheel")
    if not wheelhouse.is_dir():
        raise SystemExit("--wheelhouse must name a closed directory of release wheels")
    output = args.output.resolve()
    runtime = output / "runtime"
    output.mkdir(parents=True, exist_ok=True)
    try:
        _copy_runtime(source_path, runtime)
        python = _interpreter(runtime)
    except (OSError, shutil.Error, ValueError) as exc:
        raise SystemExit(f"could not stage private Python: {exc}") from exc
    staged_wheels = output / "wheels"
    shutil.copytree(wheelhouse, staged_wheels)
    destination = staged_wheels / wheel.name
    shutil.copy2(wheel, destination)
    install = [str(python), "-m", "pip", "install", "--no-index", "--find-links", str(staged_wheels), "--disable-pip-version-check", "--no-cache-dir", str(destination)]
    environment = {**os.environ, "PYTHONNOUSERSITE": "1", "PIP_NO_INDEX": "1"}
    try:
        subprocess.run(install, check=True, env=environment)
        check = subprocess.run([str(python), "-c", "import Pelagia, oracle_data_contracts; print(Pelagia.__file__)"], check=True, text=True, capture_output=True, env=environment)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"offline runtime installation failed: {exc}") from exc
    manifest = {
        "version": 2,
        "python": str(python),
        "wheel": destination.name,
        "wheel_sha256": _digest(destination),
        "wheelhouse": "wheels",
        "import_check": check.stdout.strip(),
        "install_note": "This private runtime was assembled from release artifacts with pip --no-index. Application launch never resolves dependencies.",
    }
    (output / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
