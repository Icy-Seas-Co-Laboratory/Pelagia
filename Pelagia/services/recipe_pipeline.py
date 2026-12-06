"""One-frame lookahead for a single recipe producer and ordered ML consumer."""
from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import TypeVar

T = TypeVar('T')


class RecipePipelineStopped(RuntimeError):
    """The consumer stopped; abandon unpublished producer work at a checkpoint."""


def prefetch_one(source: Iterator[T], stop: Event) -> Iterator[T]:
    """Run at most one next-frame task while the caller consumes the prior item.

    The producer owns CPU processing and source iteration; the caller owns ML.
    Both must enforce their byte budgets. Cleanup waits for the producer to
    leave its current bounded operation before closing its generator/resources.
    """
    def advance() -> tuple[bool, T | None]:
        try:
            return True, next(source)
        except StopIteration:
            return False, None

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pelagia-frame-pipeline')
    pending = executor.submit(advance)
    try:
        while True:
            present, value = pending.result()
            if not present:
                return
            pending = executor.submit(advance)
            yield value  # type: ignore[misc]
            # Drop the consumed payload before waiting for another frame.
            value = None
    finally:
        stop.set()
        pending.cancel()
        executor.shutdown(wait=True, cancel_futures=True)
        close = getattr(source, 'close', None)
        if close is not None:
            close()
