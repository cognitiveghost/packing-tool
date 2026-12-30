"""The close-up view: its menu, the PC's saved choice, and its two side columns."""

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from test_packer_bridge import _eval, _row, _until_js, page  # noqa: F401
from test_packer_scanner_focus import ITEMS, STATE, _showing
from test_waiting_screen import load  # noqa: F401

from gui.packer_bridge import banner_payload, queue_payload

OVERVIEW = {
    "rows": [
        {"order": "#1001", "courier": "DPD", "units": 24, "state": "left"},
        {"order": "#1002", "courier": "nan", "units": 3, "state": "left"},
        {"order": "#1003", "courier": "DHL", "units": 1, "state": "skipped"},
        {"order": "#1000", "courier": "DPD", "units": 6, "state": "packed"},
    ],
    "last_seconds": 130,
}


def test_the_queue_names_every_order_and_the_last_time():
    payload = queue_payload(OVERVIEW, "#1001")
    assert payload["current"] == "#1001"
    assert payload["lastTime"] == "2:10"
    assert [r["courier"] for r in payload["rows"]] == ["DPD", "", "DHL", "DPD"]
    assert queue_payload({"rows": [], "last_seconds": 3723}, "")["lastTime"] == "1:02:03"
    assert queue_payload({"rows": [], "last_seconds": 0}, "")["lastTime"] == ""


def test_the_banner_lists_each_fact_under_its_label():
    fields = banner_payload("#1", {"shipping_provider": "DPD", "tags": ["Gift", "VIP"]})["fields"]
    assert fields == [{"label": "Courier", "value": "DPD"}, {"label": "Tags", "value": "Gift, VIP"}]


def test_the_logic_lists_left_skipped_and_packed_orders(load):  # noqa: F811
    logic = load()
    state = logic.session_packing_state
    numbers = list(logic.orders_data)
    state["completed_orders"] = [numbers[1], numbers[0]]
    state["skipped_orders"] = [numbers[2]]
    rows = logic.queue_overview()["rows"]
    assert [(r["order"], r["state"]) for r in rows[-2:]] == [
        (numbers[0], "packed"), (numbers[1], "packed")]  # newest first
    assert rows[0] == {"order": numbers[2], "courier": rows[0]["courier"],
                       "units": rows[0]["units"], "state": "skipped"}
    assert len(rows) == len(numbers)
    assert all(r["units"] > 0 for r in rows)


def test_close_up_is_the_pcs_choice_and_leaves_the_workers_view_alone(main_window, qtbot):
    widget = main_window.packer_mode_widget
    saved = []
    widget.view_changed.connect(saved.append)

    widget.bridge.setView("near")
    assert widget.bridge.view["name"] == "near"
    assert QSettings("PackingTool", "Shell").value("packer/close_view", type=bool) is True
    assert saved == []

    # Another worker sits down at this PC: still close up.
    main_window._on_worker_chosen("worker_009", "Petya")
    assert widget.bridge.view == {"name": "near", "worker": "Petya"}

    # A distance view, even the one already saved, ends Close-up and is saved.
    widget.bridge.setView("table")
    assert widget.bridge.view["name"] == "table"
    assert QSettings("PackingTool", "Shell").value("packer/close_view", type=bool) is False
    assert saved == ["table"]


def test_only_close_up_reads_the_order_list(qtbot):
    widget = _showing(qtbot)
    reads = []
    widget.set_queue_source(lambda: reads.append(1) or OVERVIEW)
    widget.display_order(ITEMS, STATE)
    assert reads == [] and widget.bridge.queue == {}

    widget.set_close_view(True)
    assert widget.bridge.queue["rows"]
    widget.set_close_view(False)
    assert widget.bridge.queue == {}


