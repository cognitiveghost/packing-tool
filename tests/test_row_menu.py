"""Right-click on the app document's rows (design 2026-12-30 number 5)."""

from datetime import date

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QGuiApplication
from test_app_sessions_page import _eval, _js, _settle, _until_js
from test_app_sessions_page import entry as session_entry


def _labels(menu):
    heading, *actions = menu.actions()
    return (
        heading.defaultWidget().text(),
        [(a.text(), a.isEnabled()) for a in actions if not a.isSeparator()],
    )


def _choose(menu, text):
    next(a for a in menu.actions() if a.text() == text).trigger()


@pytest.fixture
def listed(main_window_with_list, monkeypatch):
    window = main_window_with_list
    toasts = []
    monkeypatch.setattr(window, "_toast", lambda message, role="success": toasts.append(message))
    window.toasts = toasts
    return window


def _orders(window):
    groups = window.session_tabs.bridge.packing["groups"]
    return [order["number"] for group in groups for order in group["orders"]]


def test_an_order_offers_opening_its_courier_and_its_number(listed):
    menu = listed.row_menus.build("order", "#10429")
    assert _labels(menu) == (
        "#10429",
        [("Open in packing", True), ("Show only DHL", True), ("Copy order number", True)],
    )
    QGuiApplication.clipboard().setMimeData(QMimeData())
    _choose(menu, "Copy order number")
    assert QGuiApplication.clipboard().text() == "#10429"


def test_a_row_that_is_gone_has_no_menu(listed):
    for kind in ("order", "work", "session", "nonsense"):
        assert listed.row_menus.build(kind, "no such row") is None


def test_open_in_packing_opens_that_order(listed):
    _choose(listed.row_menus.build("order", "#10430"), "Open in packing")
    assert listed.logic.current_order_number == "#10430"
    assert listed.stacked_widget.currentWidget() is listed.packer_mode_widget


def test_nothing_opens_over_another_open_order(listed):
    listed.logic.start_order_packing("#10429")
    menu = listed.row_menus.build("order", "#10430")
    assert _labels(menu)[1][0] == ("Open in packing", False)
    listed._open_listed_order("#10430")
    assert listed.logic.current_order_number == "#10429"


def test_show_only_a_courier_then_clear_or_search(listed):
    listed.logic.orders_data["#10430"]["items"][0]["Courier"] = "Speedy"
    listed._push_pages()
    listed.search_input.setText("widget")
    _choose(listed.row_menus.build("order", "#10430"), "Show only Speedy")
    bridge = listed.session_tabs.bridge
    assert _orders(listed) == ["#10430"]
    assert bridge.packing["courier"] == "Speedy" and listed.search_input.text() == ""
    listed._push_pages()  # a scan's push keeps it
    assert _orders(listed) == ["#10430"]

    bridge.clearFilter()
    assert _orders(listed) == ["#10429", "#10430"] and bridge.packing["courier"] == ""

    listed._show_courier("Speedy")
    listed.search_input.setText("10429")
    assert _orders(listed) == ["#10429"] and bridge.packing["courier"] == ""


def test_the_courier_filter_belongs_to_one_list(listed):
    listed._show_courier("Speedy")
    listed._courier_filter = (object(), "Speedy")  # another list's
    listed._push_pages()
    assert _orders(listed) == ["#10429", "#10430"]


def test_a_packed_order_can_be_reopened_from_the_list(listed, monkeypatch):
    import gui.main_window as mw

    listed.logic.start_order_packing("#10429")
    listed.logic.process_sku_scan("TS-4409-B")
    listed.logic.clear_current_order()
    listed._push_pages()
    monkeypatch.setattr(mw.ConfirmDialog, "ask", lambda *a, **k: True)
    monkeypatch.setattr(listed, "_take_out_of_session_info", lambda logic, numbers: True)

    menu = listed.row_menus.build("order", "#10429")
    assert _labels(menu)[1][0] == ("Reopen order", True)
    _choose(menu, "Reopen order")

    assert "#10429" not in listed.logic.session_packing_state["completed_orders"]
    assert listed.toasts == ["Order #10429 reopened. Scan it to pack it again."]


