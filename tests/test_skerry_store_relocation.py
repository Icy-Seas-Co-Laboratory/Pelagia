import os
import time
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from Pelagia.services import skerry_store_relocation as relocation


@pytest.fixture
def store(tmp_path):
    source = tmp_path / "old"
    source.mkdir()
    (source / "segments").mkdir()
    (source / "store.lock").touch()
    return source


def test_stage_allows_open_source_and_finalize_requires_its_lock(store, tmp_path, monkeypatch):
    destination = tmp_path / "new"
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return CompletedProcess(command, 24)

    monkeypatch.setattr(relocation.subprocess, "run", run)
    with relocation._exclusive_lock(store / "store.lock"):
        assert relocation.relocate_skerry_store(store, destination) == "staged_with_source_changes"
        with pytest.raises(ValueError, match="Lock held"):
            relocation.relocate_skerry_store(store, destination, finalize=True)
    assert len(commands) == 1
    assert "--delete-delay" not in commands[0]


def test_finalize_checks_mutable_files_and_prevents_reusing_destination(store, tmp_path, monkeypatch):
    destination = tmp_path / "new"
    segment = store / "segments" / "recent.seg"
    segment.touch()
    future_mtime = time.time() + 60
    os.utime(segment, (future_mtime, future_mtime))
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return CompletedProcess(command, 0)

    monkeypatch.setattr(relocation.subprocess, "run", run)
    assert relocation.relocate_skerry_store(store, destination, finalize=True) == "finalized"
    assert "--checksum" in commands[0]
    assert "--exclude=/segments/" in commands[0]
    assert "--delete-delay" in commands[0]
    assert "--ignore-times" in commands[1]
    assert "--include=/segments/**" in commands[2]
    assert "--delete-delay" in commands[2]
    assert commands[3][:2] == ["sync", "-f"]
    with pytest.raises(ValueError, match="has been finalized"):
        relocation.relocate_skerry_store(store, destination)


def test_refuses_unclaimed_destination(store, tmp_path):
    destination = tmp_path / "new"
    destination.mkdir()
    existing = destination / "existing"
    existing.write_bytes(b"keep")
    with pytest.raises(ValueError, match="empty destination"):
        relocation.relocate_skerry_store(store, destination, finalize=True)
    assert existing.read_bytes() == b"keep"
