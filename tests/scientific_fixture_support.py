"""Small real-codec fixtures shared by worker and browser integration tests."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from Pelagia.services.context import AppContext
from Pelagia.storage.kvstore import KVStore


def write_tiny_mjpeg_video(path: Path, *, frame_count: int = 3) -> Path:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 4.0, (32, 24), True)
    if not writer.isOpened():
        raise RuntimeError("OpenCV MJPEG writer is unavailable in this test environment.")
    try:
        for index in range(frame_count):
            frame = np.full((24, 32, 3), 225, dtype=np.uint8)
            cv2.circle(frame, (8 + index * 6, 12), 4, (15, 15, 15), thickness=-1)
            writer.write(frame)
    finally:
        writer.release()
    return path


def worker_context_with_test_kvstore(repository, project_id: str, root: Path) -> AppContext:
    """Return one project-isolated initialized KVStore usable by real workers."""
    store = KVStore(root / "kvstore")
    store.initialize(prefix_length=1)
    context = AppContext(config=repository.config, repository=repository, kvstore=store)
    context._project_kvstores[str(project_id)] = store
    return context
