#!/usr/bin/env python3
"""Exercise Pelagia Server's signed private scientific runtime without app writes."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile


SERVER_IDENTIFIER = "org.icyseas.pelagia.server"
RUNTIME_RELATIVE = Path("Contents/Resources/resources")
PROBE = r"""
import json
from pathlib import Path
import sys

runtime = Path(sys.argv[1]).resolve(strict=True)

from llvmlite.binding import check_jit_execution

# llvmlite performs this same executable-memory check while Numba imports. Keep
# it explicit so a hardened-runtime failure is unambiguous in probe output.
check_jit_execution()

import cv2
import faiss
import imagecodecs
import numba
import numpy as np
import oracle_data_contracts
import Pelagia.desktop
import scipy
from scipy import special

modules = (cv2, faiss, imagecodecs, numba, np, oracle_data_contracts, Pelagia.desktop, scipy)
for module in modules:
    location = Path(module.__file__).resolve(strict=True)
    if not location.is_relative_to(runtime):
        raise RuntimeError(f"scientific import escaped the private runtime: {module.__name__}")

@numba.njit(cache=False)
def weighted_sum(values):
    total = 0.0
    for index in range(values.size):
        total += (index + 1.0) * values[index]
    return total

values = np.arange(1.0, 6.0, dtype=np.float64)
if weighted_sum(values) != 55.0:
    raise RuntimeError("Numba returned an incorrect numeric result")
if not np.allclose(special.expit(np.array([0.0])), np.array([0.5])):
    raise RuntimeError("SciPy returned an incorrect numeric result")

index = faiss.IndexFlatL2(2)
index.add(np.array([[0.0, 0.0], [2.0, 2.0]], dtype=np.float32))
distances, neighbors = index.search(np.array([[0.1, 0.1]], dtype=np.float32), 1)
if int(neighbors[0, 0]) != 0 or not np.isfinite(distances[0, 0]):
    raise RuntimeError("FAISS returned an incorrect CPU result")
pixels = np.arange(12, dtype=np.uint8).reshape(3, 4)
if not np.array_equal(imagecodecs.png_decode(imagecodecs.png_encode(pixels)), pixels):
    raise RuntimeError("the lossless PNG codec did not preserve pixel values")
_, binary = cv2.threshold(pixels, 5, 255, cv2.THRESH_BINARY)
if not np.array_equal(binary, np.where(pixels > 5, 255, 0).astype(np.uint8)):
    raise RuntimeError("OpenCV returned an incorrect CPU threshold result")

print(json.dumps({
    "faiss": getattr(faiss, "__version__", "unknown"),
    "imagecodecs": imagecodecs.__version__,
    "llvmlite_jit": "ok",
    "numba": numba.__version__,
    "numpy": np.__version__,
    "opencv": cv2.__version__,
    "scipy": scipy.__version__,
}, sort_keys=True))
"""


def run(*arguments: str | os.PathLike[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [os.fspath(argument) for argument in arguments],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        timeout=120,
    )
    if result.returncode:
        output = (result.stdout + result.stderr).strip()
        raise RuntimeError(f"command failed ({result.returncode}): {arguments[0]}\n{output}")
    return result


def validate_app(app: Path) -> tuple[Path, Path]:
    if not app.is_dir() or app.suffix != ".app":
        raise RuntimeError("--app must name an existing .app bundle")
    try:
        metadata = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException) as error:
        raise RuntimeError("the application Info.plist is invalid") from error
    if not isinstance(metadata, dict) or metadata.get("CFBundleIdentifier") != SERVER_IDENTIFIER:
        raise RuntimeError(f"the probe only accepts {SERVER_IDENTIFIER}")

    runtime = app / RUNTIME_RELATIVE
    try:
        app_root = app.resolve(strict=True)
        if runtime.is_symlink():
            raise RuntimeError("the private runtime must not be a symbolic link")
        resolved_runtime = runtime.resolve(strict=True)
    except OSError as error:
        raise RuntimeError("the private runtime is missing") from error
    if not resolved_runtime.is_relative_to(app_root):
        raise RuntimeError("the private runtime escapes the application bundle")
    manifest_path = runtime / "runtime-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_bytes())
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("the private-runtime manifest is invalid") from error
    if not isinstance(manifest, dict) or manifest.get("schema") != 1:
        raise RuntimeError("the private-runtime manifest is invalid")
    declared = manifest.get("python")
    if declared not in ("bin/python", "bin/python3", "bin/python3.12"):
        raise RuntimeError("the private-runtime manifest has an invalid Python launcher")
    python = runtime / declared
    if python.is_symlink() or not python.is_file():
        raise RuntimeError("the declared private Python launcher is not a regular file")
    resolved_python = python.resolve(strict=True)
    if not resolved_python.is_relative_to(resolved_runtime):
        raise RuntimeError("the declared private Python launcher escapes the runtime")
    return resolved_python, resolved_runtime


def scientific_smoke(app: Path) -> str:
    python, runtime = validate_app(app)
    run("codesign", "--verify", "--strict", "--deep", app)
    try:
        with tempfile.TemporaryDirectory(prefix="pelagia-signed-scientific-smoke-") as directory:
            scratch = Path(directory)
            environment = os.environ.copy()
            environment.update(
                {
                    "CUDA_VISIBLE_DEVICES": "-1",
                    "MPLCONFIGDIR": str(scratch / "matplotlib"),
                    "NUMBA_CACHE_DIR": str(scratch / "numba"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONNOUSERSITE": "1",
                    "XDG_CACHE_HOME": str(scratch / "xdg"),
                }
            )
            result = run(
                python,
                "-I",
                "-B",
                "-u",
                "-c",
                PROBE,
                runtime,
                env=environment,
            )
    finally:
        # Prove that imports and compilation did not modify sealed app resources.
        run("codesign", "--verify", "--strict", "--deep", app)
    return result.stdout.strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    if sys.platform != "darwin":
        raise RuntimeError("the signed-runtime smoke test must run on macOS")
    app = parse_args().app.resolve()
    print(scientific_smoke(app))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