def test_a_reopen_that_fails_from_the_list_is_told_in_a_message(listed, monkeypatch):
    import gui.main_window as mw

    listed.logic.start_order_packing("#10429")
    listed.logic.process_sku_scan("TS-4409-B")
    listed.logic.clear_current_order()
    listed._push_pages()
    said = []
    monkeypatch.setattr(mw.messages, "notice", lambda *a: said.append(a[1:]))
    monkeypatch.setattr(mw.ConfirmDialog, "ask", lambda *a, **k: False)
    listed._reopen_listed_order("#10429")
    assert said == []  # declined

    monkeypatch.setattr(mw.ConfirmDialog, "ask", lambda *a, **k: True)
    monkeypatch.setattr(listed, "_take_out_of_session_info", lambda logic, numbers: False)
    listed._reopen_listed_order("#10429")
    assert said == [
        ("Reopen order", "Order #10429 was not reopened. The server did not answer.")
    ]
    assert listed.toasts == []


def test_a_work_row_offers_its_button_and_the_list_name(listed):
    bridge = listed.session_tabs.bridge
    row = {"key": "A|1|L", "list": "A&B_wave", "action": "Start", "enabled": False}
    bridge.set_work({"groups": [{"rows": [row]}]})
    menu = listed.row_menus.build("work", "A|1|L")
    assert _labels(menu) == ("A&B_wave", [("Start", False), ("Copy list name", True)])
    _choose(menu, "Copy list name")
    assert QGuiApplication.clipboard().text() == "A&B_wave"

    asked = []
    bridge.set_work({"groups": [{"rows": [{**row, "enabled": True}]}]})
    bridge.workActionRequested.connect(asked.append)
    _choose(listed.row_menus.build("work", "A|1|L"), "Start")
    assert asked == ["A|1|L"]

    bridge.set_work({"groups": [{"rows": [{**row, "action": ""}]}]})
    assert _labels(listed.row_menus.build("work", "A|1|L"))[1] == [("Copy list name", True)]


def test_a_session_row_offers_its_action_and_details_once(listed):
    bridge = listed.session_tabs.bridge
    row = {"key": "k", "list": "L", "action": "resume", "actionLabel": "Resume session",
           "enabled": True, "canDetails": True}
    bridge.set_sessions({"rows": [row]})
    menu = listed.row_menus.build("session", "k")
    assert _labels(menu)[1] == [("Resume session", True), ("View details", True)]
    acted, opened = [], []
    bridge.sessionActionRequested.connect(acted.append)
    bridge.sessionDetailsRequested.connect(opened.append)
    _choose(menu, "Resume session")
    _choose(listed.row_menus.build("session", "k"), "View details")
    assert acted == ["k"] and opened == ["k"]

    bridge.set_sessions({"rows": [{**row, "action": "details", "actionLabel": "View details"}]})
    assert _labels(listed.row_menus.build("session", "k"))[1] == [("View details", True)]

    bridge.set_sessions({"rows": [{**row, "actionLabel": "", "canDetails": False}]})
    assert listed.row_menus.build("session", "k") is None


# --- the page -------------------------------------------------------------------


@pytest.fixture
def page(main_window_with_list, qtbot):
    window = main_window_with_list
    window.show()
    qtbot.addWidget(window)
    view, bridge = window.session_tabs.view, window.session_tabs.bridge
    bridge.rowMenuRequested.disconnect()  # no menu on screen in a test
    _settle(qtbot, bridge)
    _until_js(qtbot, view, "!!document.querySelector('.app-order')")
    return view, bridge


def _right_click(qtbot, view, selector, x=40, y=50):
    return _eval(
        qtbot, view,
        f"!document.querySelector({selector!r}).dispatchEvent(new MouseEvent('contextmenu',"
        f" {{bubbles: true, cancelable: true, clientX: {x}, clientY: {y}}}))",
    )


