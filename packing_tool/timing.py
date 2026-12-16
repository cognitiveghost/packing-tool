"""Elapsed-time logging for slow-path diagnosis."""
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


@contextmanager
def timed(label: str, over_ms: int = 0) -> Iterator[None]:
    """Log how long the block took. INFO at or above over_ms, DEBUG below it.

    Logs on exceptions too, and never swallows them.
    """
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        level = logging.INFO if elapsed_ms >= over_ms else logging.DEBUG
        logger.log(level, "%s took %d ms", label, elapsed_ms)
