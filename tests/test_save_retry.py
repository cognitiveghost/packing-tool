"""A failed state save is retried until it lands, and the next order waits for it.

Spec: docs/superpowers/specs/2026-12-21-packer-save-retry-design.md
"""

import json
import threading
import time

import pytest

import packing_tool.packer_logic as packer_logic_module
from packing_tool.async_state_writer import AsyncStateWriter

ORDERS = [
    ("ORD-1", "DHL", [{"sku": "SKU-1", "quantity": 1, "product_name": "One"}]),
    ("ORD-2", "DHL", [{"sku": "SKU-2", "quantity": 1, "product_name": "Two"}]),
]


def _wait_for(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------------------
# AsyncStateWriter
# ---------------------------------------------------------------------------


class _Share:
    """A write target that can be switched off, recording every state it took."""

    def __init__(self):
        self.up = False
        self.landed = []

    def write(self, state):
        if not self.up:
            raise OSError("share is down")
        self.landed.append(state)


def test_failed_write_is_retried_until_it_lands():
    share = _Share()
    writer = AsyncStateWriter(share.write, retry_seconds=0.02)
    try:
        writer.schedule({"n": 1})
        assert writer.flush() is False  # one attempt made, no hanging on the retries
        assert writer.has_unsaved()
        share.up = True
        assert _wait_for(lambda: share.landed == [{"n": 1}])
        assert _wait_for(lambda: not writer.has_unsaved())
        assert writer.flush() is True
    finally:
        writer.shutdown()


def test_a_newer_state_replaces_the_failed_one_so_an_old_state_never_lands_last():
    share = _Share()
    writer = AsyncStateWriter(share.write, retry_seconds=0.05)
    try:
        writer.schedule({"n": 1})
        writer.flush()
        writer.schedule({"n": 2})  # fails too, replaces state 1
        writer.flush()
        share.up = True
        assert _wait_for(lambda: share.landed != [])
        assert _wait_for(lambda: not writer.has_unsaved())
        time.sleep(0.2)  # no later retry may bring state 1 back
        assert share.landed == [{"n": 2}]
    finally:
        writer.shutdown()


def test_state_scheduled_while_a_retry_waits_lands_at_once():
    share = _Share()
    writer = AsyncStateWriter(share.write, retry_seconds=60)  # retry far away
    try:
        writer.schedule({"n": 1})
        writer.flush()
        share.up = True
        writer.schedule({"n": 2})
        assert writer.flush() is True
        assert share.landed == [{"n": 2}]
    finally:
        writer.shutdown()


def test_drop_all_ends_the_retries():
    share = _Share()
    writer = AsyncStateWriter(share.write, retry_seconds=0.02)
    try:
        writer.schedule({"n": 1})
        writer.flush()
        writer.drop_all()
        share.up = True
        time.sleep(0.2)
        assert share.landed == []
        assert not writer.has_unsaved()
    finally:
        writer.shutdown()


def test_drop_all_holds_for_a_write_that_is_already_in_flight():
    entered, release = threading.Event(), threading.Event()
    attempts = []

    def _slow_failure(state):
        attempts.append(state)
        entered.set()
        release.wait(5)
        raise OSError("share is down")

    writer = AsyncStateWriter(_slow_failure, retry_seconds=0.02)
    try:
        writer.schedule({"n": 1})
        assert entered.wait(5)
        writer.drop_all()
        release.set()
        assert writer.flush() is True
        time.sleep(0.2)
        assert attempts == [{"n": 1}]
    finally:
        writer.shutdown()


def test_shutdown_tries_a_failed_state_one_last_time_and_does_not_hang():
    share = _Share()
    writer = AsyncStateWriter(share.write, retry_seconds=60)
    writer.schedule({"n": 1})
    writer.flush()
    share.up = True
    writer.shutdown()
    assert share.landed == [{"n": 1}]

    down = _Share()
    writer = AsyncStateWriter(down.write, retry_seconds=60)
    writer.schedule({"n": 1})
    writer.flush()
    started = time.monotonic()
    writer.shutdown()  # share still down: gives up, never hangs
    assert time.monotonic() - started < 5


# ---------------------------------------------------------------------------
# PackerLogic
# ---------------------------------------------------------------------------


@pytest.fixture
def logic(packer_logic_factory, session_factory):
    _session_dir, work_dir, list_path = session_factory(client_id="M", orders=ORDERS)
    logic = packer_logic_factory("M", work_dir)
    logic._state_writer._retry_seconds = 0.05
    logic.load_packing_list_json(list_path)
    return logic


@pytest.fixture
def share(monkeypatch):
    """The packing state file's share; flip .up to bring it back."""
    real = packer_logic_module.atomic_write_json
    state = {"up": True}

    def _write(path, data, *args, **kwargs):
        if not state["up"]:
            raise OSError("share is down")
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(packer_logic_module, "atomic_write_json", _write)

    class _S:
        @property
        def up(self):
            return state["up"]

        @up.setter
        def up(self, value):
            state["up"] = value

    return _S()


def _disk(logic):
    return json.loads((logic.work_dir / "packing_state.json").read_text(encoding="utf-8"))


def test_completed_order_that_did_not_save_blocks_the_next_order_until_it_lands(logic, share):
    share.up = False
    logic.start_order_packing("ORD-1")
    _result, status = logic.process_sku_scan("SKU-1")
    assert status == "ORDER_COMPLETE"
    assert logic.completion_unsaved is True
    logic.clear_current_order()  # what the window does once the order is done

    items, status = logic.start_order_packing("ORD-2")
    assert (items, status) == (None, "SAVE_PENDING")
    assert logic.current_order_number is None  # nothing was started

    share.up = True
    assert _wait_for(lambda: not logic.completion_unsaved)
    items, status = logic.start_order_packing("ORD-2")
    assert status == "ORDER_LOADED"
    logic._state_writer.flush()
    assert [o["order_number"] for o in _disk(logic)["completed"]] == ["ORD-1"]


def test_scanning_the_current_order_goes_on_while_the_share_is_down(logic, share):
    logic.start_order_packing("ORD-1")
    logic._state_writer.flush()
    share.up = False
    _result, status = logic.process_sku_scan("SKU-1")
    assert status == "ORDER_COMPLETE"  # in memory it is done; the banner is up
    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]