def test_the_page_asks_for_the_menu_of_the_row_clicked(page, qtbot):
    view, bridge = page
    asked = []
    bridge.rowMenuRequested.connect(lambda *args: asked.append(args))

    assert _right_click(qtbot, view, ".app-order") is True  # the browser's menu is not
    qtbot.waitUntil(lambda: asked == [("order", "#10429", 40, 50)])
    assert _right_click(qtbot, view, "#head-title") is False

    # The Menu key has no pointer: the menu goes under the row.
    _right_click(qtbot, view, ".app-order", 0, 0)
    qtbot.waitUntil(lambda: len(asked) == 2)
    assert asked[1][2] > 0 and asked[1][3] > 0


def test_ctrl_c_on_a_focused_order_copies_its_number(page, qtbot):
    view, bridge = page
    copied = []
    bridge.copyRequested.connect(copied.append)
    _js(qtbot, view, "document.querySelector('.app-order').focus();"
        " document.activeElement.dispatchEvent(new KeyboardEvent('keydown',"
        " {code: 'KeyC', key: 'ц', ctrlKey: true, bubbles: true}))")
    qtbot.waitUntil(lambda: copied == ["#10429"])


def test_session_rows_have_a_menu_too(page, qtbot, main_window_with_list, qapp):
    view, bridge = page
    main_window_with_list.sessions.wait()  # its own read must not land afterwards
    qapp.processEvents()
    asked = []
    bridge.rowMenuRequested.connect(lambda *args: asked.append(args[:2]))
    main_window_with_list.sessions.show_entries([session_entry(f"{date.today().isoformat()}_2", "completed")])
    _settle(qtbot, bridge)
    _until_js(qtbot, view, "!!document.querySelector('[data-session]')")
    _right_click(qtbot, view, "[data-session]")
    qtbot.waitUntil(lambda: bool(asked))
    assert asked[0][0] == "session" and date.today().isoformat() in asked[0][1]


def test_the_courier_line_names_the_courier(page, qtbot, main_window_with_list):
    view, bridge = page
    main_window_with_list._show_courier("DHL")
    _settle(qtbot, bridge)
    _until_js(qtbot, view, "!document.getElementById('filter-line').hidden && "
              "document.getElementById('filter-text').textContent === '2 of 2 orders go with DHL'")


# --- a scanner and an open menu -------------------------------------------------


def _open_menu(window, qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(window.row_menus, "_open_order", opened.append)
    menu = window.row_menus.build("order", "#10429")
    menu.popup(window.mapToGlobal(window.rect().center()))
    menu.setActiveAction(menu.actions()[1])  # the mouse rests on "Open in packing"
    return menu, opened


def test_a_scan_into_an_open_menu_closes_it_and_chooses_nothing(listed, qtbot, monkeypatch):
    menu, opened = _open_menu(listed, qtbot, monkeypatch)
    qtbot.keyClicks(menu, "10430")
    qtbot.keyClick(menu, Qt.Key_Return)
    assert opened == [] and not menu.isVisible()


def test_enter_alone_still_chooses(listed, qtbot, monkeypatch):
    menu, opened = _open_menu(listed, qtbot, monkeypatch)
    qtbot.keyClick(menu, Qt.Key_Return)
    assert opened == ["#10429"]


def test_ctrl_c_in_the_open_menu_copies_the_number(listed, qtbot, monkeypatch):
    menu, opened = _open_menu(listed, qtbot, monkeypatch)
    QGuiApplication.clipboard().setMimeData(QMimeData())
    qtbot.keyClick(menu, Qt.Key_C, Qt.ControlModifier)
    assert QGuiApplication.clipboard().text() == "#10429"
    assert opened == [] and not menu.isVisible()


def test_a_list_taken_over_while_the_page_paints_stays_out_of_packer_mode(listed, monkeypatch):
    import gui.main_window as mw

    held = []
    listed.show()
    monkeypatch.setattr(mw, "when_painted", lambda bridge, then: held.append(then))
    listed.switch_to_packer_mode()
    assert held
    listed.logic = None
    held[0]()
    assert listed.stacked_widget.currentWidget() is listed.session_widget
    assert listed.session_tabs.bridge.covered is False
