"""The wiring between MainWindow and PackerModeWidget, not either half alone.

Bundle 5 shipped two defects that lived exactly here: `unknown_rows` had no
production caller, and the last order's deferred `clear_screen` wiped the
session-complete panel three seconds after it rendered. Every other test in
this bundle sits on one side of the seam or the other, so neither showed up.

The logic is a stub: what is under test is which widget calls MainWindow makes
in response to a scan outcome, not how PackerLogic decides the outcome.
"""

import pytest

from gui.main_window import MainWindow
from packing_tool.packer_logic import ListCheck


class StubLogic:
    """Just enough PackerLogic for on_scanner_input's product-scan branch."""

    list_check = None

    def session_item_counts(self):
        return 0, 0

    def refresh_list(self):
        return ListCheck("same")

    def take_out_to_tell(self):
        return {}

    def __init__(self, status, result=None):
        self._status = status
        self._result = result
        self.current_order_number = "1001"
        self.current_order_state = []
        self.unknown_scans = []
        self.orders_data = {"1001": {}}
        self.session_packing_state = {"completed_orders": ["1001"], "skipped_orders": []}
        self.completed_orders_metadata = []
        self.sku_map = {}
        self.started_at = None
        self.cleared = False

    def on_the_list(self, scan):
        return False

    def process_sku_scan(self, sku, confirmation_method="scanned", row=None):
        if self._status == "SKU_NOT_FOUND":
            self.unknown_scans.append(sku)
        return self._result, self._status

    def clear_current_order(self):
        self.cleared = True

    def order_collisions(self):
        return []

    def queue_overview(self):
        return {"rows": [], "last_seconds": 0}

    def waiting_overview(self):
        return {"left": 0, "couriers": [], "back": [], "last": None}

    def packed_order_numbers(self):
        return list(self.session_packing_state["completed_orders"])


@pytest.fixture
def window(qapp, tmp_path):
    config = tmp_path / "config.ini"
    config.write_text(
        "[Network]\n"
        f"FileServerPath = {tmp_path}\n"
        "ConnectionTimeout = 5\n"
        f"LocalCachePath = {tmp_path}\n"
        "[Logging]\n"
        "LogLevel = INFO\nLogRetentionDays = 30\nMaxLogSizeMB = 10\n",
        encoding="utf-8",
    )
    mw = MainWindow(config_path=str(config))
    yield mw
    mw.sessions.shutdown()
    mw.deleteLater()


def test_an_unmatched_scan_becomes_a_row_in_the_document(window):
    """Spec S3. The feature was unreachable: no caller pushed unknown_scans."""
    window.logic = StubLogic("SKU_NOT_FOUND")
    window.packer_mode_widget.display_order([], [], metadata={}, sku_map={})

    window.on_scanner_input("9999999999")

    unknown = [r for r in window.packer_mode_widget.bridge.items if r["state"] == "unknown"]
    assert [r["sku"] for r in unknown] == ["9999999999"]
    assert unknown[0]["mapBarcode"] is True


def test_the_same_wrong_barcode_twice_is_one_row(window):
    window.logic = StubLogic("SKU_NOT_FOUND")
    window.packer_mode_widget.display_order([], [], metadata={}, sku_map={})

    window.on_scanner_input("9999999999")
    window.on_scanner_input("9999999999")

    unknown = [r for r in window.packer_mode_widget.bridge.items if r["state"] == "unknown"]
    assert len(unknown) == 1


def test_opening_an_order_drops_the_previous_order_s_unmatched_scans(window):
    window.logic = StubLogic("SKU_NOT_FOUND")
    window.packer_mode_widget.display_order([], [], metadata={}, sku_map={})
    window.on_scanner_input("9999999999")

    window.packer_mode_widget.display_order([], [], metadata={}, sku_map={})

    assert not [
        r for r in window.packer_mode_widget.bridge.items if r["state"] == "unknown"
    ]


def test_the_last_order_leaves_the_panel_up_after_its_deferred_reset(window):
    """Spec S2. _handle_order_completion schedules clear_screen 3s out while
    all_orders_complete renders the panel at once, so the panel has to outlive it."""
    window.logic = StubLogic("ORDER_COMPLETE")
    widget = window.packer_mode_widget

    window._handle_order_completion("1001")
    window._show_session_complete()
    widget.clear_screen()  # what the 3s timer fires

    assert widget.bridge.sessionEnd["title"]
    assert not widget.scanner_input.isEnabled()


def test_starting_a_session_clears_the_document_and_shows_the_resumed_count(window):
    widget = window.packer_mode_widget
    widget.add_order_to_history("0999")
    widget.update_session_progress(5, 5)
    logic = StubLogic("SKU_OK")
    logic.orders_data = {"1001": {}, "1002": {}, "1003": {}}
    logic.session_packing_state = {"completed_orders": ["1001"], "skipped_orders": []}
    window.logic = logic

    window._open_packer_document()

    assert widget.bridge.history == []
    assert widget.bridge.progress["orders_done"] == 1
    assert widget.bridge.progress["orders_total"] == 3


class RecordingPublisher:
    def __init__(self):
        self.published = []

    def publish(self, completed_orders, skipped_count, completed_count=None):
        self.published.append((list(completed_orders), skipped_count))


