from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path("scripts/desktop_release_assets.py")
SHA = "a" * 40
CONTRACTS = "b" * 40
TAG = "v1.2.3-beta-1"


def call(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], text=True, capture_output=True, check=check)


def bundle(root: Path, platform: str, *, duplicate: bool = False) -> None:
    targets = {"windows": (("nsis", ".exe"), ("msi", ".msi")), "macos": (("dmg", ".dmg"),), "linux": (("deb", ".deb"), ("appimage", ".AppImage"), ("rpm", ".rpm"))}[platform]
    for directory, suffix in targets:
        path = root / directory; path.mkdir(parents=True)
        (path / f"installer{suffix}").write_bytes((directory + suffix).encode())
        if duplicate: (path / f"another{suffix}").write_bytes(b"duplicate")


def stage(root: Path, output: Path, app: str, platform: str) -> None:
    call("stage", "--bundle-root", str(root), "--output", str(output), "--application", app, "--platform", platform, "--architecture", "X64", "--tag", TAG, "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "123")


def release_matrix(tmp_path: Path) -> Path:
    release, staged = tmp_path / "release", tmp_path / "staged"
    release.mkdir(parents=True)
    for app in ("client", "server"):
        for platform in ("windows", "macos", "linux"):
            source = tmp_path / f"{app}-{platform}"; bundle(source, platform)
            output = staged / f"{app}-{platform}"; stage(source, output, app, platform)
            for file in output.iterdir(): shutil.copyfile(file, release / file.name)
    return release


def verify(output: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return call("verify", "--directory", str(output), "--tag", TAG, "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "123", check=check)


def test_stages_explicit_unsigned_assets_and_manifest(tmp_path: Path) -> None:
    source, output = tmp_path / "bundle", tmp_path / "stage"; bundle(source, "windows"); stage(source, output, "client", "windows")
    manifest = json.loads(next(output.glob("*.json")).read_text())
    assert manifest["signing"] == "unsigned" and manifest["architecture"] == "x86_64"
    assert "contracts_sha" not in manifest
    assert {asset["filename"] for asset in manifest["assets"]} == {"pelagia-client-v1.2.3-beta-1-windows-x86_64-unsigned.exe", "pelagia-client-v1.2.3-beta-1-windows-x86_64-unsigned.msi"}


@pytest.mark.parametrize("platform", ["windows", "macos", "linux"])
def test_stage_rejects_missing_or_duplicate_expected_assets(tmp_path: Path, platform: str) -> None:
    source = tmp_path / "bundle"; bundle(source, platform, duplicate=True)
    result = call("stage", "--bundle-root", str(source), "--output", str(tmp_path / "out"), "--application", "client", "--platform", platform, "--architecture", "x86_64", "--tag", "v1.2.3", "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "1", check=False)
    assert result.returncode == 2 and "expected one" in result.stderr


def test_stage_rejects_symlink_and_unsafe_metadata(tmp_path: Path) -> None:
    source = tmp_path / "bundle"; bundle(source, "macos")
    (source / "dmg" / "installer.dmg").unlink(); (source / "dmg" / "installer.dmg").symlink_to(tmp_path / "outside")
    result = call("stage", "--bundle-root", str(source), "--output", str(tmp_path / "out"), "--application", "client", "--platform", "macos", "--architecture", "x86_64", "--tag", "v1.2.3", "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "1", check=False)
    assert result.returncode == 2 and "symlink ancestor" in result.stderr
    result = call("stage", "--bundle-root", str(source), "--output", str(tmp_path / "other"), "--application", "client", "--platform", "macos", "--architecture", "x86_64", "--tag", "bad", "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "1", check=False)
    assert result.returncode == 2 and "tag must" in result.stderr


def test_verify_full_matrix_and_detects_tampering(tmp_path: Path) -> None:
    output = release_matrix(tmp_path)
    verify(output)
    checksums = output / "SHA256SUMS-unsigned.txt"; assert checksums.exists() and len(checksums.read_text().splitlines()) == 18
    next(output.rglob("*.dmg")).write_bytes(b"tampered")
    result = verify(output, check=False)
    assert result.returncode == 2 and "integrity mismatch" in result.stderr


def test_verify_rejects_incomplete_matrix_and_extra_installer(tmp_path: Path) -> None:
    source, output = tmp_path / "bundle", tmp_path / "release"; bundle(source, "linux"); stage(source, output, "client", "linux")
    result = verify(output, check=False)
    assert result.returncode == 2 and "six target manifests" in result.stderr
    output = release_matrix(tmp_path / "complete")
    (output / "notes.txt").write_text("not a release asset")
    result = verify(output, check=False)
    assert result.returncode == 2 and "unexpected release upload" in result.stderr


def test_verify_rejects_noncanonical_manifest_and_zero_byte_bundle(tmp_path: Path) -> None:
    output = release_matrix(tmp_path)
    manifest_path = next(output.glob("*client*windows*.json")); manifest = json.loads(manifest_path.read_text()); manifest["architecture"] = "aarch64"; manifest_path.write_text(json.dumps(manifest))
    result = verify(output, check=False)
    assert result.returncode == 2 and "non-canonical manifest" in result.stderr
    source = tmp_path / "empty"; bundle(source, "macos"); (source / "dmg" / "installer.dmg").write_bytes(b"")
    result = call("stage", "--bundle-root", str(source), "--output", str(tmp_path / "out"), "--application", "client", "--platform", "macos", "--architecture", "x86_64", "--tag", "v1.2.3", "--source-sha", SHA, "--contracts-sha", CONTRACTS, "--run-id", "1", check=False)
    assert result.returncode == 2 and "non-empty" in result.stderr


def test_server_contracts_provenance_is_required_and_exact(tmp_path: Path) -> None:
    source, output = tmp_path / "bundle", tmp_path / "out"; bundle(source, "macos")
    result = call("stage", "--bundle-root", str(source), "--output", str(output), "--application", "server", "--platform", "macos", "--architecture", "x86_64", "--tag", "v1.2.3", "--source-sha", SHA, "--run-id", "1", check=False)
    assert result.returncode == 2 and "require a pinned contracts" in result.stderr
    stage(source, output, "server", "macos")
    manifest = json.loads(next(output.glob("*.json")).read_text())
    assert manifest["contracts_sha"] == CONTRACTS
    release = release_matrix(tmp_path / "matrix")
    result = call("verify", "--directory", str(release), "--tag", TAG, "--source-sha", SHA, "--run-id", "123", check=False)
    assert result.returncode == 2 and "verification requires" in result.stderr
    result = call("verify", "--directory", str(release), "--tag", TAG, "--source-sha", SHA, "--contracts-sha", "c" * 40, "--run-id", "123", check=False)
    assert result.returncode == 2 and "contracts provenance mismatch" in result.stderr


def test_linux_staging_ignores_appdir_work_tree_symlinks(tmp_path: Path) -> None:
    source, output = tmp_path / "bundle", tmp_path / "out"
    bundle(source, "linux")
    work = source / "appimage" / "Pelagia.AppDir" / "usr" / "lib"
    work.mkdir(parents=True)
    (work / "libexample.so").symlink_to("libexample.so.1")
    stage(source, output, "client", "linux")
    manifest = json.loads(next(output.glob("*.json")).read_text())
    assert {Path(asset["filename"]).suffix for asset in manifest["assets"]} == {".deb", ".rpm", ".AppImage"}
    assert not any(path.is_symlink() for path in output.iterdir())
