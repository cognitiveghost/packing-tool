"""
Async write-behind queue for packing state files.

Eliminates UI freezes caused by synchronous writes to a slow network share.
The latest state is always kept in a single pending slot — never accumulates stale writes.
"""

import copy
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_RETRY_SECONDS = 5.0


class AsyncStateWriter:
    """
    Write-behind queue for state persistence.

    Behaviour:
    - schedule(state_dict): non-blocking, replaces any pending write
    - flush(): blocking, waits until the background thread has finished its
      current attempt; returns True when nothing is left unsaved
    - shutdown(): flush, one last try for a failed state, then stop the thread

    write_fn signals a failed write by raising. The failed state is kept and
    tried again every retry_seconds until it lands. A newer schedule() replaces
    it, so an older state can never overwrite a newer one.

    Concurrency model:
    - Background daemon thread calls the write_fn
    - Incoming state_dict is deep-copied on schedule() so the caller can freely
      mutate its in-memory state immediately after scheduling
    - flush() may be called from any thread, but never from the UI thread when
      the share is slow: it waits for the write in flight

    sync_mode=True skips the background thread and writes synchronously (no
    retries); useful for unit tests that assert file content after each call.
    """

    def __init__(
        self,
        write_fn: Callable[[dict[str, Any]], None],
        sync_mode: bool = False,
        retry_seconds: float = DEFAULT_RETRY_SECONDS,
    ) -> None:
        self._write_fn = write_fn
        self._sync_mode = sync_mode
        self._retry_seconds = retry_seconds
        self._sync_failed = False

        if sync_mode:
            return  # No thread needed

        self._condition = threading.Condition()
        self._pending: dict[str, Any] | None = None
        self._retry: dict[str, Any] | None = None  # newest state whose write failed
        self._retry_at = 0.0  # monotonic time of the next retry
        self._drops = 0  # counts drop_all(), so a write in flight stays dropped
        self._is_writing: bool = False  # True while write_fn is executing
        self._stop = False
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="state-writer"
        )
        self._thread.start()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def schedule(self, state_dict: dict[str, Any]) -> None:
        """
        Non-blocking: schedule state_dict for writing.

        If a previous write is still pending (not yet started), or failed and
        is waiting for a retry, it is replaced by this newer state: only the
        latest state ever reaches disk.

        A deep copy of state_dict is made immediately so the caller is free to
        continue mutating its in-memory state without risking torn writes.
        """
        if self._sync_mode:
            self._sync_write(state_dict)
            return

        snapshot = copy.deepcopy(state_dict)
        with self._condition:
            self._pending = snapshot
            self._retry = None
            self._condition.notify()

    def flush(self) -> bool:
        """
        Blocking: wait until no pending write remains AND the current write (if
        any) has finished its attempt.

        Does not wait for retries of a failed write: it returns False then, so
        the caller can tell the packer instead of hanging on a dead share.
        Returns True when everything scheduled so far is on disk.
        """
        if self._sync_mode:
            return not self._sync_failed

        with self._condition:
            while self._pending is not None or self._is_writing:
                self._condition.wait()
            return self._retry is None

    def has_unsaved(self) -> bool:
        """True while a state is pending, being written, or waiting for a retry."""
        if self._sync_mode:
            return self._sync_failed
        with self._condition:
            return (
                self._pending is not None
                or self._is_writing
                or self._retry is not None
            )

    def drop_all(self) -> None:
        """Forget the pending and the failed state and stop retrying.

        For a PC that lost its session lock: nothing it holds may be written.
        """
        if self._sync_mode:
            self._sync_failed = False
            return
        with self._condition:
            self._drops += 1
            self._pending = None
            self._retry = None
            self._condition.notify_all()

    def shutdown(self, retry_failed: bool = True) -> None:
        """
        Flush any pending write, try a failed one a last time (retry_failed),
        then stop the background thread.

        Safe to call multiple times; subsequent calls are no-ops.
        """
        if self._sync_mode:
            return

        self.flush()
        if not retry_failed:
            self.drop_all()
        with self._condition:
            self._stop = True
            self._condition.notify()
        self._thread.join(timeout=10)

    # ------------------------------------------------------------------
    # Background thread
    # ------------------------------------------------------------------

    def _sync_write(self, state: dict[str, Any]) -> None:
        try:
            self._write_fn(state)
            self._sync_failed = False
        except Exception:
            self._sync_failed = True
            logger.exception("AsyncStateWriter: write failed")

    def _next_state(self) -> dict[str, Any] | None:
        """Block (condition held) until there is a state to write; None means stop."""
        while True:
            if self._pending is not None:
                state, self._pending = self._pending, None
                return state
            if self._retry is not None:
                wait = self._retry_at - time.monotonic()
                if self._stop or wait <= 0:  # on shutdown: one last try at once
                    state, self._retry = self._retry, None
                    return state
                self._condition.wait(wait)
                continue
            if self._stop:
                return None
            self._condition.wait()

    def _run(self) -> None:
        while True:
            with self._condition:
                state = self._next_state()
                if state is None:
                    break
                self._is_writing = True  # Signal that a write is in progress
                drops = self._drops

            # Perform the write outside the lock so schedule() is never blocked
            failed = False
            try:
                self._write_fn(state)
            except Exception:
                failed = True
                logger.warning("AsyncStateWriter: write failed, will retry", exc_info=True)
            finally:
                with self._condition:
                    self._is_writing = False
                    # Keep the failed state only while nothing newer exists.
                    if (
                        failed
                        and self._pending is None
                        and not self._stop
                        and drops == self._drops
                    ):
                        self._retry = state
                        self._retry_at = time.monotonic() + self._retry_seconds
                    self._condition.notify_all()  # Wake flush() waiters