def test_a_completed_order_is_published(window, monkeypatch):
    window.logic = StubLogic("SKU_OK")
    window._progress_publisher = RecordingPublisher()
    monkeypatch.setattr(window, "_refresh_pages", lambda *_: None)
    window._handle_order_completion("1001")
    assert window._progress_publisher.published == [(["1001"], 0)]


def test_a_skipped_order_is_published(window):
    logic = StubLogic("SKU_OK")
    logic.session_packing_state = {"completed_orders": [], "skipped_orders": []}
    logic.skip_order = lambda code, text="": logic.session_packing_state["skipped_orders"].append("1001")
    window.logic = logic
    window._progress_publisher = RecordingPublisher()
    window._on_skip_order("cancelled", "")
    assert window._progress_publisher.published == [([], 1)]


def test_a_skip_passes_its_reason(window):
    logic = StubLogic("SKU_OK")
    logic.session_packing_state = {"completed_orders": [], "skipped_orders": []}
    calls = []
    logic.skip_order = lambda code, text="": calls.append((code, text))
    window.logic = logic
    window._progress_publisher = RecordingPublisher()
    window._on_skip_order("cancelled", "")
    assert calls == [("cancelled", "")]


def test_a_refused_skip_skips_nothing(window):
    logic = StubLogic("SKU_OK")
    logic.session_packing_state = {"completed_orders": [], "skipped_orders": []}

    def refuse(code, text=""):
        raise ValueError("unknown skip reason")

    logic.skip_order = refuse
    window.logic = logic
    window._progress_publisher = RecordingPublisher()
    window._on_skip_order("x", "")
    assert window._progress_publisher.published == []


def test_a_finished_orders_reset_does_not_close_the_order_opened_after_it(
    window, qtbot, monkeypatch
):
    """_handle_order_completion schedules a reset 3 s out. An order opened in
    the meantime (the simulator, a replayed scan, leaving and coming back) was
    wiped from the screen while PackerLogic still held it open."""
    monkeypatch.setattr("gui.main_window.ORDER_CLEAR_MS", 40)
    window.logic = StubLogic("ORDER_COMPLETE")
    widget = window.packer_mode_widget

    window._handle_order_completion("1001")
    widget.display_order(
        [{"SKU": "A", "Product_Name": "A", "Quantity": 1, "Order_Number": "1002"}], []
    )
    qtbot.wait(200)

    assert [r["sku"] for r in widget.bridge.items] == ["A"]
    assert widget._order_label.text() == "#1002"
    assert widget.scanner_input.isEnabled()


def test_leaving_packer_mode_waits_for_the_cleared_page(window, qtbot):
    """A hidden web view keeps its last painted frame and shows it on the way
    back in. So the window leaves only once the cleared page has painted, and
    the scanner is off while it waits."""
    window.show()
    qtbot.waitExposed(window)
    window.switch_to_packer_mode()
    widget = window.packer_mode_widget
    qtbot.waitUntil(
        lambda: widget.bridge.painted_revision >= widget.bridge.revision, timeout=20000
    )
    widget.display_order(
        [{"SKU": "A", "Product_Name": "A", "Quantity": 1, "Order_Number": "1002"}], []
    )

    window.switch_to_session_view()

    assert window.stacked_widget.currentWidget() is widget  # not yet
    assert not widget.scanner_input.isEnabled()
    revision = widget.bridge.revision
    qtbot.waitUntil(
        lambda: window.stacked_widget.currentWidget() is window.session_widget, timeout=2000
    )
    # On the page's report, not on the 150 ms cap.
    assert widget.bridge.painted_revision >= revision
    assert widget.bridge.items == []


def test_coming_back_gives_the_scanner_back(window):
    window.packer_mode_widget.pause_scanner()
    window.switch_to_packer_mode()
    assert window.packer_mode_widget.scanner_input.isEnabled()


def test_a_window_that_is_not_showing_leaves_at_once(window):
    window.switch_to_packer_mode()
    window.switch_to_session_view()
    assert window.stacked_widget.currentWidget() is window.session_widget


class OpeningLogic(StubLogic):
    def refresh_list(self):
        return ListCheck("same")

    def take_out_to_tell(self):
        return {}

    """An order barcode scanned with no order open."""

    def __init__(self):
        super().__init__("ORDER_LOADED")
        self.current_order_number = None
        self.orders_data = {"1002": {"metadata": {}}}
        self.current_extra_items = {}
        self.session_packing_state = {"completed_orders": [], "skipped_orders": []}

    def start_order_packing(self, text):
        self.current_order_number = "1002"
        items = [
            {"SKU": "A", "Product_Name": "A", "Quantity": 1, "Order_Number": "1002"},
            {"SKU": "B", "Product_Name": "B", "Quantity": 2, "Order_Number": "1002"},
        ]
        return items, "ORDER_LOADED"


def test_opening_an_order_says_so_in_the_band(window):
    """It used to leave the band empty until the first item scan."""
    window.logic = OpeningLogic()
    window.on_scanner_input("1002")
    feedback = window.packer_mode_widget.bridge.feedback
    assert feedback["text"] == "Order #1002 · 2 items"
    assert feedback["role"] == "info"
