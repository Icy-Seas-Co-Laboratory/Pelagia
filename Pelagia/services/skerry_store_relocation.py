"""Stage and finalize a filesystem copy of an entire SkerryKV store."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path


@contextmanager
def _exclusive_lock(path: Path):
    # SkerryKV uses flock on Unix for its own store lock.
    import fcntl

    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o666)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise ValueError(f"Lock held at {path}. Stop the service or wait for the other copy.") from exc
            raise
        yield fd
    finally:
        os.close(fd)


def relocate_skerry_store(
    source: Path,
    destination: Path,
    *,
    finalize: bool = False,
    bandwidth_mib: int | None = None,
) -> str:
    """Copy the reachable store files while preserving a single writer."""
    source = source.resolve(strict=True)
    if destination.is_symlink():
        raise ValueError("Choose a destination directory directly.")
    destination = destination.resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("Source and destination must be disjoint directories.")
    if not (source / "segments").is_dir() or not (source / "store.lock").is_file():
        raise ValueError(f"Source is not a SkerryKV store root: {source}")
    if bandwidth_mib is not None and bandwidth_mib < 1:
        raise ValueError("Bandwidth must be at least 1 MiB/s.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    state = destination.parent / f".{destination.name}.pelagia-relocation"
    marker = Path(f"{state}.json")
    complete = Path(f"{state}.complete")
    pair = {"source": str(source), "destination": str(destination)}

    with ExitStack() as locks:
        lock_fds = [locks.enter_context(_exclusive_lock(Path(f"{state}.lock")))]
        if complete.exists():
            raise ValueError(f"This relocation has been finalized: {complete}")
        if finalize:
            lock_fds.append(locks.enter_context(_exclusive_lock(source / "store.lock")))
        if marker.exists():
            record = json.loads(marker.read_text())
            if (
                not isinstance(record, dict)
                or any(record.get(key) != value for key, value in pair.items())
                or not isinstance(record.get("started_at"), int)
                or not destination.is_dir()
            ):
                raise ValueError(f"Destination does not match the recorded relocation: {marker}")
        else:
            destination.mkdir(exist_ok=True)
            if any(destination.iterdir()):
                raise ValueError(f"Choose an empty destination: {destination}")
            record = {**pair, "started_at": int(time.time())}
            with marker.open("x") as handle:
                json.dump(record, handle)
                handle.flush()
                os.fsync(handle.fileno())
        lock_fds.append(locks.enter_context(_exclusive_lock(destination / "store.lock")))

        command = [
            "rsync", "-rt", "--omit-dir-times", "--partial", "--whole-file",
            "--fsync", "--info=progress2", "--stats",
            "--exclude=/store.lock",
        ]
        if bandwidth_mib is not None:
            command.append(f"--bwlimit={bandwidth_mib}m")
        paths = ["--", f"{source}/", f"{destination}/"]
        if finalize:
            # Seal files are immutable. Recheck mutable files by content because
            # the live copy can observe an index or journal during a write.
            subprocess.run(
                [*command, "--delete-delay", "--exclude=/segments/", "--checksum", *paths],
                check=True, pass_fds=lock_fds,
            )
            # Network filesystems can round mtimes. Refresh every segment that
            # could have changed while the online copy was reading it.
            recent_segments = b"".join(
                os.fsencode(path.relative_to(source)) + b"\0"
                for path in (source / "segments").rglob("*")
                if path.is_file() and path.stat().st_mtime >= record["started_at"]
            )
            if recent_segments:
                subprocess.run(
                    [*command, "--ignore-times", "--from0", "--files-from=-", *paths],
                    input=recent_segments, check=True, pass_fds=lock_fds,
                )
            subprocess.run(
                [*command, "--delete-delay", "--include=/segments/",
                 "--include=/segments/**", "--exclude=*", *paths],
                check=True, pass_fds=lock_fds,
            )
            subprocess.run(["sync", "-f", str(destination)], check=True, pass_fds=lock_fds)
            with complete.open("x") as handle:
                json.dump(pair, handle)
                handle.flush()
                os.fsync(handle.fileno())
            return "finalized"

        result = subprocess.run([*command, *paths], check=False, pass_fds=lock_fds)
        if result.returncode == 24:
            return "staged_with_source_changes"
        result.check_returncode()
        return "staged"