def test_retry_after_an_idle_period_lands_the_newest_state(logic, share):
    logic.start_order_packing("ORD-1")
    logic._state_writer.flush()
    share.up = False
    logic.process_sku_scan("SKU-1")  # completes, fails to save
    assert _disk(logic)["progress"]["completed_orders"] == 0  # file is stale
    share.up = True  # nobody scans: only the retry can fix the file
    assert _wait_for(lambda: _disk(logic)["progress"]["completed_orders"] == 1)


def test_save_failed_signal_clears_when_the_retry_lands(logic, share, qtbot):
    seen = []
    logic.save_failed.connect(seen.append)
    logic.start_order_packing("ORD-1")
    logic._state_writer.flush()
    share.up = False
    logic.process_sku_scan("SKU-1")
    share.up = True
    # Emitted on the writer thread: delivered through the event loop.
    qtbot.waitUntil(lambda: seen == [True, False], timeout=5000)


def test_stop_writing_drops_the_write_and_the_retries(logic, share):
    logic.start_order_packing("ORD-1")
    logic._state_writer.flush()
    share.up = False
    logic.process_sku_scan("SKU-1")
    before = _disk(logic)
    logic.stop_writing()  # lock lost
    share.up = True
    time.sleep(0.3)
    assert _disk(logic) == before
    assert not logic._state_writer.has_unsaved()


def test_save_state_reports_whether_it_landed(logic, share):
    assert logic.save_state() is True
    share.up = False
    assert logic.save_state() is False


# ---------------------------------------------------------------------------
# End Session no longer waits for the writer on the UI thread
# ---------------------------------------------------------------------------
# Another PC takes the list over while this one cannot save
# ---------------------------------------------------------------------------


def test_a_late_retry_does_not_overwrite_the_pc_that_took_the_list_over(logic, share):
    owner = {"ours": True}
    logic.set_write_guard(lambda: owner["ours"])
    logic.start_order_packing("ORD-1")
    logic._state_writer.flush()
    share.up = False
    logic.process_sku_scan("SKU-1")

    path = logic.work_dir / "packing_state.json"
    path.write_text('{"written_by": "the other PC"}', encoding="utf-8")
    owner["ours"] = False
    share.up = True
    assert _wait_for(lambda: not logic.has_unsaved())
    assert _disk(logic) == {"written_by": "the other PC"}


def test_retry_waits_while_the_lock_cannot_be_read(logic, share):
    owner = {"ours": None}
    logic.set_write_guard(lambda: owner["ours"])
    share.up = False
    logic.save_state()
    share.up = True
    time.sleep(0.2)
    assert logic.has_unsaved()
    owner["ours"] = True
    assert _wait_for(lambda: not logic.has_unsaved())


