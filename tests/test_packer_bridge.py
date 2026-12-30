"""The bridge and the page, driven through a real Chromium (ADR 0001).

CI runs the suite on windows-latest, where QtWebEngine needs no extra runtime
packages. Never mark these skip -- a bridge nobody can run is a bridge nobody
guards.
"""

import json
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from pytestqt.exceptions import TimeoutError as QtBotTimeoutError

from gui.packer_bridge import (
    PAGE,
    banner_payload,
    item_rows,
    mount_packer_page,
    unknown_rows,
)
from gui.theme import apply_theme
from shared.theme import THEME_DARK, THEME_LIGHT
from shared.web_page import THEME_MARKER, PageBridge

ITEMS_FOR_PAGE = [{"SKU": "TS-4409-B", "Product_Name": "Wireless Mouse", "Quantity": 3}]


def _eval(qtbot, view, expr, timeout=5000):
    # This PySide6/QtWebEngine build's runJavaScript cannot marshal a JS array
    # back to Python (it silently comes back as ''), even though scalars and
    # JSON.stringify's own string result round-trip fine. Route every result
    # through JSON so array- and object-returning expressions work too.
    box = []
    view.page().runJavaScript(f"JSON.stringify({expr})", 0, box.append)
    qtbot.waitUntil(lambda: bool(box), timeout=timeout)
    return json.loads(box[0])


def _until_js(qtbot, view, expr, timeout_s=20):
    # A cold Chromium spin-up under CI load can outlast one round trip; keep
    # retrying against this function's own deadline.
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        remaining = max(int((deadline - time.monotonic()) * 1000), 50)
        try:
            if _eval(qtbot, view, expr, timeout=min(remaining, 5000)) is True:
                return
        except QtBotTimeoutError:
            continue
        qtbot.wait(50)
    pytest.fail(f"never became true in the page: {expr}")


@pytest.fixture
def page(qtbot):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_packer_page(view)
    view.resize(1366, 700)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    return view, bridge


def test_the_page_carries_the_theme_marker_exactly_once():
    assert PAGE.read_text(encoding="utf-8").count(THEME_MARKER) == 1


def test_the_first_paint_is_already_themed(page, qtbot):
    view, _ = page
    assert _eval(qtbot, view, "document.getElementById('theme-vars').textContent") != ""


def test_a_theme_switch_repaints_without_a_reload(page, qtbot, qapp):
    view, _ = page

    def css():
        return _eval(qtbot, view, "document.getElementById('theme-vars').textContent")

    before = css()
    assert "--surface" in before
    apply_theme(qapp, THEME_LIGHT)
    try:
        qtbot.waitUntil(lambda: css() != before, timeout=10000)
    finally:
        apply_theme(qapp, THEME_DARK)


def test_the_view_never_takes_keyboard_focus(page, qtbot):
    view, _ = page
    assert view.focusPolicy() == Qt.FocusPolicy.NoFocus

    # The proxy is the widget that actually takes a click, and it is created
    # lazily -- so require it here rather than tolerating None, which is the one
    # case mount_packer_page's loadFinished re-assertion exists to cover.
    # It is denied when the load finishes, which can be a moment after the
    # bridge reports ready.
    qtbot.waitUntil(
        lambda: view.focusProxy() is not None
        and view.focusProxy().focusPolicy() == Qt.FocusPolicy.NoFocus,
        timeout=5000,
    )


def test_a_notification_reaches_the_band_with_its_role(page, qtbot):
    view, bridge = page
    bridge.set_feedback("ITEM OK", "success", "TS-4409-B")
    _until_js(
        qtbot,
        view,
        "document.getElementById('feedback-text').textContent === 'ITEM OK'",
    )
    assert _eval(qtbot, view, "document.getElementById('feedback').className") == (
        "feedback feedback--success"
    )
    assert (
        _eval(qtbot, view, "document.getElementById('feedback-raw').textContent")
        == "TS-4409-B"
    )


def test_a_cleared_notification_leaves_the_band_neutral(page, qtbot):
    view, bridge = page
    bridge.set_feedback("ITEM OK", "success", "X")
    _until_js(
        qtbot, view, "document.getElementById('feedback').className.includes('success')"
    )
    bridge.set_feedback("", "", "X")
    _until_js(
        qtbot, view, "document.getElementById('feedback').className === 'feedback'"
    )


def test_a_flash_marks_the_document_column_and_clears_itself(page, qtbot):
    view, bridge = page
    bridge.flash("danger")
    _until_js(
        qtbot,
        view,
        "document.getElementById('doc-main').dataset.flash === 'danger'",
    )
    _until_js(
        qtbot,
        view,
        "document.getElementById('doc-main').dataset.flash === undefined",
    )


ITEMS = [
    {"SKU": "TS-4409-B", "Product_Name": "Wireless Mouse", "Quantity": 3},
    {"SKU": "BX-3311-A", "Product_Name": "Laptop Stand", "Quantity": 8},
]
STATE = [
    {
        "original_sku": "TS-4409-B",
        "normalized_sku": "TS4409B",
        "required": 3,
        "packed": 3,
        "row": 0,
    },
    {
        "original_sku": "BX-3311-A",
        "normalized_sku": "BX3311A",
        "required": 8,
        "packed": 1,
        "row": 1,
    },
]


