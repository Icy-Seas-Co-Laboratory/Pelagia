"""Release-only exclusions must not touch executable code or external data."""

import importlib.util
from pathlib import Path

import pytest


SPEC = importlib.util.spec_from_file_location(
    "desktop_runtime_assembly",
    Path(__file__).parents[1] / "scripts/assemble_desktop_runtime.py",
)
assert SPEC and SPEC.loader
ASSEMBLY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ASSEMBLY)
FIXTURES = Path("lib/python3.12/site-packages/joblib/test/data")


def test_macos_exclusion_preserves_runtime_code_and_records_the_path(tmp_path, monkeypatch):
    monkeypatch.setattr(ASSEMBLY.sys, "platform", "darwin")
    fixtures = tmp_path / FIXTURES
    fixtures.mkdir(parents=True)
    (fixtures / "legacy.gz").write_bytes(b"opaque upstream test input")
    production = fixtures.parents[1] / "parallel.py"
    production.write_text("production code")
    assert ASSEMBLY.prune_macos_test_data(tmp_path) == [FIXTURES.as_posix()]
    assert not fixtures.exists()
    assert production.read_text() == "production code"
    assert ASSEMBLY.prune_macos_test_data(tmp_path) == []


def test_exclusion_refuses_external_fixture_symlink(tmp_path, monkeypatch):
    monkeypatch.setattr(ASSEMBLY.sys, "platform", "darwin")
    root = tmp_path / "runtime"
    target = root / FIXTURES
    target.parent.mkdir(parents=True)
    external = tmp_path / "external"
    external.mkdir()
    marker = external / "preserve"
    marker.write_text("retained")
    target.symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match="inside the private runtime"):
        ASSEMBLY.prune_macos_test_data(root)
    assert marker.read_text() == "retained"


def test_other_platform_runtime_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(ASSEMBLY.sys, "platform", "linux")
    fixtures = tmp_path / FIXTURES
    fixtures.mkdir(parents=True)
    marker = fixtures / "legacy.gz"
    marker.write_bytes(b"retained")
    assert ASSEMBLY.prune_macos_test_data(tmp_path) == []
    assert marker.read_bytes() == b"retained"
