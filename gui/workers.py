"""Background QThread workers for slow I/O during session start/end."""
import logging
import os
import threading

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QApplication

from packing_tool.session_details import (
    UNREADABLE_SHAPE,
    SessionFilesError,
    error_cause,
    load_session_details,
)
from packing_tool.session_manager import SessionManager
from packing_tool.timing import timed
from shared.i18n import _

logger = logging.getLogger(__name__)


class SessionStartWorker(QThread):
    """
    Background worker for the slow I/O steps when starting a session.

    Performs PackerLogic construction (reads packer_config + packing_state from server)
    and load_packing_list_json (reads + parses the packing list JSON) off the UI thread.

    Lock acquisition and heartbeat setup remain on the main thread because stale-lock
    handling requires a QMessageBox interaction.

    Usage (blocking-with-progress pattern):
        worker = SessionStartWorker(client_id, profile_manager, work_dir, packing_list_path)
        worker.start()
        while not worker.wait(50):
            QApplication.processEvents()
        if worker.error:
            raise worker.error
        self.logic = worker.logic
    """

    # 2: reading saved progress. 3: reading the packing list. Step 1, the
    # lock, is the caller's (it can ask a question, so it is on the UI thread).
    step = Signal(int)

    def __init__(self, client_id, profile_manager, work_dir, packing_list_path, parent=None):
        super().__init__(parent)
        self._client_id = client_id
        self._profile_manager = profile_manager
        self._work_dir = work_dir
        self._packing_list_path = packing_list_path
        # Results (read by main thread after wait())
        self.logic = None
        self.order_count = 0
        self.list_name = ""
        self.error = None  # Exception instance if failed

    def run(self) -> None:
        try:
            from packing_tool.packer_logic import PackerLogic
            self.step.emit(2)
            logic = PackerLogic(
                client_id=self._client_id,
                profile_manager=self._profile_manager,
                work_dir=str(self._work_dir),
            )
            self.step.emit(3)
            order_count, list_name = logic.load_packing_list_json(str(self._packing_list_path))
            # Move Qt object ownership back to the main thread
            logic.moveToThread(QApplication.instance().thread())
            self.logic = logic
            self.order_count = order_count
            self.list_name = list_name
        except Exception as exc:
            self.error = exc


class SessionEndWorker(QThread):
    """
    Background worker for the slow server-write operations at session end.

    Accepts a single callable (write_fn) that captures all necessary context
    via closure, keeping this class generic and the caller readable.

    Usage (blocking-with-progress pattern):
        worker = SessionEndWorker(lambda: _do_all_slow_writes())
        worker.start()
        while not worker.wait(50):
            QApplication.processEvents()
        if worker.error:
            logger.error(...)
        # Proceed with lock release / UI reset
    """

    def __init__(self, write_fn, parent=None):
        super().__init__(parent)
        self._write_fn = write_fn
        self.error = None

    def run(self) -> None:
        try:
            self._write_fn()
        except Exception as exc:
            logger.exception("SessionEndWorker: unexpected error")
            self.error = exc


class RegistryRefreshWorker(QThread):
    """Reads a client's session registry off the UI thread.

    1. ensure_registry(): a one-time scan if the file is missing
    2. refresh_available_lists(): packing lists uploaded since
    3. get_all_entries(): every entry with its status resolved

    Both signals carry the client id, so an answer for a client the packer
    has already left can be dropped.
    """

    refresh_complete = Signal(str, list)  # (client_id, entries)
    refresh_failed = Signal(str, str)  # (client_id, cause)

    def __init__(self, registry_manager, client_id: str, parent=None):
        super().__init__(parent)
        self._registry = registry_manager
        self._client_id = client_id

    def run(self) -> None:
        try:
            # A missing registry file reads as empty, and an unreachable server
            # can look like that. Listing the server's root first lets the
            # real error out, so the page can say the refresh failed (frame 7f).
            os.listdir(self._registry.profile_manager.base_path)
            with timed("sessions refresh"):
                self._registry.ensure_registry(self._client_id)
                self._registry.refresh_available_lists(self._client_id)
                entries = self._registry.get_all_entries(self._client_id)
            logger.info("sessions refresh: %d entries", len(entries))
        except Exception as error:
            logger.exception("RegistryRefreshWorker failed")
            self.refresh_failed.emit(self._client_id, error_cause(error))
        else:
            self.refresh_complete.emit(self._client_id, entries)


