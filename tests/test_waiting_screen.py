"""The waiting screen between orders: what is left, what to come back to, the last one packed."""

from unittest.mock import MagicMock

import pytest
from PySide6.QtWebEngineWidgets import QWebEngineView
from test_packer_bridge import _eval, _until_js

from gui.packer_bridge import mount_packer_page, waiting_payload


def _item(sku, quantity=1):
    return {"sku": sku, "quantity": quantity, "product_name": f"Product {sku}"}


ORDERS = [
    ("#1001", "DHL", [_item("AAA", 2), _item("BBB")]),
    ("#1002", "Speedy", [_item("CCC")]),
    ("#1003", "Speedy", [_item("DDD", 2)]),
    ("#1004", "DPD", [_item("EEE")]),
]


@pytest.fixture
def load(session_factory, packer_logic_factory):
    """A PackerLogic over `orders`, resumable: call it again for the same list."""

    def _load(orders=ORDERS):
        _session, work_dir, list_path = session_factory(client_id="TESTCL", orders=orders)
        logic = packer_logic_factory("TESTCL", work_dir)
        logic.load_packing_list_json(list_path)
        return logic

    return _load


def _pack(logic, order, *skus):
    assert logic.start_order_packing(order)[1] == "ORDER_LOADED"
    for sku in skus:
        logic.process_sku_scan(sku)
    logic.clear_current_order()


def _left(overview):
    return {row["courier"]: row["left"] for row in overview["couriers"]}


# --- what the logic reports ----------------------------------------------


def test_couriers_add_up_to_every_order_largest_first(load):
    overview = load().waiting_overview()

    assert overview["left"] == 4
    assert [(r["courier"], r["left"]) for r in overview["couriers"]] == [
        ("Speedy", 2), ("DHL", 1), ("DPD", 1),
    ]
    assert overview["back"] == []
    assert overview["last"] is None


def test_a_packed_order_leaves_the_count_and_is_the_last_packed(load):
    logic = load()
    _pack(logic, "#1004", "EEE")
    _pack(logic, "#1002", "CCC")

    overview = logic.waiting_overview()

    assert overview["left"] == 2
    assert _left(overview) == {"DHL": 1, "Speedy": 1}
    assert overview["last"] == {"order": "#1002", "courier": "Speedy", "items": 1}


def test_skipped_orders_leave_the_count_and_keep_their_reason(load):
    logic = load()
    assert logic.start_order_packing("#1002")[1] == "ORDER_LOADED"
    logic.skip_order("out_of_stock")

    overview = logic.waiting_overview()

    assert overview["left"] == 3
    assert overview["back"] == [
        {"order": "#1002", "started": False, "reason": {"code": "out_of_stock", "text": ""}}
    ]


def test_skipped_then_packed_leaves_the_list(load):
    logic = load()
    logic.start_order_packing("#1002")
    logic.skip_order("out_of_stock")
    _pack(logic, "#1002", "CCC")

    assert logic.waiting_overview()["back"] == []


def test_a_half_packed_order_is_marked_started_after_the_skipped_ones(load):
    logic = load()
    _pack(logic, "#1001", "AAA")
    logic.start_order_packing("#1004")
    logic.skip_order("out_of_stock")
    _pack(logic, "#1002")  # opened, nothing scanned: not "started"

    overview = logic.waiting_overview()

    assert [(r["order"], r["started"]) for r in overview["back"]] == [
        ("#1004", False), ("#1001", True),
    ]
    assert overview["left"] == 3


def test_a_resumed_session_shows_earlier_skips_with_reasons(load):
    first = load()
    first.start_order_packing("#1003")
    first.skip_order("out_of_stock")
    assert first.wait_saved()
    first.close()

    back = load().waiting_overview()["back"]

    assert [(r["order"], r["reason"]["code"]) for r in back] == [("#1003", "out_of_stock")]


# --- what the page is told ------------------------------------------------


def test_the_payload_writes_the_sentences():
    payload = waiting_payload(
        {
            "left": 81,
            "couriers": [{"courier": "Speedy", "left": 81}],
            "back": [
                {"order": "10403", "started": False, "reason": {"code": "out_of_stock"}},
                {"order": "#10405", "started": True, "reason": None},
            ],
            "last": {"order": "10406", "courier": "DPD", "items": 6},
        }
    )

    assert payload["leftTitle"] == "Left to pack: 81 orders"
    assert [(r["order"], r["label"], r["note"]) for r in payload["back"]] == [
        ("10403", "#10403", "Out of stock"),
        ("#10405", "#10405", "Started"),
    ]
    assert payload["last"] == {"order": "10406", "label": "#10406", "note": "DPD, 6 items"}


