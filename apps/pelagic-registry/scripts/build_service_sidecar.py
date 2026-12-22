#!/usr/bin/env python3
"""Build the isolated Pelagic Registry JSON-lines service for Tauri bundles.

The onedir form keeps extension modules and shared libraries adjacent to the
binary. It deliberately stages only the Registry service and its declared
dataset/preview dependencies, never a whole developer virtual environment.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = APP_ROOT.parents[1]
ORACLE_BUILDER_ROOT = REPOSITORY_ROOT.parent / "oracle-builder"
ENTRYPOINT = APP_ROOT / "service" / "pelagic_registry_service.py"
STAGING = APP_ROOT / "src-tauri" / "service"
CACHE = APP_ROOT / ".sidecar-build"
NAME = "pelagic-registry-service"


def build() -> Path:
    if not ENTRYPOINT.is_file():
        raise SystemExit(f"Missing service entry point: {ENTRYPOINT}")
    if STAGING.joinpath(NAME).exists():
        shutil.rmtree(STAGING / NAME)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        NAME,
        "--distpath",
        str(STAGING),
        "--workpath",
        str(CACHE / "work"),
        "--specpath",
        str(CACHE / "spec"),
        "--paths",
        str(APP_ROOT / "service"),
        "--paths",
        str(ORACLE_BUILDER_ROOT),
        "--paths",
        str(REPOSITORY_ROOT),
        "--collect-all",
        "PIL",
        "--collect-all",
        "zstandard",
        "--collect-submodules",
        "oracle_data_contracts.datasets",
        "--hidden-import",
        "Pelagia",
        "--add-data",
        f"{REPOSITORY_ROOT / 'Pelagia' / 'assets' / 'taxonomy_0.1.1.toml'}{':' if sys.platform != 'win32' else ';'}Pelagia/assets",
        "--exclude-module",
        "Pelagia.config",
        "--exclude-module",
        "cv2",
        "--exclude-module",
        "llvmlite",
        "--exclude-module",
        "sklearn",
        "--exclude-module",
        "psycopg",
        str(ENTRYPOINT),
    ]
    subprocess.run(command, check=True)
    executable = STAGING / NAME / (f"{NAME}.exe" if sys.platform == "win32" else NAME)
    if not executable.is_file():
        raise SystemExit("PyInstaller completed without a runnable Registry service")
    return executable


def smoke(executable: Path) -> None:
    # Create the fixture with the contract API, then inspect it through the
    # frozen process. The process receives only its JSON line and no Python
    # path or virtual-environment configuration.
    from oracle_data_contracts.datasets.schema import initialize_database

    with tempfile.TemporaryDirectory(prefix="pelagic-registry-sidecar-") as directory:
        fixture = Path(directory) / "fixture.sqlite"
        with closing(sqlite3.connect(fixture)) as connection:
            initialize_database(connection, "classification", name="sidecar-fixture")
            connection.commit()
        request = "".join((
            json.dumps({"method": "inspect_dataset", "params": {"path": str(fixture)}}) + "\n",
            json.dumps({"method": "list_core_vocabulary", "params": {}}) + "\n",
        ))
        completed = subprocess.run(
            [str(executable)], input=request, text=True, capture_output=True, timeout=15, check=False
        )
    if completed.returncode != 0:
        raise SystemExit(f"Standalone service smoke check failed: {completed.stderr or completed.stdout}")
    try:
        responses = [json.loads(line) for line in completed.stdout.splitlines()]
    except json.JSONDecodeError as error:
        raise SystemExit(f"Standalone service returned invalid JSON: {completed.stdout}") from error
    response = responses[0] if responses else {}
    result = response.get("result")
    if not isinstance(result, dict) or result.get("dataset_type") != "classification" or not result.get("editable"):
        raise SystemExit(f"Standalone service did not inspect the fixture correctly: {response}")
    vocabulary = responses[1].get("result") if len(responses) > 1 else None
    if not isinstance(vocabulary, dict) or vocabulary.get("catalog_key") != "pelagia-core@0.1.1":
        raise SystemExit(f"Standalone service did not load Pelagia Core: {responses[1] if len(responses) > 1 else {}}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-only", action="store_true")
    parser.add_argument("--executable", type=Path, help="Smoke-check an already staged service executable")
    options = parser.parse_args()
    executable = options.executable or STAGING / NAME / (f"{NAME}.exe" if sys.platform == "win32" else NAME)
    if not options.smoke_only and options.executable is None:
        executable = build()
    if not executable.is_file():
        raise SystemExit("Build the Registry service before running its smoke check")
    smoke(executable)
    print(executable)


if __name__ == "__main__":
    main()