def test_the_list_draws_one_row_per_item_with_its_state(page, qtbot):

    view, bridge = page
    bridge.set_items(item_rows(ITEMS, STATE, {}))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 2")
    assert _eval(
        qtbot, view, "document.querySelectorAll('.sku-row')[0].className"
    ).split() == ["sku-row", "sku-row--complete"]
    assert _eval(
        qtbot, view, "document.querySelectorAll('.sku-row')[1].className"
    ).split() == ["sku-row", "sku-row--partial"]


def test_a_row_shows_product_sku_and_the_packed_count(page, qtbot):

    view, bridge = page
    bridge.set_items(item_rows(ITEMS, STATE, {}))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 2")
    assert (
        _eval(
            qtbot,
            view,
            "document.querySelector('.sku-row__product').textContent",
        )
        == "Wireless Mouse"
    )
    assert (
        _eval(qtbot, view, "document.querySelector('.sku-row__sku').textContent")
        == "TS-4409-B"
    )
    assert _eval(qtbot, view, "document.querySelector('.sku-row__num').textContent") == "3"
    assert _eval(qtbot, view, "document.querySelector('.sku-row__of').textContent") == "/ 3"


def test_only_a_finished_line_says_done(page, qtbot):
    view, bridge = page
    bridge.set_items(item_rows(ITEMS, STATE, {}))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 2")
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('.sku-row__done')).map(c => c.textContent)",
    ) == ["done"]  # the other line has its confirm button there


def test_the_row_a_scan_landed_on_is_tinted(page, qtbot):

    view, bridge = page
    rows = item_rows(ITEMS, STATE, {})
    rows[1]["just_changed"] = True
    bridge.set_items(rows)
    _until_js(
        qtbot,
        view,
        "document.querySelectorAll('.sku-row--just-changed').length === 1",
    )


def test_an_empty_list_hides_the_section(page, qtbot):
    view, bridge = page
    bridge.set_items([])
    _until_js(qtbot, view, "document.getElementById('list-scroll').hidden === true")


def test_display_order_then_a_scan_updates_only_that_row(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE, metadata={"shipping_provider": "DPD"})
    widget.update_item_row(1, 2, False)

    rows = widget.bridge.items
    assert [(r["packed"], r["state"]) for r in rows] == [
        (3, "complete"),
        (2, "partial"),
    ]
    assert [r["just_changed"] for r in rows] == [False, True]
    assert widget.bridge.banner["chips"] == ["DPD"]