def test_only_skipped_orders_left_says_so():
    payload = waiting_payload(
        {"left": 0, "couriers": [], "last": None,
         "back": [{"order": "1", "started": False, "reason": None}]}
    )

    assert payload["leftTitle"] == "Only skipped orders are left"


def test_nothing_at_all_to_show_has_no_left_title():
    assert waiting_payload({"left": 0, "couriers": [], "back": [], "last": None})["leftTitle"] == ""


# --- the window ------------------------------------------------------------


@pytest.fixture
def window(main_window, load):
    main_window.logic = load()
    main_window._open_packer_document()
    return main_window


def _waiting(window):
    return window.packer_mode_widget.bridge.waiting


def test_a_loaded_session_shows_the_waiting_screen(window):
    assert _waiting(window)["leftTitle"] == "Left to pack: 4 orders"


def test_an_open_order_hides_it_and_a_skip_brings_it_back(window):
    window.on_scanner_input("#1002")
    assert _waiting(window) == {}

    window._on_skip_order("out_of_stock")

    assert [r["label"] for r in _waiting(window)["back"]] == ["#1002"]


def test_open_loads_the_order_as_a_scan_would_and_holds_the_hand_buttons(window):
    widget = window.packer_mode_widget

    widget.bridge.openWaiting("#1003")

    assert window.logic.current_order_number == "#1003"
    assert _waiting(window) == {}
    # A double click on Open must not reach "+1 by hand" under the pointer.
    widget.bridge.confirmItem(0)
    assert widget.bridge.items[0]["packed"] == 0


def test_open_is_ignored_while_an_order_is_open(window):
    window.on_scanner_input("#1002")

    window.packer_mode_widget.bridge.openWaiting("#1003")

    assert window.logic.current_order_number == "#1002"


def test_open_is_ignored_while_the_scanner_is_off(window):
    window.packer_mode_widget.pause_scanner()

    window.packer_mode_widget.bridge.openWaiting("#1003")

    assert window.logic.current_order_number is None


def test_open_refuses_look_alike_numbers_like_a_scan(main_window, load):
    main_window.logic = load(
        [("#2001", "DHL", [_item("AAA")]), ("2001", "DHL", [_item("BBB")])]
    )
    main_window._open_packer_document()

    main_window.packer_mode_widget.bridge.openWaiting("2001")

    assert main_window.logic.current_order_number is None
    assert "Neither can be opened" in main_window.packer_mode_widget.bridge.feedback["text"]


def test_a_finished_order_is_held_then_the_screen_counts_it(window):
    window.on_scanner_input("#1002")
    window.on_scanner_input("CCC")
    assert _waiting(window) == {}  # still on screen

    window.packer_mode_widget.clear_screen()

    assert _waiting(window)["last"]["label"] == "#1002"
    assert _waiting(window)["leftTitle"] == "Left to pack: 3 orders"


def test_reopen_asks_and_refreshes_the_numbers(window, monkeypatch):
    window.on_scanner_input("#1002")
    window.on_scanner_input("CCC")
    window.packer_mode_widget.clear_screen()
    asked = []
    monkeypatch.setattr(
        "gui.main_window.ConfirmDialog.ask", lambda *a, **k: asked.append(k["title"]) or True
    )
    monkeypatch.setattr(window, "session_manager", MagicMock())
    monkeypatch.setattr(window.lock_manager, "owns_lock", lambda *_a: True)
    window.current_work_dir = window.logic.work_dir
    window.current_session_path = window.logic.work_dir.parent.parent

    window.packer_mode_widget.bridge.reopenPacked("#1002")

    assert asked == ["Reopen order #1002?"]
    assert _waiting(window)["last"] == {}
    assert _waiting(window)["leftTitle"] == "Left to pack: 4 orders"


def test_a_declined_reopen_leaves_the_band_button_on_its_own_order(window, monkeypatch):
    monkeypatch.setattr("gui.main_window.ConfirmDialog.ask", lambda *a, **k: False)
    window._reopen_candidate = "#1001"

    window.packer_mode_widget.bridge.reopenPacked("#1002")

    assert window._reopen_candidate == "#1001"


