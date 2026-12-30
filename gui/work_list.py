"""The Packing page's work list: what there is to pack, for every client.

Shown when no list is open. This controller owns the reading (a worker, two
passes), the 2-minute timer and the take-over question; gui/sessions_payload.py
decides every word, gui/web/app.js draws it. Starting a list is the main
window's: the same signals Sessions raises.
"""

import logging
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from gui.sessions_payload import (
    WORK_DAYS,
    takeover_payload,
    work_group,
    work_is_recent,
    work_key,
    work_payload,
)
from gui.workers import WorkListWorker
from shared.i18n import _

logger = logging.getLogger(__name__)

REFRESH_MS = 120_000
# Closing waits this long for a read, then leaves its daemon thread behind.
CLOSE_WAIT_MS = 2000
# One early second try after a read that left a client unread.
RETRY_MS = 15_000

# A worker lives until its answer has been delivered, whoever else is gone:
# dropping the last reference on its own thread would delete it there.
_alive: set[WorkListWorker] = set()


def _now() -> datetime:
    return datetime.now().astimezone()


def _wanted(entry: dict) -> bool:
    return bool(work_group(entry)) and work_is_recent(entry, _now())


class WorkList(QObject):
    """Drives the work list of the app document."""

    startRequested = Signal(object)
    resumeRequested = Signal(object)
    serverUnreachable = Signal()
    changed = Signal()  # the rows were drawn again

    def __init__(
        self,
        bridge,
        registry_manager,
        lock_manager,
        *,
        can_read=lambda: True,
        is_showing=lambda: True,
        worker_id=lambda: "",
        toast=lambda message: None,
        parent=None,
    ):
        """`can_read` is false while a list is open or opening, or the server
        is down. `is_showing` is whether the page is on screen."""
        super().__init__(parent)
        self._bridge = bridge
        self._registry = registry_manager
        self._locks = lock_manager
        self._can_read = can_read
        self._is_showing = is_showing
        self._worker_id = worker_id
        self._toast = toast

        self._clients: list[tuple[str, str]] = []
        self._entries: dict[str, list] = {}
        self._hidden: dict[str, set] = {}
        self._failed: set[str] = set()
        self._loaded = False  # every client has answered once
        self._server_down = False
        # What the command bar asks to see: one client's lists, a search text.
        self._only = ""
        self._query = ""
        self._retried = False  # until a read with no failure
        self._closed = False  # shut down: nothing may start a worker again
        self._worker: WorkListWorker | None = None
        # Stopped ones too, until they end: closing waits for every one.
        self._running: set[WorkListWorker] = set()
        # (resume payload, the stale lock, the question) while it is on screen.
        self._pending: tuple[dict, dict, dict] | None = None

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(REFRESH_MS)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._on_tick)

        bridge.workActionRequested.connect(self._on_action)
        bridge.refreshWorkRequested.connect(self.refresh)
        bridge.takeOverAnswered.connect(self._on_take_over)
        bridge.confirmChanged.connect(self._on_confirm_changed)

    # --- what MainWindow calls --------------------------------------------------

    def set_clients(self, clients: list[tuple[str, str]]) -> None:
        """(id, name) of every client, as the command bar's picker read them."""
        self.stop()
        self._clients = list(clients)
        self._loaded = False
        self._push()

    def set_filter(self, client_id: str, query: str) -> None:
        """Draw only this client's lists ("" for all) that match `query`."""
        if (client_id, query) != (self._only, self._query):
            self._only, self._query = client_id, query
            self._push()

    def lists(self) -> dict[str, list[dict]] | None:
        """Every client's rows, unfiltered, by client id; None while the first
        read is still going."""
        if not self._loaded:
            return None
        rows: dict[str, list[dict]] = {}
        for group in self._payload(self._clients, "")["groups"]:
            for row in group["rows"]:
                rows.setdefault(row["key"].split("|")[0], []).append(row)
        return rows

    def show_entries(self, entries: dict[str, list]) -> None:
        """Draw these entries, by client id, as a finished read would: the
        seam for the render script."""
        self.stop()
        self._entries = {client_id: list(rows) for client_id, rows in entries.items()}
        self._hidden, self._failed = {}, set()
        self._loaded = True
        self._push()

    def refresh(self) -> None:
        """Read every client again. One run at a time; the rows on screen stay."""
        if self._closed or self._worker is not None or not self._clients or not self._can_read():
            return
        worker = WorkListWorker(
            self._registry,
            [client_id for client_id, _name in self._clients],
            _now().date() - timedelta(days=WORK_DAYS),
            _wanted,
        )
        worker.client_read.connect(self._on_read)
        worker.client_failed.connect(self._on_failed)
        worker.unreachable.connect(self.serverUnreachable)
        worker.finished.connect(self._on_finished)
        self._worker = worker
        self._running.add(worker)
        _alive.add(worker)
        worker.start()

    def stop(self) -> None:
        """Stop reading without waiting: a list is starting."""
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.requestInterruption()

    def set_server_down(self, down: bool) -> None:
        if bool(down) == self._server_down:
            return
        self._server_down = bool(down)
        self._push()
        if not down:
            self.stop()  # a read begun during the outage may still be failing
            self.refresh()

    def wait(self, timeout_ms: int = 10000) -> None:
        """Block until the workers are done, a stopped one included. Their
        answers are queued: the caller still has to run the event loop."""
        for worker in list(self._running):
            worker.wait(timeout_ms)

    def shutdown(self) -> None:
        self._closed = True
        self._timer.stop()
        self._retry.stop()
        self.stop()
        self.wait(CLOSE_WAIT_MS)

    # --- the worker's answers -----------------------------------------------------

    def _on_read(self, client_id: str, entries: list, hidden) -> None:
        if self.sender() is not None and self.sender() is not self._worker:
            return  # stopped meanwhile
        self._entries[client_id] = list(entries)
        if hidden is not None:
            self._hidden[client_id] = set(hidden)
            self._failed.discard(client_id)
        self._push()

    def _on_failed(self, client_id: str) -> None:
        if self.sender() is not None and self.sender() is not self._worker:
            return
        self._failed.add(client_id)  # its last rows stay
        self._push()

    def _on_finished(self) -> None:
        worker = self.sender()
        self._running.discard(worker)
        if worker is self._worker:
            self._worker = None
            # Complete only if every client answered: a server that could not
            # be listed answers for none.
            answered = set(self._entries) | self._failed
            if all(client_id in answered for client_id, _name in self._clients):
                self._loaded = True
                self._push()
            if not self._failed:
                self._retried = False
            elif not self._retried:
                self._retried = True
                self._retry.start(RETRY_MS)
        _alive.discard(worker)

    def _on_tick(self) -> None:
        if self._is_showing():
            self.refresh()

    # --- the page ----------------------------------------------------------------

    def _push(self) -> None:
        clients = [c for c in self._clients if not self._only or c[0] == self._only]
        self._bridge.set_work(self._payload(clients, self._query))
        self.changed.emit()

    def _payload(self, clients: list[tuple[str, str]], query: str) -> dict:
        return work_payload(
            clients,
            self._entries,
            worker_id=self._worker_id() or "",
            hidden=self._hidden,
            failed=self._failed,
            loading=not self._loaded,
            server_down=self._server_down,
            query=query,
        )

    def _find(self, key: str) -> tuple[str, dict] | None:
        return next(
            (
                (client_id, entry)
                for client_id, entries in self._entries.items()
                for entry in entries
                if work_key(client_id, entry) == key
            ),
            None,
        )

    def _on_action(self, key: str) -> None:
        found = self._find(key)
        if found is None or self._server_down:
            return
        client_id, entry = found
        group = work_group(entry)
        if group == "waiting":
            if self._started_meanwhile(client_id, key):
                return
            self.startRequested.emit({
                "session_path": entry.get("session_path", ""),
                "client_id": client_id,
                "packing_list_name": entry.get("packing_list_name", ""),
                "list_file": entry.get("packing_list_path", ""),
            })
        elif group == "continue":
            info = {
                "session_path": entry.get("session_path", ""),
                "client_id": client_id,
                "packing_list_name": entry.get("packing_list_name", ""),
                "work_dir": entry.get("work_dir", ""),
                "session_id": entry.get("session_id", ""),
                "take_over": None,
            }
            stale = self._locks.takeable_lock(entry.get("work_dir", ""))
            if stale is None:
                self.resumeRequested.emit(info)
                return
            question = takeover_payload(entry, stale)
            self._pending = (info, stale, question)
            self._bridge.set_confirm(question)

    def _started_meanwhile(self, client_id: str, key: str) -> bool:
        """The row is up to 2 minutes old: ask the registry before starting, or a
        list another PC has since packed would be marked as being packed again."""
        try:
            entries = self._registry.get_all_entries(client_id)
        except OSError:
            return False  # the start itself says what is wrong
        now = next((e for e in entries if work_key(client_id, e) == key), None)
        if now is None or now.get("status") == "not_started":
            return False
        self._entries[client_id] = entries
        self._push()
        self._toast(_("Somebody has started this list since. The page now shows where it is."))
        return True

    def _on_confirm_changed(self) -> None:
        # Another question, or none, has replaced ours: it can't be answered now.
        if self._pending is not None and self._bridge.confirm != self._pending[2]:
            self._pending = None

    def _on_take_over(self, yes: bool) -> None:
        pending, self._pending = self._pending, None
        if pending is None:
            return  # the question on screen is Sessions'
        self._bridge.set_confirm({})
        if yes:
            info, stale, _question = pending
            self.resumeRequested.emit({**info, "take_over": stale})