def test_a_confirm_click_sends_the_row_s_sku_as_a_manual_confirm(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    manual, scanned = [], []
    widget.manual_confirm_requested.connect(lambda sku, _row: manual.append(sku))
    widget.barcode_scanned.connect(scanned.append)
    widget.bridge.confirmItem(1)
    assert (manual, scanned) == (["BX-3311-A"], [])  # a click is not a scan (AUDIT-02-9)


def test_an_undo_click_asks_nothing_and_reaches_the_cancel_signal(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    seen = []
    widget.cancel_item_requested.connect(seen.append)
    widget.bridge.undoItem(1)
    assert seen == [1]


def test_a_force_click_opens_the_question_and_forces_only_on_yes(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    seen = []
    widget.force_confirm_requested.connect(seen.append)

    widget.bridge.forceItem(1)
    assert seen == []
    widget.bridge.answerQuestion(False)
    assert seen == []

    widget.bridge.forceItem(1)
    widget.bridge.answerQuestion(True)
    assert seen == [1]


def test_a_force_click_on_a_row_that_cannot_be_forced_asks_nothing(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    row = next(r["row"] for r in widget.bridge.items if not r["force"])

    widget.bridge.forceItem(row)

    assert widget.bridge.question == {}
    assert widget.scanner_input.isEnabled()


def test_a_new_order_closes_the_question_about_the_last_one(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    widget.bridge.forceItem(1)
    assert widget.bridge.question

    widget.display_order(ITEMS, STATE)

    assert widget.bridge.question == {}
    assert widget.scanner_input.isEnabled()


def test_a_map_click_carries_the_original_sku(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    seen = []
    widget.map_sku_requested.connect(seen.append)
    widget.bridge.mapSku("BX-3311-A")
    assert seen == ["BX-3311-A"]


def test_clicking_a_line_selects_it_and_its_actions_call_their_slots(page, qtbot):
    view, bridge = page
    picked, undone = [], []
    bridge.selectRequested.connect(picked.append)
    bridge.undoRequested.connect(undone.append)
    bridge.set_items([_row()])
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 1")
    view.page().runJavaScript("document.querySelector('.sku-row').click()")
    qtbot.waitUntil(lambda: picked == [0], timeout=5000)
    bridge.set_items([_row(selected=True)])
    _until_js(qtbot, view, "document.querySelector('#picked [data-action=\\'undo\\']') !== null")
    view.page().runJavaScript("document.querySelector('#picked [data-action=\\'undo\\']').click()")
    qtbot.waitUntil(lambda: undone == [0], timeout=5000)


def test_the_strip_names_the_order(page, qtbot):
    view, bridge = page
    bridge.set_banner({"order": "#1001", "chips": ["DPD"]})
    _until_js(qtbot, view, "document.getElementById('banner-number').textContent === '#1001'")
    assert _eval(qtbot, view, "getComputedStyle(document.getElementById('strip')).display") != "none"
    bridge.set_banner({})
    _until_js(qtbot, view, "getComputedStyle(document.getElementById('strip')).display === 'none'")


def test_the_bars_view_button_opens_and_closes_the_menu(page, qtbot):
    view, bridge = page
    toggled = []
    bridge.menuToggled.connect(toggled.append)
    hidden = "document.getElementById('view-menu').hidden"
    bridge.toggleViewMenu.emit()
    _until_js(qtbot, view, f"{hidden} === false")
    bridge.toggleViewMenu.emit()
    _until_js(qtbot, view, f"{hidden} === true")
    qtbot.waitUntil(lambda: toggled == [True, False], timeout=5000)


def test_no_orders_yet_says_so(page, qtbot):
    view, bridge = page
    bridge.set_history([])
    _until_js(
        qtbot, view,
        "document.getElementById('history-rows').textContent.trim() === 'No orders yet'",
    )


def test_history_lists_newest_first_with_a_status_chip(page, qtbot):
    view, bridge = page
    bridge.set_history(
        [
            {"order": "10429", "status": "complete"},
            {"order": "10428", "status": "skipped"},
        ]
    )
    _until_js(qtbot, view, "document.querySelectorAll('.history-row').length === 2")
    assert _eval(
        qtbot,
        view,
        "Array.from(document.querySelectorAll('.history-row__order'))"
        ".map(e => e.textContent)",
    ) == ["#10429", "#10428"]
    assert (
        _eval(
            qtbot,
            view,
            "document.querySelectorAll('.history-row__status')[1].textContent",
        )
        == "skipped"
    )


def test_the_widget_pushes_orders_and_item_numbers_together(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    widget.update_session_progress(8, 13)
    assert widget.orders_label.text() == "8 of 13 orders"
    assert widget.orders_label.toolTip() == "4 of 11 items"


def test_a_skipped_order_is_marked_as_such_in_history(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.add_order_to_history("10428")
    widget.add_order_to_history("10429", "[SKIPPED]")
    assert widget.bridge.history == [
        {"order": "10429", "status": "skipped"},
        {"order": "10428", "status": "complete"},
    ]


def test_extras_appear_in_the_list_with_keep_and_remove(page, qtbot):
    view, bridge = page
    bridge.set_extras(
        [{"sku": "BX-9910-Z", "count": 1}, {"sku": "TS-1200-A", "count": 2}]
    )
    _until_js(qtbot, view, "document.querySelectorAll('.extras-row').length === 2")
    assert _eval(qtbot, view, "document.getElementById('extras').hidden") is False
    assert _eval(
        qtbot,
        view,
        "Array.from(document.querySelectorAll('.extras-row .sku-row__qty'))"
        ".map(e => e.textContent)",
    ) == ["× 1", "× 2"]
    assert _eval(
        qtbot,
        view,
        "Array.from(document.querySelectorAll('.extras-row .btn'))"
        ".map(b => b.textContent)",
    ) == ["Keep", "Remove", "Keep", "Remove"]


def test_no_extras_hides_the_section(page, qtbot):
    view, bridge = page
    bridge.set_extras([{"sku": "X", "count": 1}])
    _until_js(qtbot, view, "document.getElementById('extras').hidden === false")
    bridge.set_extras([])
    _until_js(qtbot, view, "document.getElementById('extras').hidden === true")


def test_keep_and_remove_carry_the_normalised_sku(page, qtbot):
    view, bridge = page
    kept, removed = [], []
    bridge.keepExtraRequested.connect(kept.append)
    bridge.removeExtraRequested.connect(removed.append)
    bridge.set_extras([{"sku": "BX9910Z", "count": 1}])
    _until_js(qtbot, view, "document.querySelectorAll('.extras-row').length === 1")
    view.page().runJavaScript(
        "document.querySelector('[data-action=\"keep\"]').click()"
    )
    qtbot.waitUntil(lambda: kept == ["BX9910Z"], timeout=5000)
    view.page().runJavaScript(
        "document.querySelector('[data-action=\"remove\"]').click()"
    )
    qtbot.waitUntil(lambda: removed == ["BX9910Z"], timeout=5000)


def test_the_widget_turns_the_extras_dict_into_rows(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.show_extras_panel({"BX9910Z": 1, "TS1200A": 2})
    assert widget.bridge.extras == [
        {"sku": "BX9910Z", "label": "BX9910Z", "count": 1},
        {"sku": "TS1200A", "label": "TS1200A", "count": 2},
    ]


def test_an_extra_reads_as_the_packing_list_writes_its_sku(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(
        [{"SKU": "01-FACE-1005", "Product_Name": "Eterna+", "Quantity": 1, "Order_Number": "#1"}],
        [{"row": 0, "packed": 1, "required": 1}],
    )
    widget.show_extras_panel({"01face1005": 1})

    assert widget.bridge.extras == [{"sku": "01face1005", "label": "01-FACE-1005", "count": 1}]


def test_clearing_the_screen_returns_to_waiting_and_keeps_the_session(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.update_session_progress(8, 13)
    widget.add_order_to_history("10428")
    widget.display_order(ITEMS, STATE, metadata={"shipping_provider": "DPD"})
    widget.show_extras_panel({"X": 1})

    widget.clear_screen()

    assert widget.bridge.items == []
    assert widget.bridge.extras == []
    assert widget.bridge.banner == {"order": "", "chips": [], "fields": [], "repeat": False, "notes": ""}
    assert widget.bridge.feedback["text"] == "Scan an order barcode"
    assert widget.bridge.history == [{"order": "10428", "status": "complete"}]
    assert widget.orders_label.text() == "8 of 13 orders"


def test_clearing_the_screen_re_enables_the_scanner_and_disables_skip(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)
    widget.display_order(ITEMS, STATE)
    widget.scanner_input.setEnabled(False)
    widget.clear_screen()
    assert widget.scanner_input.isEnabled() is True
    assert widget.bridge.footer["skip"] is False


def test_the_waiting_document_shows_no_list_and_no_banner(page, qtbot):
    view, bridge = page
    bridge.set_items([])
    bridge.set_banner({"order": "", "chips": [], "notes": ""})
    _until_js(qtbot, view, "document.getElementById('list-scroll').hidden === true")
    assert _eval(qtbot, view, "document.getElementById('banner').hidden") is True


def test_a_repeat_only_banner_shows_the_warning_chip_and_no_notes(page, qtbot):
    view, bridge = page
    bridge.set_banner({"order": "10429", "chips": [], "repeat": True, "notes": ""})
    _until_js(qtbot, view, "document.getElementById('banner-repeat').hidden === false")
    assert _eval(qtbot, view, "document.getElementById('banner').hidden") is False
    assert _eval(qtbot, view, "document.getElementById('banner-repeat').textContent") == "Repeat"
    assert _eval(qtbot, view, "document.getElementById('banner-notes').hidden") is True


def test_the_document_draws_in_bulgarian_and_the_repeat_branch_is_the_same(qtbot):
    from main import APP_ROOT
    from shared import i18n

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_packer_page(view)
    view.resize(1366, 700)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    assert _eval(qtbot, view, "document.getElementById('list-empty').textContent") == (
        "Няма отворена поръчка"
    )
    # The Repeat decision is made on the English note; only the chip is translated.
    bridge.set_banner(banner_payload("#10429", {"system_note": "Repeat"}))
    _until_js(qtbot, view, "document.getElementById('banner-repeat').hidden === false")
    assert _eval(qtbot, view, "document.getElementById('banner-repeat').textContent") == (
        "Повтаряща се"
    )
    # A blocker mentions the word but is not a repeat; its note is shown as the data it is.
    bridge.set_banner(banner_payload("#10429", {"system_note": "Cannot fulfill: Repeat SKU short"}))
    _until_js(qtbot, view, "document.getElementById('banner-repeat').hidden === true")
    assert _eval(qtbot, view, "document.getElementById('banner-notes-text').textContent") == (
        "Cannot fulfill: Repeat SKU short"
    )


# The Qt -> web translation layer. Every other feedback test drives
# bridge.set_feedback(...) directly, i.e. post-translation, so a typo in the
# prefix strip or in the colour mapping would leave the band uncoloured on
# every scan with the suite still green.


def test_a_notification_role_loses_its_status_prefix_on_the_way_out(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)

    widget.show_notification("ITEM OK", "status_success")
    assert widget.bridge.feedback["role"] == "success"

    widget.show_notification("", "transparent")
    assert widget.bridge.feedback["role"] == ""


def test_flash_border_s_colour_words_reach_the_bridge_as_roles(qtbot):
    from gui.packer_mode_widget import PackerModeWidget

    widget = PackerModeWidget()
    qtbot.addWidget(widget)

    seen = []
    widget.bridge.scanFlashed.connect(seen.append)
    for color in ("green", "orange", "red"):
        widget.flash_scan(color)
    assert seen == ["success", "warning", "danger"]


def test_the_page_reads_the_session_end_payload(qtbot, page):
    view, bridge = page
    assert _eval(qtbot, view, "window.packerBridge.sessionEnd") == {}
    bridge.set_session_end(
        {"title": "Session complete", "body": "2 of 2 orders packed."}
    )
    _until_js(
        qtbot, view, "window.packerBridge.sessionEnd.title === 'Session complete'"
    )


def test_the_bridge_is_a_page_bridge_and_counts_its_changes(page):
    _view, bridge = page
    assert isinstance(bridge, PageBridge)
    before = bridge.revision
    bridge.set_items([])
    bridge.set_unsaved(True)
    assert bridge.revision == before + 2


def test_the_three_new_states_start_empty_and_round_trip(page):
    _view, bridge = page
    assert (bridge.unsaved, bridge.question, bridge.takeover) == (False, {}, {})
    bridge.set_unsaved(True)
    bridge.set_question({"row": 1, "sku": "A"})
    bridge.set_takeover({"holder": "PC-2", "list": "DHL"})
    assert bridge.unsaved is True
    assert bridge.question == {"row": 1, "sku": "A"}
    assert bridge.takeover == {"holder": "PC-2", "list": "DHL"}


def test_an_answer_reaches_python(page, qtbot):
    _view, bridge = page
    with qtbot.waitSignal(bridge.questionAnswered, timeout=1000) as caught:
        bridge.answerQuestion(True)
    assert caught.args == [True]


def test_a_reloaded_page_still_refuses_the_keyboard(page, qtbot):
    """mount_page loads the page again when its render process dies. The new
    document gets a new focus proxy, and it must refuse focus like the first."""
    view, _bridge = page
    with qtbot.waitSignal(view.page().loadFinished, timeout=20000):
        view.page().renderProcessTerminated.emit(
            QWebEnginePage.RenderProcessTerminationStatus.CrashedTerminationStatus, 1
        )
    qtbot.waitUntil(
        lambda: view.focusProxy() is not None
        and view.focusProxy().focusPolicy() == Qt.FocusPolicy.NoFocus,
        timeout=5000,
    )
    assert view.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_a_finished_session_replaces_the_document_with_its_panel(qtbot, page):
    view, bridge = page
    bridge.set_items(item_rows(ITEMS_FOR_PAGE, [], {}))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 1")
    bridge.set_session_end(
        {"title": "Session complete", "body": "2 of 2 orders packed."}
    )
    _until_js(
        qtbot,
        view,
        "document.getElementById('doc-main').classList.contains('doc-state')",
    )
    # The list is still in the DOM -- the bridge keeps filling it -- but the
    # panel has the column.
    assert (
        _eval(
            qtbot, view, "getComputedStyle(document.getElementById('list')).display"
        )
        == "none"
    )
    assert _eval(
        qtbot, view, "document.querySelector('.state-panel-title').textContent"
    ) == ("Session complete")
    assert _eval(
        qtbot, view, "document.querySelector('.state-panel-body').textContent"
    ) == ("2 of 2 orders packed.")


def test_clearing_the_session_end_gives_the_document_back(qtbot, page):
    view, bridge = page
    bridge.set_session_end({"title": "Session complete", "body": "done."})
    _until_js(
        qtbot,
        view,
        "document.getElementById('doc-main').classList.contains('doc-state')",
    )
    bridge.set_session_end({})
    _until_js(
        qtbot,
        view,
        "!document.getElementById('doc-main').classList.contains('doc-state')",
    )
    assert (
        _eval(
            qtbot,
            view,
            "getComputedStyle(document.querySelector('.state-panel')).display",
        )
        == "none"
    )


def test_the_panels_buttons_reach_python(qtbot, page):
    view, bridge = page
    bridge.set_session_end({"title": "Session complete", "body": "done."})
    _until_js(
        qtbot,
        view,
        "document.querySelectorAll('.state-panel-actions .btn').length === 2",
    )
    labels = _eval(
        qtbot,
        view,
        "Array.from(document.querySelectorAll('.state-panel-actions .btn'))"
        ".map(function (e) { return e.textContent; })",
    )
    assert labels == ["End session", "Exit packing"]
    with qtbot.waitSignal(bridge.endSessionRequested, timeout=5000):
        view.page().runJavaScript(
            "document.querySelector('[data-action=\"endSession\"]').click()"
        )
    with qtbot.waitSignal(bridge.exitPackingRequested, timeout=5000):
        view.page().runJavaScript(
            "document.querySelector('[data-action=\"exitPacking\"]').click()"
        )


def _row(**over):
    row = {
        "row": 0, "product": "Sunscreen SPF 50", "sku": "SPF-50", "required": 8, "packed": 3,
        "state": "partial", "just_changed": False, "confirm": True, "undo": True,
        "force": True, "force_slot": True, "map": True, "mapBarcode": False,
    }
    row.update(over)
    return row


def test_the_page_has_nothing_that_could_take_the_keyboard(page, qtbot):
    view, _bridge = page
    assert _eval(
        qtbot, view,
        "document.querySelectorAll('input, textarea, select, [contenteditable]').length",
    ) == 0


def test_the_page_reports_the_revision_it_painted(page, qtbot):
    _view, bridge = page
    bridge.set_items([_row()])
    qtbot.waitUntil(lambda: bridge.painted_revision >= bridge.revision, timeout=20000)


def test_the_kit_and_the_floor_sheet_are_loaded(page, qtbot):
    view, bridge = page
    bridge.set_items([_row(selected=True)])
    _until_js(qtbot, view, "document.querySelector('#picked .btn') !== null")
    style = "getComputedStyle(document.querySelector('#picked .btn')).%s"
    assert _eval(qtbot, view, style % "height") == "40px"  # floor.css compact
    assert _eval(qtbot, view, style % "alignItems") == "center"  # kit.css


def test_6a_waiting_shows_the_info_band_and_an_empty_list(page, qtbot):
    view, bridge = page
    bridge.set_feedback("Scan an order barcode", "info", "")
    _until_js(qtbot, view, "document.getElementById('feedback').className === 'feedback feedback--info'")
    assert _eval(qtbot, view, "document.getElementById('list-empty').hidden") is False
    assert _eval(qtbot, view, "document.getElementById('list-empty').textContent") == "No order open"
    assert _eval(qtbot, view, "document.getElementById('banner').hidden") is True
    assert _eval(qtbot, view, "document.getElementById('feedback-raw-box').hidden") is True


def test_6b_a_row_reads_sku_product_and_count(page, qtbot):
    view, bridge = page
    bridge.set_items([_row()])
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row').length === 1")
    cell = "document.querySelector('.sku-row %s').textContent"
    assert _eval(qtbot, view, cell % ".sku-row__sku") == "SPF-50"
    assert _eval(qtbot, view, cell % ".sku-row__product") == "Sunscreen SPF 50"
    assert _eval(qtbot, view, cell % ".sku-row__num") == "3"
    assert _eval(qtbot, view, cell % ".sku-row__of") == "/ 8"


def test_the_selected_line_offers_only_the_acts_that_apply(page, qtbot):
    view, bridge = page
    acts = ("Array.from(document.querySelectorAll('#picked .btn'))"
            ".map(b => [b.textContent, b.disabled])")
    bridge.set_items([_row(selected=True)])
    _until_js(qtbot, view, "document.querySelectorAll('#picked .btn').length === 3")
    assert _eval(qtbot, view, acts) == [["Force confirm", False], ["Undo", False], ["Map SKU", False]]
    # a small, mapped line at zero: no Force, no Map SKU, nothing to undo
    bridge.set_items([_row(selected=True, state="pending", required=2, packed=0, undo=False,
                           force=False, force_slot=False, map=False)])
    _until_js(qtbot, view, "document.querySelectorAll('#picked .btn').length === 1")
    assert _eval(qtbot, view, acts) == [["Undo", True]]


def test_6c_the_scanned_row_and_the_raw_scan(page, qtbot):
    view, bridge = page
    bridge.set_items([_row(just_changed=True)])
    bridge.set_feedback("Sunscreen — 3 of 8", "success", "SPF-50", item=True)
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--just-changed').length === 1")
    assert _eval(qtbot, view, "document.getElementById('feedback').className") == "feedback feedback--success"
    assert _eval(qtbot, view, "document.getElementById('feedback-raw-box').hidden") is False
    assert _eval(qtbot, view, "document.getElementById('feedback-raw').textContent") == "SPF-50"
    assert _eval(
        qtbot, view,
        "getComputedStyle(document.querySelector('.sku-row--just-changed')).borderLeftWidth",
    ) == "12px"


def test_the_flash_frame_is_ten_pixels_on_the_main_column(page, qtbot):
    view, _bridge = page
    assert _eval(
        qtbot, view, "document.getElementById('flash').parentElement.id"
    ) == "doc-main"
    assert _eval(
        qtbot, view, "getComputedStyle(document.getElementById('flash')).borderTopWidth"
    ) == "10px"


def test_6d_extras_sit_below_the_items_inside_the_list(page, qtbot):
    view, bridge = page
    bridge.set_items([_row()])
    bridge.set_extras([{"sku": "MSCBLK", "count": 2}])
    _until_js(qtbot, view, "document.querySelectorAll('.extras-row').length === 1")
    assert _eval(
        qtbot, view,
        "document.getElementById('sku-list').compareDocumentPosition("
        "document.getElementById('extras')) & Node.DOCUMENT_POSITION_FOLLOWING",
    ) != 0
    assert _eval(qtbot, view, "document.getElementById('list').contains(document.getElementById('extras'))") is True
    assert _eval(qtbot, view, "document.querySelector('.extras-row .badge').textContent") == "Extra"
    assert _eval(qtbot, view, "document.querySelector('.extras-row .sku-row__qty').textContent") == "× 2"


def test_6e_an_unmatched_scan_is_a_no_match_row_that_only_maps(page, qtbot):
    view, bridge = page
    bridge.set_items([_row()] + unknown_rows(["4006381333931"]))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--unknown').length === 1")
    row = "document.querySelector('.sku-row--unknown %s').textContent"
    assert _eval(qtbot, view, row % ".badge") == "No match"
    assert _eval(qtbot, view, row % ".sku-row__code") == "4006381333931"
    assert _eval(qtbot, view, row % ".sku-row__why") == "Not a SKU or barcode this client knows"
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('.sku-row--unknown .btn')).map(b => b.textContent)",
    ) == ["Map barcode…"]
    with qtbot.waitSignal(bridge.mapBarcodeRequested, timeout=5000) as caught:
        view.page().runJavaScript("document.querySelector('.sku-row--unknown .btn').click()")
    assert caught.args == ["4006381333931"]


def test_unmatched_scans_are_one_line_until_asked_for(page, qtbot):
    view, bridge = page
    bridge.set_items([_row()] + unknown_rows(["111", "222", "333"]))
    codes = (
        "Array.from(document.querySelectorAll('.sku-row--unknown .sku-row__code'))"
        ".map(c => c.textContent)"
    )
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--unknown').length === 1")
    assert _eval(qtbot, view, codes) == ["333"]
    toggle = "document.querySelector('[data-action=toggleUnknown]')"
    assert _eval(qtbot, view, toggle + ".textContent") == "Show all (3)"

    view.page().runJavaScript(toggle + ".click()")
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--unknown').length === 3")
    assert _eval(qtbot, view, codes) == ["333", "222", "111"]
    assert _eval(qtbot, view, toggle + ".textContent") == "Show last only"

    # A later order starts collapsed again.
    bridge.set_items([_row()])
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--unknown').length === 0")
    bridge.set_items([_row()] + unknown_rows(["444", "555"]))
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--unknown').length === 1")


def test_6f_the_question_shows_and_each_button_answers(page, qtbot):
    view, bridge = page
    assert _eval(qtbot, view, "document.getElementById('question').hidden") is True
    bridge.set_question(
        {"row": 0, "sku": "SPF-50", "product": "Sunscreen SPF 50", "remaining": 5, "required": 8}
    )
    _until_js(qtbot, view, "document.getElementById('question').hidden === false")
    assert _eval(qtbot, view, "document.querySelector('#question .dialog-title').textContent") == (
        "Force confirm SPF-50?"
    )
    assert _eval(qtbot, view, "document.querySelector('#question .dialog-text').textContent") == (
        "Marks the remaining 5 of 8 × Sunscreen SPF 50 as packed without scanning."
        " This cannot be undone."
    )
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('#question .btn')).map(b => b.textContent)",
    ) == ["Cancel", "Force confirm"]
    with qtbot.waitSignal(bridge.questionAnswered, timeout=5000) as caught:
        view.page().runJavaScript("document.querySelector('[data-action=\"answerYes\"]').click()")
    assert caught.args == [True]
    with qtbot.waitSignal(bridge.questionAnswered, timeout=5000) as caught:
        view.page().runJavaScript("document.querySelector('[data-action=\"answerNo\"]').click()")
    assert caught.args == [False]
    bridge.set_question({})
    _until_js(qtbot, view, "document.getElementById('question').hidden === true")


def test_6g_a_complete_row_goes_quiet(page, qtbot):
    view, bridge = page
    bridge.set_items([_row(state="complete", packed=8, confirm=False, force=False)])
    _until_js(qtbot, view, "document.querySelectorAll('.sku-row--complete').length === 1")
    assert _eval(qtbot, view, "document.querySelector('.sku-row__done').textContent") == "done"


def test_6i_the_unsaved_banner_follows_its_own_state(page, qtbot):
    view, bridge = page
    bridge.set_feedback("SPF-50 confirmed — 3 of 8 packed", "success", "SPF-50")
    assert _eval(qtbot, view, "document.getElementById('unsaved').hidden") is True
    bridge.set_unsaved(True)
    _until_js(qtbot, view, "document.getElementById('unsaved').hidden === false")
    assert "Progress not saved — check the network" in _eval(
        qtbot, view, "document.getElementById('unsaved').textContent"
    )
    assert _eval(qtbot, view, "document.getElementById('feedback').className") == "feedback feedback--success"
    bridge.set_unsaved(False)
    _until_js(qtbot, view, "document.getElementById('unsaved').hidden === true")


def test_6i_the_unsaved_banner_stays_over_the_session_complete_panel(page, qtbot):
    view, bridge = page
    bridge.set_unsaved(True)
    bridge.set_session_end({"title": "Session complete", "body": "done."})
    _until_js(qtbot, view, "document.getElementById('doc-main').classList.contains('doc-state')")
    assert _eval(
        qtbot, view, "getComputedStyle(document.getElementById('unsaved')).display"
    ) != "none"
    assert _eval(
        qtbot, view, "getComputedStyle(document.getElementById('feedback')).display"
    ) == "none"
    bridge.set_unsaved(False)
    _until_js(
        qtbot, view, "getComputedStyle(document.getElementById('unsaved')).display === 'none'"
    )


def test_6j_the_takeover_panel_names_the_holder_and_only_exits(page, qtbot):
    view, bridge = page
    assert _eval(qtbot, view, "document.getElementById('takeover').hidden") is True
    bridge.set_takeover({"holder": "Georgi Dimitrov", "list": "acme-packing-07-10"})
    _until_js(qtbot, view, "document.getElementById('takeover').hidden === false")
    assert _eval(qtbot, view, "document.querySelector('#takeover .dialog-title').textContent.trim()") == (
        "This list is open on another PC"
    )
    text = _eval(qtbot, view, "document.querySelector('#takeover .dialog-text').textContent")
    assert text.startswith("Georgi Dimitrov has taken over acme-packing-07-10. This PC has stopped packing it")
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('#takeover .btn')).map(b => b.textContent)",
    ) == ["Exit packing"]
    with qtbot.waitSignal(bridge.exitPackingRequested, timeout=5000):
        view.page().runJavaScript("document.querySelector('#takeover .btn').click()")


def test_a_long_sentence_stays_inside_the_band(page, qtbot):
    view, bridge = page
    bridge.set_feedback("Unknown SKU " + "9" * 90 + " — scan again or map it", "danger", "9" * 90)
    _until_js(qtbot, view, "document.getElementById('feedback-text').textContent.length > 90")
    assert _eval(
        qtbot, view,
        "document.getElementById('feedback').scrollWidth <= document.getElementById('feedback').clientWidth",
    ) is True
    assert _eval(
        qtbot, view,
        "document.getElementById('doc-main').scrollWidth <= document.getElementById('doc-main').clientWidth",
    ) is True


@pytest.mark.parametrize("name", ["bench", "tiles", "count"])
def test_each_other_view_draws_the_order_and_hides_the_table(page, qtbot, name):
    view, bridge = page
    bridge.set_items([_row(), _row(row=1, sku="LIP-RED", required=30, packed=12)])
    bridge.set_view(name, "Petya")
    shown = "getComputedStyle(document.getElementById('%s')).display"
    _until_js(qtbot, view, f"document.getElementById('pm').dataset.view === '{name}'")
    assert _eval(qtbot, view, shown % name) != "none"
    assert _eval(qtbot, view, shown % "sku-list") == "none"
    assert _eval(qtbot, view, "getComputedStyle(document.querySelector('.side')).display") == "none"
    assert "SPF-50" in _eval(qtbot, view, f"document.getElementById('{name}').textContent")
    assert "Petya" in _eval(qtbot, view, "document.getElementById('view-menu-worker').textContent")


def test_bench_to_box_splits_the_units(page, qtbot):
    view, bridge = page
    bridge.set_items([_row(), _row(row=1, sku="LIP-RED", required=2, packed=2)])
    _until_js(qtbot, view, "document.getElementById('box-count').textContent === '5'")
    assert _eval(qtbot, view, "document.getElementById('bench-left').textContent") == "5"
    assert _eval(qtbot, view, "document.querySelectorAll('#bench-cards .bench-card').length") == 1


def test_tiles_draw_one_per_unit_and_a_number_over_twelve(page, qtbot):
    view, bridge = page
    bridge.set_items([_row(), _row(row=1, sku="LIP-RED", required=30, packed=12)])
    _until_js(qtbot, view, "document.querySelectorAll('.tile').length === 8")
    assert _eval(qtbot, view, "document.querySelectorAll('.tile--in').length") == 3
    assert _eval(qtbot, view, "document.querySelector('.tile-count').textContent") == "12 / 30"


def test_big_count_is_green_only_after_a_good_item_scan(page, qtbot):
    view, bridge = page
    bridge.set_view("count", "Petya")
    bridge.set_items([_row(just_changed=True)])
    bridge.set_feedback("Sunscreen — 3 of 8", "success", "SPF-50", item=True)
    ok = "document.getElementById('count-main').classList.contains('count-main--ok')"
    _until_js(qtbot, view, ok)
    assert _eval(qtbot, view, "document.getElementById('count-num').textContent") == "3 of 8"
    band = "getComputedStyle(document.getElementById('feedback')).display"
    assert _eval(qtbot, view, band) != "none"  # it stays, so no line moves
    bridge.set_feedback("Unknown SKU X — scan again or map it", "danger", "X")
    _until_js(qtbot, view, ok + " === false")


def test_a_view_button_and_the_key_bar_call_their_slots(page, qtbot):
    view, bridge = page
    calls = []
    bridge.viewRequested.connect(calls.append)
    bridge.undoLastRequested.connect(lambda: calls.append("undo"))
    bridge.confirmSelectedRequested.connect(lambda: calls.append("confirm"))
    bridge.skipRequested.connect(lambda: calls.append("skip"))
    bridge.set_footer({"undo": True, "confirm": True, "skip": True})
    _until_js(qtbot, view, "document.getElementById('key-undo').disabled === false")
    for selector in ("[data-view=\\'tiles\\']", "#key-undo", "#key-confirm", "#key-skip"):
        view.page().runJavaScript(f"document.querySelector(\"{selector}\").click()")
    qtbot.waitUntil(lambda: calls == ["tiles", "undo", "confirm", "skip"], timeout=5000)


SKIP_REASONS = [
    {"code": "missing_sku", "label": "Missing SKU"},
    {"code": "cancelled", "label": "Cancelled order"},
    {"code": "reprioritised", "label": "Reprioritised"},
    {"code": "out_of_stock", "label": "Out of stock"},
    {"code": "damaged", "label": "Damaged item"},
    {"code": "other", "label": "Other"},
]
SKIP_OPEN = "document.getElementById('skip').hidden === false"


def _open_skip(qtbot, view, bridge):
    bridge.set_skip({"order": "#1234", "reasons": SKIP_REASONS})
    _until_js(qtbot, view, SKIP_OPEN)


def test_skip_dialog_shows_the_order_and_every_reason(page, qtbot):
    view, bridge = page
    assert _eval(qtbot, view, "document.getElementById('skip').hidden") is True
    _open_skip(qtbot, view, bridge)
    assert _eval(qtbot, view, "document.querySelector('#skip .dialog-title').textContent") == (
        "Skip order #1234?"
    )
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('#skip .radio-card-title')).map(e => e.textContent)",
    ) == [r["label"] for r in SKIP_REASONS]
    assert _eval(qtbot, view, "document.getElementById('skip-yes').disabled") is True


def test_picking_a_reason_enables_skip_and_answers(page, qtbot):
    view, bridge = page
    _open_skip(qtbot, view, bridge)
    view.page().runJavaScript("document.querySelector('[data-code=\"cancelled\"]').click()")
    _until_js(
        qtbot, view,
        "document.querySelector('[data-code=\"cancelled\"]').getAttribute('aria-checked') === 'true'",
    )
    assert _eval(qtbot, view, "document.getElementById('skip-yes').disabled") is False
    with qtbot.waitSignal(bridge.skipAnswered, timeout=5000) as caught:
        view.page().runJavaScript("document.getElementById('skip-yes').click()")
    assert caught.args == ["cancelled", ""]


def test_other_is_picked_like_any_reason_and_answers_without_text(page, qtbot):
    view, bridge = page
    _open_skip(qtbot, view, bridge)
    view.page().runJavaScript("document.querySelector('[data-code=\"other\"]').click()")
    _until_js(qtbot, view, "document.getElementById('skip-yes').disabled === false")
    with qtbot.waitSignal(bridge.skipAnswered, timeout=5000) as caught:
        view.page().runJavaScript("document.getElementById('skip-yes').click()")
    assert caught.args == ["other", ""]


def test_cancel_and_escape_cancel(page, qtbot):
    view, bridge = page
    _open_skip(qtbot, view, bridge)
    with qtbot.waitSignal(bridge.skipCancelled, timeout=5000):
        view.page().runJavaScript("document.querySelector('[data-action=\"skipCancel\"]').click()")
    _open_skip(qtbot, view, bridge)
    with qtbot.waitSignal(bridge.skipCancelled, timeout=5000):
        view.page().runJavaScript(
            "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))"
        )
    bridge.set_skip({})
    _until_js(qtbot, view, "document.getElementById('skip').hidden === true")


def test_reopening_starts_empty(page, qtbot):
    view, bridge = page
    _open_skip(qtbot, view, bridge)
    view.page().runJavaScript("document.querySelector('[data-code=\"other\"]').click()")
    _until_js(qtbot, view, "document.getElementById('skip-yes').disabled === false")
    bridge.set_skip({})
    _until_js(qtbot, view, "document.getElementById('skip').hidden === true")
    _open_skip(qtbot, view, bridge)
    assert _eval(qtbot, view, "document.querySelectorAll('#skip [aria-checked=\"true\"]').length") == 0
    assert _eval(qtbot, view, "document.getElementById('skip-yes').disabled") is True