# --- the page ----------------------------------------------------------------


def _page(qtbot, height=768):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_packer_page(view)
    view.resize(1366, height - 60)  # under the command bar
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    return view, bridge


def _overview(couriers, skipped=0):
    return {
        "left": sum(range(1, couriers + 1)),
        "couriers": [{"courier": f"Courier {i}", "left": i} for i in range(couriers, 0, -1)],
        "back": [
            {"order": f"#{3000 + i}", "started": False, "reason": {"code": "out_of_stock"}}
            for i in range(skipped)
        ],
        "last": None,
    }


COUNT = "document.querySelectorAll('#{0} .wait-row').length"


@pytest.mark.parametrize("couriers", [0, 1, 8])
def test_the_page_draws_a_row_per_courier(qtbot, couriers):
    view, bridge = _page(qtbot)

    bridge.set_waiting(waiting_payload(_overview(couriers, skipped=1)))

    _until_js(qtbot, view, "document.getElementById('waiting').hidden === false")
    assert _eval(qtbot, view, COUNT.format("wait-couriers")) == couriers
    assert _eval(qtbot, view, "document.getElementById('list-empty').hidden") is True
    assert _eval(qtbot, view, "document.getElementById('wait-last').hidden") is True


def test_thirty_skipped_orders_scroll_inside_their_column_in_bulgarian(qtbot):
    from main import APP_ROOT
    from shared import i18n

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))
    view, bridge = _page(qtbot)

    bridge.set_waiting(waiting_payload(_overview(8, skipped=30)))

    _until_js(qtbot, view, "document.querySelectorAll('#wait-back .wait-row').length === 30")
    right = "document.getElementById('wait-right')"
    assert _eval(qtbot, view, f"{right}.scrollHeight > {right}.clientHeight") is True
    assert _eval(qtbot, view, f"{right}.scrollWidth <= {right}.clientWidth") is True
    assert _eval(qtbot, view, "document.body.scrollHeight <= window.innerHeight") is True
    assert _eval(qtbot, view, "document.querySelector('#wait-back button').textContent") == "Отвори"


def test_the_page_buttons_name_their_order(qtbot):
    view, bridge = _page(qtbot)
    opened, reopened = [], []
    bridge.openOrderRequested.connect(opened.append)
    bridge.reopenOrderRequested.connect(reopened.append)
    overview = _overview(1, skipped=1)
    overview["last"] = {"order": "#2999", "courier": "DPD", "items": 2}
    bridge.set_waiting(waiting_payload(overview))
    _until_js(qtbot, view, "document.querySelectorAll('#waiting button:not([hidden])').length === 2")

    view.page().runJavaScript("document.querySelectorAll('#waiting button:not([hidden])').forEach(b => b.click())")

    qtbot.waitUntil(lambda: bool(opened and reopened))
    assert (opened, reopened) == (["#3000"], ["#2999"])


def test_an_open_order_takes_the_waiting_screen_down(qtbot):
    view, bridge = _page(qtbot)
    bridge.set_waiting(waiting_payload(_overview(1)))
    _until_js(qtbot, view, "document.getElementById('waiting').hidden === false")

    bridge.set_waiting({})

    _until_js(qtbot, view, "document.getElementById('waiting').hidden === true")


def test_a_double_click_on_open_cannot_answer_a_restored_extra(window):
    widget = window.packer_mode_widget
    window.on_scanner_input("#1001")
    window.on_scanner_input("ZZZ")  # not in this order
    window.on_scanner_input("AAA")
    window.switch_to_session_view()  # leaves it half packed
    removed, kept = [], []
    widget.extra_removed.connect(removed.append)
    widget.extra_confirmed.connect(kept.append)

    widget.bridge.openWaiting("#1001")
    widget.bridge.keepExtra("zzz")
    widget.bridge.removeExtra("zzz")

    assert (kept, removed) == ([], [])


def test_last_packed_is_the_newest_by_time_not_by_position(load):
    logic = load()
    _pack(logic, "#1004", "EEE")
    _pack(logic, "#1002", "CCC")
    first, second = logic.completed_orders_metadata
    first["completed_at"] = "2026-01-01T10:00:00+00:00"
    second["completed_at"] = "2026-01-01T11:00:00+00:00"
    logic.completed_orders_metadata = [second, first]  # as a restored reopening leaves it

    assert logic.waiting_overview()["last"]["order"] == "#1002"