def test_the_scan_log_is_the_open_orders_newest_first(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    widget.update_item_row(0, 4, False)
    widget.log_scan("4006381", "unknown")
    scans = widget.bridge.orderInfo["scans"]
    assert [(s["code"], s["result"], s["ok"]) for s in scans] == [
        ("4006381", "unknown", False), (ITEMS[0]["SKU"], f"4 / {STATE[0]['required']}", True)]
    for n in range(20):
        widget.log_scan(str(n), "extra")
    assert len(widget.bridge.orderInfo["scans"]) == 8

    widget.clear_screen()
    widget.display_order(ITEMS, STATE)
    assert widget.bridge.orderInfo["scans"] == []
    widget.clear_screen()
    assert widget.bridge.orderInfo == {}
    widget.log_scan("x", "unknown")  # nothing open: nothing kept
    assert widget.bridge.orderInfo == {}


def test_esc_closes_an_open_menu_before_it_asks_to_skip(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    closed = []
    widget.bridge.closeMenus.connect(lambda: closed.append(1))
    widget.bridge.setMenuOpen(True)
    QTest.keyClick(widget.window(), Qt.Key.Key_Escape)
    assert closed == [1] and widget.bridge.skip == {}
    widget.bridge.setMenuOpen(False)
    QTest.keyClick(widget.window(), Qt.Key.Key_Escape)
    assert widget.bridge.skip["order"]


def _click(view, selector):
    view.page().runJavaScript(f'document.querySelector("{selector}").click()')


def _shown(element):
    return f"getComputedStyle(document.getElementById('{element}')).display"


def test_the_close_up_page_draws_three_columns(page, qtbot):  # noqa: F811
    view, bridge = page
    opened, reopened = [], []
    bridge.openOrderRequested.connect(opened.append)
    bridge.reopenOrderRequested.connect(reopened.append)
    bridge.set_view("near", "Ivan")
    bridge.set_queue(queue_payload(OVERVIEW, "#1001"))
    bridge.set_banner(banner_payload("#1001", {"notes": "Add a sample", "shipping_provider": "DPD"}))
    bridge.set_items([_row(), _row(row=1, sku="LIP-RED", required=2, packed=2)])
    bridge.set_order_info({"seconds": 102, "scans": [
        {"time": "14:22:51", "code": "LIP-RED", "result": "2 / 2", "ok": True},
        {"time": "14:22:44", "code": "400", "result": "unknown", "ok": False}]})

    _until_js(qtbot, view, "document.querySelectorAll('.ns-scan').length === 2")
    for element in ("queue", "near-side", "near-note", "near-head", "sku-list"):
        assert _eval(qtbot, view, _shown(element)) != "none", element
    assert _eval(qtbot, view, _shown("strip")) == "none"
    text = "document.getElementById('%s').textContent"
    assert _eval(qtbot, view, text % "near-number") == "#1001"
    assert _eval(qtbot, view, text % "near-units") == "5 of 10"
    assert _eval(qtbot, view, text % "near-time").startswith("1:4")
    assert "DPD" in _eval(qtbot, view, text % "near-fields")
    assert _eval(qtbot, view, "document.querySelectorAll('.nq-row').length") == 2  # Left
    assert _eval(qtbot, view, "document.querySelector('.nq-row--current .nq-order').textContent") == "#1001"
    assert _eval(qtbot, view, "document.querySelectorAll('.ns-scan--bad').length") == 1

    _click(view, ".nq-row[data-order='#1002']")
    qtbot.waitUntil(lambda: opened == ["#1002"], timeout=5000)

    _click(view, "[data-tab='packed']")
    _until_js(qtbot, view, "document.querySelectorAll('.nq-row').length === 1")
    _click(view, ".nq-row")
    qtbot.waitUntil(lambda: reopened == ["#1000"], timeout=5000)


def test_between_orders_the_right_column_offers_the_last_packed(page, qtbot):  # noqa: F811
    view, bridge = page
    reopened = []
    bridge.reopenOrderRequested.connect(reopened.append)
    bridge.set_view("near", "")
    bridge.set_queue(queue_payload(OVERVIEW, ""))
    bridge.set_waiting({"leftTitle": "Left to pack: 2 orders", "couriers": [], "back": [],
                        "last": {"order": "#1000", "label": "#1000", "note": "DPD, 6 items"}})
    _until_js(qtbot, view, "document.getElementById('near-last-note').textContent === 'DPD, 6 items, 2:10'")
    assert _eval(qtbot, view, _shown("near-order")) == "none"
    assert _eval(qtbot, view, _shown("wait-last")) == "none"
    _click(view, "#near-last-reopen")
    qtbot.waitUntil(lambda: reopened == ["#1000"], timeout=5000)


def test_the_view_menu_opens_and_a_press_elsewhere_closes_it(page, qtbot):  # noqa: F811
    view, bridge = page
    toggled, asked = [], []
    bridge.menuToggled.connect(toggled.append)
    bridge.viewRequested.connect(asked.append)
    bridge.set_view("table", "Ivan")
    _until_js(qtbot, view, "document.getElementById('view-menu-worker').textContent.includes('Ivan')")
    button = "#strip [data-action='viewMenu']"
    _click(view, button)
    qtbot.waitUntil(lambda: toggled == [True], timeout=5000)
    _click(view, "#keys")
    qtbot.waitUntil(lambda: toggled == [True, False], timeout=5000)
    _click(view, button)
    _click(view, "#view-menu [data-view='near']")
    qtbot.waitUntil(lambda: asked == ["near"], timeout=5000)
    assert _eval(qtbot, view, "document.getElementById('view-menu').hidden") is True


def test_a_list_click_ends_the_hold_on_a_finished_order(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    opened = []
    widget.open_order_requested.connect(opened.append)
    widget.bridge.openWaiting("#1002")
    assert opened == []  # an order is open

    widget.clear_screen_later(600_000)
    widget.bridge.openWaiting("#1002")
    assert opened == ["#1002"]


def test_the_same_order_drawn_again_keeps_its_scans_and_a_menu_closes(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    widget.log_scan("400", "unknown")
    closed = []
    widget.bridge.closeMenus.connect(lambda: closed.append(1))
    widget.bridge.setMenuOpen(True)
    widget.display_order(ITEMS, STATE)
    assert closed == [1]
    assert [s["code"] for s in widget.bridge.orderInfo["scans"]] == ["400"]