class WorkListWorker(QObject):
    """Reads every client's lists off the UI thread, for the Packing page's
    work list, in two passes so rows appear as they arrive.

    A daemon thread, not a QThread: a scan on a slow share cannot always be
    stopped, and closing the app must neither wait for it nor destroy it.

    Pass 1 reads each client's registry. Pass 2 goes client by client again:
    it registers lists uploaded since `since` and finds the sessions that no
    longer exist or that Fulfilment closed. requestInterruption() stops it at
    the next client or session.
    """

    client_read = Signal(str, list, object)  # (client_id, entries, hidden ids or None)
    client_failed = Signal(str)
    unreachable = Signal()
    finished = Signal()

    def __init__(self, registry_manager, client_ids, since, wanted):
        """`wanted(entry)` says whether the page would show the entry."""
        super().__init__()  # no parent: the window may go while the thread reads
        self._registry = registry_manager
        self._client_ids = list(client_ids)
        self._since = since
        self._wanted = wanted
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="work-list", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def requestInterruption(self) -> None:
        self._stop.set()

    def isInterruptionRequested(self) -> bool:
        return self._stop.is_set()

    def wait(self, timeout_ms: int) -> bool:
        self._thread.join(timeout_ms / 1000)
        return not self._thread.is_alive()

    def _run(self) -> None:
        try:
            self.run()
        finally:
            self.finished.emit()

    def run(self) -> None:
        try:
            # As RegistryRefreshWorker: a missing registry file reads as empty,
            # and an unreachable server can look like that.
            os.listdir(self._registry.profile_manager.base_path)
        except OSError:
            logger.exception("Work list: the server could not be listed")
            self.unreachable.emit()
            return
        with timed("work list, pass 1"):
            for client_id in self._client_ids:
                if self.isInterruptionRequested():
                    return
                try:
                    entries = self._registry.get_all_entries(client_id)
                except Exception:
                    logger.exception("Work list: client %s could not be read", client_id)
                    self.client_failed.emit(client_id)
                else:
                    self.client_read.emit(client_id, entries, None)
        with timed("work list, pass 2"):
            for client_id in self._client_ids:
                if self.isInterruptionRequested():
                    return
                try:
                    if not self._registry.ensure_registry(
                        client_id, stop=self.isInterruptionRequested
                    ):
                        raise OSError("the registry could not be built")
                    self._registry.refresh_available_lists(
                        client_id,
                        since=self._since,
                        stop=self.isInterruptionRequested,
                        strict=True,
                    )
                    entries = self._registry.get_all_entries(client_id)
                    hidden = self._hidden_sessions(client_id, entries)
                except Exception:
                    logger.exception("Work list: client %s could not be read", client_id)
                    self.client_failed.emit(client_id)
                else:
                    if not self.isInterruptionRequested():
                        self.client_read.emit(client_id, entries, hidden)

    def _hidden_sessions(self, client_id: str, entries: list) -> set:
        """Ids of shown sessions whose folder is gone, or that are closed."""
        sessions = self._registry.profile_manager.get_sessions_root() / f"CLIENT_{client_id}"
        try:
            folders = set(os.listdir(sessions))
        except OSError:
            return set()  # keep the rows: nothing says they are gone
        manager = SessionManager(client_id)
        hidden = set()
        for session_id in {str(e.get("session_id", "")) for e in entries if self._wanted(e)}:
            if self.isInterruptionRequested():
                break
            if session_id not in folders or manager.closed_status(sessions / session_id):
                hidden.add(session_id)
        return hidden


class SessionDetailsWorker(QThread):
    """Reads one session's files off the UI thread (spec section 7.1)."""

    loaded = Signal(str, object)  # (key, details)
    failed = Signal(str, str, str)  # (key, path, cause)

    def __init__(self, key: str, entry: dict, parent=None):
        super().__init__(parent)
        self._key = key
        self._entry = dict(entry)

    def run(self) -> None:
        try:
            details = load_session_details(self._entry)
        except SessionFilesError as error:
            self.failed.emit(self._key, error.path, error.cause)
        except Exception:
            logger.exception("SessionDetailsWorker failed")
            self.failed.emit(self._key, str(self._entry.get("work_dir", "")), _(UNREADABLE_SHAPE))
        else:
            self.loaded.emit(self._key, details)
