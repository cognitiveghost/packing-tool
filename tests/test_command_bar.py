"""The 48px bar above the pages (design numbers 3 and 4).

Visibility is read with isHidden(): the bar is never shown in most of these
tests, so isVisible() is False for everything.
"""

import pytest
from PySide6.QtCore import Qt

from gui.command_bar import PAGES, ROLE_COLOUR, ROLE_NAME, CommandBar
from shared import theme as shared_theme
from shared.components.bar import BAR_HEIGHT, ITEM_HEIGHT
from shared.theme import current_theme_name, current_tokens, set_current


@pytest.fixture
def bar(qapp):
    widget = CommandBar()
    for client_id, name, colour in (("A", "Acme", "#2C7BE5"), ("B", "Nordic", "")):
        widget.client_combo.addItem(f"{name} ({client_id})", client_id)
        row = widget.client_combo.count() - 1
        widget.client_combo.setItemData(row, name, ROLE_NAME)
        widget.client_combo.setItemData(row, colour or None, ROLE_COLOUR)
    widget.client_combo.setCurrentIndex(0)
    widget.set_client_chosen(True)
    yield widget
    widget.deleteLater()


def _row(key, name, count="2 orders"):
    return {"key": key, "list": name, "count": count}


def _primaries(bar):
    buttons = (bar.start_packing_button, bar.end_session_button)
    return [b.text() for b in buttons if not b.isHidden() and b.property("role") == "primary"]


def test_the_bar_and_its_controls_are_the_shared_heights(bar):
    assert bar.height() == BAR_HEIGHT == 48
    for control in (bar.client_combo, bar.list_button, bar.filter_input,
                    bar.start_packing_button, bar.end_session_button):
        assert control.height() == ITEM_HEIGHT, control


def test_to_pack_covers_all_clients(bar):
    assert bar.client_combo.shown_text() == "All clients"
    assert bar.list_button.isHidden() and bar.path_separator.isHidden()
    assert bar.filter_input.placeholderText() == "Find a list"
    assert bar.start_packing_button.isHidden() and bar.end_session_button.isHidden()


def test_a_filtered_to_pack_and_sessions_name_the_client(bar):
    bar.set_filter_client("A")
    assert bar.client_combo.shown_text() == "Acme"
    bar.set_filter_client("")
    bar.set_page("browser")
    assert bar.client_combo.shown_text() == "Acme"
    assert bar.filter_input.isHidden()


def test_an_open_list_is_client_then_list_with_one_primary(bar):
    bar.set_session("2026-09-01_1042", "Morning_wave")
    assert bar.client_combo.shown_text() == "Acme"
    assert bar.list_button.text() == "Morning_wave"
    assert "2026-09-01_1042" in bar.list_button.toolTip()
    assert bar.filter_input.placeholderText() == "Filter orders"
    assert _primaries(bar) == ["Start packing"]
    assert bar.end_session_button.property("role") == "ghost"
    assert bar.end_session_button.toolTip() == "End the current packing session  Ctrl+E"


def test_with_every_order_packed_end_session_is_the_only_filled_button(bar):
    bar.set_session("2026-09-01_1042", "L")
    bar.set_complete(True)
    assert _primaries(bar) == ["End session"]
    assert bar.start_packing_button.toolTip() == "Every order is packed. Open packing to reopen one."
    bar.set_complete(False)
    assert _primaries(bar) == ["Start packing"]


@pytest.mark.parametrize("page", PAGES)
def test_toggle_client_and_overflow_are_on_every_page(bar, page):
    bar.set_page(page)
    for widget in (bar.sidebar_button, bar.client_combo, bar.overflow_button):
        assert not widget.isHidden()


def test_an_unreachable_server_disables_end_and_says_why(bar):
    bar.set_session("2026-09-01_1042", "L")
    bar.set_server_reachable(False)
    assert not bar.end_session_button.isEnabled()
    assert bar.end_session_button.toolTip() == "End session · server unreachable"
    bar.set_server_reachable(True)
    assert bar.end_session_button.isEnabled()