def test_a_write_after_a_quiet_spell_checks_the_owner_first(logic, monkeypatch):
    owner = {"ours": True}
    logic.set_write_guard(lambda: owner["ours"])
    logic.save_state()
    owner["ours"] = False
    before = _disk(logic)
    logic._owner_seen_at -= packer_logic_module.OWNER_CHECK_SECONDS + 1
    logic.start_order_packing("ORD-1")
    logic.save_state()
    assert _disk(logic) == before
    assert logic.writing_stopped


# ---------------------------------------------------------------------------
# Leaving a list whose state is not saved
# ---------------------------------------------------------------------------


@pytest.fixture
def open_list(main_window, session_factory, packer_logic_factory, share, monkeypatch):
    """A MainWindow on a list with one finished order; returns (window, logic)."""
    from packing_tool.session_manager import SessionManager

    session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=ORDERS)
    (session_dir / "session_info.json").write_text(
        json.dumps({"session_id": session_dir.name}), encoding="utf-8"
    )
    logic = packer_logic_factory("TESTCL", work_dir)
    logic.load_packing_list_json(list_path)
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-1")
    logic.clear_current_order()

    window = main_window
    window.logic = logic
    window.current_client_id = "TESTCL"
    window.current_work_dir = str(work_dir)
    window.current_session_path = str(session_dir)
    window.current_packing_list = "DHL_Orders"
    window.session_manager = SessionManager(client_id="TESTCL")
    monkeypatch.setattr("gui.main_window.QMessageBox.critical", lambda *a, **k: None)
    window.warnings = []
    monkeypatch.setattr(
        "gui.main_window.QMessageBox.warning", lambda *a, **k: window.warnings.append(a)
    )
    window.asked = []
    window.answers = []

    def _ask():
        window.asked.append(True)
        return window.answers.pop(0)

    monkeypatch.setattr(window, "_ask_unsaved", _ask)
    return window, logic


def test_end_session_waits_for_the_write_off_the_ui_thread(open_list, monkeypatch):
    window, logic = open_list
    threads = []
    real = logic.wait_saved

    def _wait():
        threads.append(threading.current_thread())
        return real()

    monkeypatch.setattr(logic, "wait_saved", _wait)
    window.end_session()
    assert threads
    assert threading.main_thread() not in threads
    assert window.asked == []
    assert window.logic is None


def test_end_session_stays_open_when_the_packer_chooses_to(open_list, share):
    window, logic = open_list
    share.up = False
    logic.save_state()
    window.answers = ["retry", "stay"]
    window.end_session()
    assert len(window.asked) == 2
    assert window.logic is logic  # still open, still retrying
    assert logic.has_unsaved()

    share.up = True
    window.end_session()
    assert window.logic is None
    assert _disk(logic)["progress"]["completed_orders"] == 1
    assert window.warnings == []


def test_leaving_without_saving_is_the_packers_choice_and_nothing_is_written_after(open_list, share):
    window, logic = open_list
    share.up = False
    logic.save_state()
    before = _disk(logic)
    window.answers = ["leave"]
    window.end_session()
    share.up = True
    time.sleep(0.2)
    assert window.logic is None
    assert _disk(logic) == before
    assert window.warnings == []  # already asked, not told twice


def test_share_lost_while_the_session_is_ending_is_reported(open_list, share, monkeypatch):
    window, _logic = open_list

    def _stats_then_share_down(**_kwargs):
        share.up = False

    monkeypatch.setattr(window.stats_manager, "record_packing", _stats_then_share_down)
    window.end_session()
    assert window.logic is None
    assert len(window.warnings) == 1


def test_writer_is_stopped_before_the_lock_is_released(open_list, monkeypatch):
    window, logic = open_list
    events = []
    real_close = logic.close
    monkeypatch.setattr(logic, "close", lambda: (events.append("closed"), real_close()))
    monkeypatch.setattr(
        window.lock_manager, "release_lock", lambda *_a: events.append("released") or True
    )
    window.end_session()
    assert events == ["closed", "released"]


def test_closing_the_window_with_unsaved_scans_can_be_cancelled(open_list, share):
    from PySide6.QtGui import QCloseEvent

    window, logic = open_list
    share.up = False
    logic.save_state()
    window.answers = ["stay"]
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()
    assert window.logic is logic
    share.up = True


def test_end_session_after_a_takeover_writes_nothing_of_its_own(open_list, share, monkeypatch):
    window, logic = open_list
    share.up = False
    logic.save_state()
    logic.set_write_guard(lambda: False)  # another PC took the list meanwhile
    share.up = True
    lost = []
    monkeypatch.setattr(window, "_on_lock_lost", lambda work_dir: lost.append(work_dir))
    window.end_session()
    assert len(lost) == 1
    assert not (logic.work_dir / "reports" / "packing_completed.xlsx").exists()
