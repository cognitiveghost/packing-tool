"""Tell Shopify Tool and the Session Browser what a session has packed so far.

Shopify's repeat detection reads the packed-order signal from the session's
session_info.json; the Session Browser reads counts from the session
registry. Both used to hear only at End session, so a paused, overnight or
crashed list stayed invisible (Phase 12 Bundle 2, E1 / D4).

Each publish is a locked read-modify-write on the share, so it runs on
AsyncStateWriter's background thread; a later publish replaces one not yet
written, and both files take cumulative values, so the latest is enough.
A failure never reaches packing. A write that failed is tried again by the
writer until it lands or a newer one replaces it, so the counts do not stay
behind after a dropped server.
"""

import logging
from pathlib import Path

from packing_tool.async_state_writer import AsyncStateWriter

logger = logging.getLogger(__name__)


class ProgressPublisher:
    def __init__(
        self,
        session_manager,
        registry_manager,
        client_id: str,
        session_path: str,
        packing_list_name: str,
        *,
        sync_mode: bool = False,
        may_write=None,
    ):
        self._session_manager = session_manager
        self._registry_manager = registry_manager
        self._client_id = client_id
        self._session_path = str(session_path)
        self._list_name = packing_list_name
        self._stopped = False
        # () -> True: the list is still ours; False: taken over; None: cannot tell.
        self._may_write = may_write
        self._failed = False
        self._writer = AsyncStateWriter(self._write, sync_mode=sync_mode)

    def publish(
        self, completed_orders: list[str], skipped_count: int, completed_count: int | None = None
    ) -> None:
        """completed_orders is every packed order, for Shopify; completed_count,
        when given, is the registry's count (orders the list still holds)."""
        self._writer.schedule(
            {
                "completed_orders": list(completed_orders),
                "skipped_count": int(skipped_count),
                "completed_count": (
                    len(completed_orders) if completed_count is None else int(completed_count)
                ),
            }
        )

    def close(self) -> None:
        """Write whatever is pending, then stop. Call before the final End-session write.

        A write that already failed is not tried again here: a last try that
        outlived this call could land after End session's or Reopen's write.
        """
        self._writer.shutdown(retry_failed=False)

    def stop(self) -> None:
        """Drop every write from now on, pending ones included, and shut down.

        For a PC that lost its session lock: the new owner's files are the
        live ones (spec B3).
        """
        self._stopped = True
        self.close()

    def _write(self, snapshot: dict) -> None:
        if self._stopped:
            return
        # The share may have been away long enough for another PC to take the
        # list over: what this PC holds is then older than what is on disk.
        if self._failed and self._may_write is not None:
            owner = self._may_write()
            if owner is False:
                logger.warning("Progress not published: another PC has this list")
                return
            if owner is None:
                raise OSError("The session lock cannot be read; not publishing yet")
        completed = snapshot["completed_orders"]
        failed = []
        try:
            if self._session_manager.update_session_metadata(
                self._session_path,
                self._list_name,
                "in_progress",
                completed_orders=completed,
            ) is False:
                failed.append("session_info.json")
        except Exception:
            logger.exception("Could not publish packed orders to session_info.json")
            failed.append("session_info.json")
        try:
            if self._registry_manager is not None:
                self._registry_manager.update_session_progress(
                    self._client_id,
                    Path(self._session_path).name,
                    self._list_name,
                    snapshot["completed_count"],
                    snapshot["skipped_count"],
                )
        except Exception:
            logger.exception("Could not publish progress to the session registry")
            failed.append("session registry")
        self._failed = bool(failed)
        if failed:
            raise OSError(f"Not published: {', '.join(failed)}")  # the writer retries