def test_opening_or_ending_a_list_empties_the_search(bar):
    bar.filter_input.setText("wave")
    bar.set_session("S", "L")
    assert bar.filter_input.text() == ""
    bar.filter_input.setText("#1001")
    bar.set_session(None)
    assert bar.filter_input.text() == ""


def test_enter_and_esc_in_the_search_field(bar, qtbot):
    bar.filter_input.setText("wave")
    qtbot.keyClick(bar.filter_input, Qt.Key_Return)
    assert bar.filter_input.text() == "wave"
    qtbot.keyClick(bar.filter_input, Qt.Key_Escape)
    assert bar.filter_input.text() == ""


def test_the_client_rows_count_lists_and_offer_all(bar):
    bar.set_lists({"A": [_row("A|1", "x"), _row("A|2", "y")]})
    rows = bar.client_rows()
    assert [(r.key, r.name, r.right, r.ticked) for r in rows] == [
        ("", "All clients", "2 lists", True),
        ("A", "Acme", "2 lists", False),
        ("B", "Nordic", "none", False),
    ]
    assert rows[1].colour == "#2C7BE5"
    bar.set_page("browser")
    assert [(r.key, r.ticked) for r in bar.client_rows()] == [("A", True), ("B", False)]


def test_no_counts_before_the_lists_are_read(bar):
    bar.set_lists(None)
    assert [r.right for r in bar.client_rows()] == ["", "", ""]


def test_the_list_rows_are_the_open_one_then_the_clients_others(bar):
    bar.set_lists({"A": [_row("A|S|Morning_wave", "Morning_wave"), _row("A|2|DHL", "DHL")]})
    bar.set_session("S", "Morning_wave")
    assert [(r.key, r.name, r.ticked) for r in bar.list_rows()] == [
        ("", "Morning_wave", True), ("A|2|DHL", "DHL", False),
    ]


def test_picking_from_the_drop_down_tells_and_does_not_switch(bar, qtbot):
    bar.show()
    bar.open_clients()
    popup = bar.client_popup
    qtbot.keyClicks(popup.filter_edit, "nor")
    with qtbot.waitSignal(bar.clientPicked, timeout=500) as picked:
        qtbot.keyClick(popup.filter_edit, Qt.Key_Return)
    assert picked.args == ["B"]
    assert bar.client_combo.currentData() == "A"
    assert popup.isHidden()


def test_arrows_and_the_wheel_cannot_switch_the_client(bar, qtbot):
    bar.show()
    qtbot.keyClick(bar.client_combo, Qt.Key_Down)
    assert bar.client_combo.currentData() == "A"
    bar.client_popup.close()


def test_the_sidebar_button_emits_and_names_what_it_will_do(bar, qtbot):
    assert bar.sidebar_button.toolTip() == "Collapse sidebar"
    with qtbot.waitSignal(bar.sidebarToggled, timeout=500):
        bar.sidebar_button.click()
    bar.set_sidebar_expanded(False)
    assert bar.sidebar_button.toolTip() == "Expand sidebar"


def test_an_unknown_page_fails_loudly(bar):
    with pytest.raises(KeyError):
        bar.set_page("stats")


def test_the_bar_repaints_on_a_theme_switch(bar):
    before = current_theme_name()
    set_current("dark" if before == "light" else "light")
    try:
        assert f"background-color: {current_tokens().surface_sunken}" in bar.styleSheet()
    finally:
        shared_theme._current = before


def test_a_same_named_list_of_another_session_stays_in_the_drop_down(qapp):
    bar = CommandBar()
    bar.client_combo.addItem("Acme", "ACME")
    bar.client_combo.setCurrentIndex(0)
    bar.set_lists({"ACME": [
        {"key": "ACME|s1|DHL_Orders", "list": "DHL_Orders · s1", "count": "3"},
        {"key": "ACME|s2|DHL_Orders", "list": "DHL_Orders · s2", "count": "4"},
    ]})
    bar.set_session("s1", "DHL_Orders")
    assert [row.key for row in bar.list_rows()] == ["", "ACME|s2|DHL_Orders"]
    bar.deleteLater()
