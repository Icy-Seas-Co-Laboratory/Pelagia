"""Process-local coordinator for bounded Explorer session workers.

This is deliberately an interim topology: each credential-free child owns its
RAM cache, and a session is routable only inside one API process.  Runtime and
worker identities are returned to clients so multi-worker deployments never
misrepresent this as a node-wide cache.  Killing a worker atomically evicts its
cache; no files, memmaps, database rows, or blob objects are used.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from uuid import uuid4


MAX_RESIDENT_SESSIONS = 4
SESSION_IDLE_SECONDS = 300.0
LOST_TOMBSTONE_SECONDS = 600.0
MAX_LOST_TOMBSTONES = 256


@dataclass(frozen=True, slots=True)
class ExplorerRuntimeScope:
    authority_id: str
    user_id: str
    project_id: str
    preview_session_id: str


@dataclass(slots=True)
class ExplorerSessionWorker:
    scope: ExplorerRuntimeScope
    process: subprocess.Popen[bytes]
    worker_id: str = field(default_factory=lambda: uuid4().hex)
    last_used: float = field(default_factory=time.monotonic)
    resident_bytes: int = 0
    active: bool = False
    expiry_timer: threading.Timer | None = None


class ExplorerSessionBusy(RuntimeError):
    pass


class ExplorerRamRuntime:
    """Own warm workers and expose explicit process-local cache semantics."""

    def __init__(self) -> None:
        self.runtime_id = uuid4().hex
        self._lock = threading.Lock()
        self._workers: dict[ExplorerRuntimeScope, ExplorerSessionWorker] = {}
        self._lost: dict[ExplorerRuntimeScope, float] = {}

    def acquire(
        self, scope: ExplorerRuntimeScope, *, cwd: Path, environment: Mapping[str, str],
    ) -> tuple[ExplorerSessionWorker, bool, str]:
        with self._lock:
            self._prune_locked()
            worker = self._workers.get(scope)
            cache_lost = scope in self._lost
            if worker is not None and worker.process.poll() is not None:
                self._workers.pop(scope, None)
                self._mark_lost_locked(scope)
                cache_lost = True
                worker = None
            if worker is not None and worker.active:
                raise ExplorerSessionBusy("Explorer preview session already has an active execution.")
            if worker is not None and worker.expiry_timer is not None:
                worker.expiry_timer.cancel()
                worker.expiry_timer = None
            status = "warm"
            if worker is None:
                self._evict_lru_locked(exclude=scope)
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m", "Pelagia.services.explorer_preview_worker", "--persistent",
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=str(cwd),
                    env=dict(environment),
                )
                worker = ExplorerSessionWorker(scope=scope, process=process)
                self._workers[scope] = worker
                status = "rehydrated" if cache_lost else "cold"
            worker.active = True
            worker.last_used = time.monotonic()
            self._lost.pop(scope, None)
            return worker, cache_lost, status

    def release(self, worker: ExplorerSessionWorker, *, resident_bytes: int) -> None:
        timer: threading.Timer | None = None
        with self._lock:
            if self._workers.get(worker.scope) is worker:
                if worker.expiry_timer is not None:
                    worker.expiry_timer.cancel()
                worker.active = False
                worker.last_used = time.monotonic()
                worker.resident_bytes = max(0, int(resident_bytes))
                timer = threading.Timer(
                    SESSION_IDLE_SECONDS,
                    self._expire_if_idle,
                    args=(worker, worker.last_used),
                )
                timer.daemon = True
                worker.expiry_timer = timer
        if timer is not None:
            timer.start()

    def resident_bytes(self) -> int:
        with self._lock:
            return sum(worker.resident_bytes for worker in self._workers.values())

    def evict(self, worker: ExplorerSessionWorker) -> None:
        with self._lock:
            if self._workers.get(worker.scope) is worker:
                self._workers.pop(worker.scope, None)
                self._mark_lost_locked(worker.scope)
            if worker.expiry_timer is not None:
                worker.expiry_timer.cancel()
                worker.expiry_timer = None
            worker.active = False
        self._kill(worker.process)

    def _prune_locked(self) -> None:
        now = time.monotonic()
        self._prune_lost_locked(now)
        stale = [
            worker for worker in self._workers.values()
            if not worker.active and (
                worker.process.poll() is not None
                or now - worker.last_used > SESSION_IDLE_SECONDS
            )
        ]
        for worker in stale:
            self._workers.pop(worker.scope, None)
            self._mark_lost_locked(worker.scope)
            if worker.expiry_timer is not None:
                worker.expiry_timer.cancel()
                worker.expiry_timer = None
            self._kill(worker.process)

    def _expire_if_idle(self, worker: ExplorerSessionWorker, token: float) -> None:
        should_kill = False
        with self._lock:
            if (
                self._workers.get(worker.scope) is worker
                and not worker.active
                and worker.last_used == token
                and time.monotonic() - worker.last_used >= SESSION_IDLE_SECONDS
            ):
                self._workers.pop(worker.scope, None)
                self._mark_lost_locked(worker.scope)
                worker.expiry_timer = None
                should_kill = True
        if should_kill:
            self._kill(worker.process)

    def _evict_lru_locked(self, *, exclude: ExplorerRuntimeScope) -> None:
        while len(self._workers) >= MAX_RESIDENT_SESSIONS:
            candidates = [
                worker for worker in self._workers.values()
                if not worker.active and worker.scope != exclude
            ]
            if not candidates:
                raise ExplorerSessionBusy("Explorer RAM session capacity is full.")
            victim = min(candidates, key=lambda item: item.last_used)
            self._workers.pop(victim.scope, None)
            self._mark_lost_locked(victim.scope)
            if victim.expiry_timer is not None:
                victim.expiry_timer.cancel()
                victim.expiry_timer = None
            self._kill(victim.process)

    def _mark_lost_locked(self, scope: ExplorerRuntimeScope) -> None:
        self._lost[scope] = time.monotonic()
        self._prune_lost_locked()

    def _prune_lost_locked(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        expired = [
            scope for scope, lost_at in self._lost.items()
            if current - lost_at > LOST_TOMBSTONE_SECONDS
        ]
        for scope in expired:
            self._lost.pop(scope, None)
        if len(self._lost) > MAX_LOST_TOMBSTONES:
            oldest = sorted(self._lost, key=self._lost.get)
            for scope in oldest[:len(self._lost) - MAX_LOST_TOMBSTONES]:
                self._lost.pop(scope, None)

    @staticmethod
    def _kill(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass


explorer_ram_runtime = ExplorerRamRuntime()

