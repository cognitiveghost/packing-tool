"""The app bridge and its page, driven through a real Chromium (ADR 0003).

Never mark these skip -- a bridge nobody can run is a bridge nobody guards.
"""

import json
import time

import pytest
from PySide6.QtWebEngineWidgets import QWebEngineView
from pytestqt.exceptions import TimeoutError as QtBotTimeoutError

from gui.app_bridge import PAGE, mount_app_page, packing_payload, session_payload
from gui.theme import apply_theme
from shared.theme import THEME_DARK, THEME_LIGHT
from shared.web_page import THEME_MARKER


def _eval(qtbot, view, expr, timeout=5000):
    # runJavaScript cannot marshal a JS array back; route everything through JSON.
    box = []
    view.page().runJavaScript(f"JSON.stringify({expr})", 0, box.append)
    qtbot.waitUntil(lambda: bool(box), timeout=timeout)
    return json.loads(box[0])


def _until_js(qtbot, view, expr, timeout_s=20):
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


def _shown(view, qtbot, element_id):
    return _eval(qtbot, view, f"!document.getElementById('{element_id}').hidden")


def _text(view, qtbot, element_id):
    return _eval(qtbot, view, f"document.getElementById('{element_id}').textContent")


def _click(view, qtbot, element_id):
    _eval(qtbot, view, f"(document.getElementById('{element_id}').click(), true)")


@pytest.fixture
def page(qtbot):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_app_page(view)
    view.resize(1166, 708)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    return view, bridge


def _js(qtbot, view, code):
    return _eval(qtbot, view, f"(function () {{ {code}; return true; }})()")


def _settle(qtbot, bridge):
    qtbot.waitUntil(lambda: bridge.painted_revision >= bridge.revision, timeout=20000)


OPEN = session_payload("open", list_name="DHL_Orders", session_id="2026-10-07_1")


def test_the_page_carries_the_theme_marker_exactly_once():
    assert PAGE.read_text(encoding="utf-8").count(THEME_MARKER) == 1


def test_the_app_document_draws_in_bulgarian_when_the_language_is_bg(qtbot):
    from main import APP_ROOT
    from shared import i18n

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_app_page(view)
    view.resize(1166, 708)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    bridge.set_shell(client=True, clients=True, server_down=False)
    _settle(qtbot, bridge)
    assert _eval(qtbot, view, "document.documentElement.lang") == "bg"
    assert _eval(qtbot, view, "document.querySelector('#work h1').textContent") == "За опаковане"


def test_the_page_reports_the_revision_it_painted(page, qtbot):
    _view, bridge = page
    bridge.set_shell(client=True, clients=True, server_down=False)
    _settle(qtbot, bridge)
    assert bridge.painted_revision == bridge.revision


def test_a_theme_switch_repaints_without_a_reload(page, qtbot, qapp):
    view, _ = page
    before = _text(view, qtbot, "theme-vars")
    apply_theme(qapp, THEME_LIGHT)
    try:
        qtbot.waitUntil(lambda: _text(view, qtbot, "theme-vars") != before, timeout=10000)
    finally:
        apply_theme(qapp, THEME_DARK)


def test_with_no_client_the_page_asks_for_one(page, qtbot):
    view, bridge = page
    chosen = []
    bridge.chooseClientRequested.connect(lambda: chosen.append(1))
    bridge.set_shell(client=False, clients=True, server_down=False)
    _settle(qtbot, bridge)
    # Packing lists every client's work, so only the other pages ask.
    assert not _shown(view, qtbot, "no-client")
    assert _shown(view, qtbot, "work")
    bridge.set_page("sessions")
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "no-client")
    assert _text(view, qtbot, "no-client-title") == "Choose a client"
    _click(view, qtbot, "choose-client")
    qtbot.waitUntil(lambda: chosen == [1], timeout=5000)


def test_with_no_clients_at_all_there_is_no_button(page, qtbot):
    view, bridge = page
    bridge.set_shell(client=False, clients=False, server_down=False)
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "no-client")
    assert not _shown(view, qtbot, "choose-client")


def _work(**over):
    row = {"key": "A|s|L", "client": "Acme", "list": "Wave", "count": "96 orders",
           "when": "Ready since 10:15", "action": "Start", "enabled": True, "primary": True}
    busy = {**row, "key": "B|s|L", "client": "Nordic", "action": "", "enabled": False,
            "primary": False}
    return {"groups": [{"key": "waiting", "label": "Waiting", "rows": [row]},
                       {"key": "busy", "label": "Being packed", "rows": [busy]}],
            "failed": [], "loading": False, "empty": False, "older": "", **over}


def test_3a_no_session_lists_the_work_and_a_row_acts(page, qtbot):
    view, bridge = page
    asked, refreshed = [], []
    bridge.workActionRequested.connect(asked.append)
    bridge.refreshWorkRequested.connect(lambda: refreshed.append(1))
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_work(_work(older="3 older lists are in Sessions"))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "work")
    assert not _shown(view, qtbot, "head")
    assert not _shown(view, qtbot, "w-empty")
    assert _text(view, qtbot, "w-older") == "3 older lists are in Sessions"
    assert _eval(qtbot, view, "document.querySelectorAll('#w-groups button').length") == 1
    _js(qtbot, view, "document.querySelector('#w-groups button').click()")
    qtbot.waitUntil(lambda: asked == ["A|s|L"], timeout=5000)
    # A double-click on the row does what its button does; one on a row
    # without a button does nothing.
    for index in (0, 1):
        _js(qtbot, view, f"document.querySelectorAll('[data-work]')[{index}].firstChild"
                         ".dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))")
    _click(view, qtbot, "w-refresh")
    _js(qtbot, view, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'F5'}))")
    qtbot.waitUntil(lambda: refreshed == [1, 1], timeout=5000)
    assert asked == ["A|s|L", "A|s|L"]


def test_3a_the_empty_loading_and_failed_states(page, qtbot):
    view, bridge = page
    pages = []
    bridge.pageRequested.connect(pages.append)
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_work(_work(groups=[], loading=True))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "w-loading")
    assert not _shown(view, qtbot, "w-empty")
    bridge.set_work(_work(groups=[], empty=True))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "w-empty")
    assert not _shown(view, qtbot, "w-loading")
    _click(view, qtbot, "w-sessions")
    qtbot.waitUntil(lambda: pages == ["sessions"], timeout=5000)
    bridge.set_work(_work(groups=[], failed=["Nordic: could not be read"]))
    _settle(qtbot, bridge)
    assert _text(view, qtbot, "w-failed") == "Nordic: could not be read"
    assert not _shown(view, qtbot, "w-empty")


@pytest.mark.parametrize("step, name", [
    (1, "Taking the packing list"),
    (2, "Reading saved progress"),
    (3, "Reading the packing list"),
])
def test_3b_opening_names_the_step(page, qtbot, step, name):
    view, bridge = page
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(session_payload(
        "opening", list_name="DHL_Orders", session_id="2026-10-07_1", step=step))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "opening")
    assert _shown(view, qtbot, "head")
    assert _text(view, qtbot, "head-title") == "DHL_Orders"
    assert not _shown(view, qtbot, "head-line")
    assert not _shown(view, qtbot, "head-tabs")
    assert _text(view, qtbot, "step-count") == f"Working · step {step} of 3"
    assert _text(view, qtbot, "step-name") == name
    assert _eval(qtbot, view, "document.querySelectorAll('.app-step-bar.done').length") == step


def test_3c_a_failed_start_says_why_and_offers_retry_and_close(page, qtbot):
    view, bridge = page
    said = []
    bridge.retryStartRequested.connect(lambda: said.append("retry"))
    bridge.closeFailureRequested.connect(lambda: said.append("close"))
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(session_payload(
        "failed", list_name="DHL_Orders", title="Packing list could not be loaded",
        text="DHL_Orders has an order with no courier. Found: items, order_number."))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "failed")
    assert not _shown(view, qtbot, "opening")
    assert _text(view, qtbot, "failed-title") == "Packing list could not be loaded"
    assert "no courier" in _text(view, qtbot, "failed-text")
    _click(view, qtbot, "failed-retry")
    _click(view, qtbot, "failed-close")
    qtbot.waitUntil(lambda: said == ["retry", "close"], timeout=5000)


def test_an_open_list_is_headed_by_its_name_and_tabs(page, qtbot):
    view, bridge = page
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(OPEN)
    bridge.set_packing(packing_payload(ORDERS, {}))
    _settle(qtbot, bridge)
    assert _text(view, qtbot, "head-title") == "DHL_Orders"
    assert _shown(view, qtbot, "head-line")
    assert _shown(view, qtbot, "head-tabs")
    assert _text(view, qtbot, "tab-orders-count") == "4"
    assert _shown(view, qtbot, "orders-tab")
    assert not _shown(view, qtbot, "products-tab")


def test_covered_draws_nothing(page, qtbot):
    view, bridge = page
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(OPEN)
    bridge.set_covered(True)
    _settle(qtbot, bridge)
    assert _eval(qtbot, view, "document.body.innerText.trim()") == ""
    bridge.set_covered(False)
    _settle(qtbot, bridge)
    assert "DHL_Orders" in _eval(qtbot, view, "document.body.innerText")


def test_the_page_draws_a_toast_and_dismisses_it(page, qtbot):
    view, bridge = page
    bridge.set_shell(client=True, clients=True, server_down=False)
    _settle(qtbot, bridge)
    bridge.raise_toast("Loaded 4 orders from DHL_Orders.")
    _until_js(qtbot, view, "!document.getElementById('toast').hidden")
    assert _text(view, qtbot, "toast-text") == "Loaded 4 orders from DHL_Orders."
    _click(view, qtbot, "toast-close")
    assert not _shown(view, qtbot, "toast")



def _line(sku, name, qty, courier="DHL"):
    return {"SKU": sku, "Product_Name": name, "Quantity": str(qty), "Courier": courier}


ORDERS = {
    "#10": {"items": [_line("LIP-RED", "Lip balm, red", 2), _line("CRM-50", "Day cream", 1)]},
    "#11": {"items": [_line("LST-07", "Lipstick, shade 07", 1, "DPD")]},
    "#12": {"items": [_line("LIP-RED", "Lip balm, red", 1, "DPD")]},
    "#13": {"items": [_line("SPF-50", "Sunscreen", 3)]},
}
STATE = {
    "completed_orders": ["#12"],
    "skipped_orders": ["#13"],
    "in_progress": {"#10": [
        {"original_sku": "LIP-RED", "packed": 2, "required": 2, "row": 0},
        {"original_sku": "CRM-50", "packed": 0, "required": 1, "row": 1},
    ]},
}


def _open_packing(bridge, qtbot, orders=ORDERS, state=STATE, query=""):
    payload = packing_payload(orders, state, query)
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(session_payload(
        "open", list_name="DHL_Orders", session_id="2026-10-07_1",
        complete=payload["totals"]["complete"]))
    bridge.set_packing(payload)
    _settle(qtbot, bridge)


def _all(view, qtbot, selector, expr="e.textContent"):
    return _eval(
        qtbot, view,
        f"Array.from(document.querySelectorAll('{selector}')).map(e => {expr})",
    )


def test_3d_the_head_line(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    assert _shown(view, qtbot, "packing")
    assert _text(view, qtbot, "head-left") == "3 orders left"
    assert _text(view, qtbot, "head-of") == "of 4"
    assert _text(view, qtbot, "head-items") == "3 of 8 items packed"
    assert _shown(view, qtbot, "head-skipped")
    assert _text(view, qtbot, "head-skipped") == "1 skipped"


def test_3d_groups_in_order_with_counts(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    assert _all(view, qtbot, ".tbl-group-label") == ["In progress", "Not started", "Packed"]
    assert _all(view, qtbot, ".tbl-group-count") == ["1", "2", "1"]
    assert _all(view, qtbot, ".tbl-group-note") == ["", "1 skipped", ""]


def test_3d_in_progress_orders_are_open_and_the_rest_closed(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    assert _all(view, qtbot, ".app-order", "[e.dataset.order, e.getAttribute('aria-expanded')]") == [
        ["#10", "true"], ["#11", "false"], ["#13", "false"], ["#12", "false"],
    ]
    assert _all(view, qtbot, ".app-item .app-item-sku") == ["LIP-RED", "CRM-50"]
    assert _all(view, qtbot, ".app-item .badge") == ["Complete", "Pending"]
    assert _eval(qtbot, view, "document.querySelectorAll('#packing input').length") == 0


def test_3d_an_order_row_says_what_it_holds(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    row = "document.querySelector('.app-order[data-order=\"#13\"]')"
    assert _eval(qtbot, view, f"{row}.querySelector('.app-order-label').textContent") == "#13"
    assert _eval(qtbot, view, f"{row}.querySelector('.badge.warning').textContent") == "Skipped"
    assert _eval(qtbot, view, f"{row}.querySelector('.app-order-summary').textContent") == "1 item · Sunscreen"
    assert _eval(qtbot, view, f"{row}.querySelector('.app-qty').textContent") == "0 / 3"
    assert _eval(qtbot, view, f"{row}.querySelector('.app-status .badge').textContent") == "Not started"
    assert _eval(qtbot, view, f"{row}.querySelector('.app-order-courier').textContent") == "DHL"


def test_3d_a_click_opens_a_row_and_a_second_closes_it(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    row = "document.querySelector('.app-order[data-order=\"#11\"]')"
    _eval(qtbot, view, f"({row}.click(), true)")
    assert _eval(qtbot, view, f"{row}.getAttribute('aria-expanded')") == "true"
    assert "LST-07" in _all(view, qtbot, ".app-item .app-item-sku")
    # A new push keeps what the packer opened.
    _open_packing(bridge, qtbot, state={**STATE, "completed_orders": ["#12", "#13"]})
    assert _eval(qtbot, view, f"{row}.getAttribute('aria-expanded')") == "true"
    _eval(qtbot, view, f"({row}.click(), true)")
    assert _eval(qtbot, view, f"{row}.getAttribute('aria-expanded')") == "false"


def test_3e_a_filter_opens_the_matches_and_marks_the_hit(page, qtbot):
    view, bridge = page
    cleared = []
    bridge.clearFilterRequested.connect(lambda: cleared.append(1))
    _open_packing(bridge, qtbot, query="lip-red")
    assert _all(view, qtbot, ".app-order", "e.dataset.order") == ["#10", "#12"]
    assert _all(view, qtbot, ".app-order", "e.getAttribute('aria-expanded')") == ["true", "true"]
    assert _all(view, qtbot, ".app-item.hit .app-item-sku") == ["LIP-RED", "LIP-RED"]
    assert _shown(view, qtbot, "filter-line")
    assert _text(view, qtbot, "filter-text") == "2 of 4 orders contain lip-red"
    assert _text(view, qtbot, "filter-query") == "lip-red"
    assert not _shown(view, qtbot, "no-match")
    _click(view, qtbot, "filter-clear")
    qtbot.waitUntil(lambda: cleared == [1], timeout=5000)


@pytest.fixture
def bg():
    from main import APP_ROOT
    from shared import i18n

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))


def test_bg_query_sentences_are_whole_with_the_query_inside(bg, page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot, query="lip-red")
    assert _text(view, qtbot, "filter-text") == "2 от 4 поръчки съдържат lip-red"
    _open_packing(bridge, qtbot, query="99999")
    assert _text(view, qtbot, "no-match-text") == (
        "В този списък за опаковане няма нищо, което да съдържа „99999“.")


def test_3f_no_match_echoes_the_query_and_offers_clear(page, qtbot):
    view, bridge = page
    cleared = []
    bridge.clearFilterRequested.connect(lambda: cleared.append(1))
    _open_packing(bridge, qtbot, query="99999")
    assert _shown(view, qtbot, "no-match")
    assert not _shown(view, qtbot, "filter-line")
    assert not _shown(view, qtbot, "rows")
    assert _text(view, qtbot, "no-match-query") == "99999"
    _click(view, qtbot, "no-match-clear")
    qtbot.waitUntil(lambda: cleared == [1], timeout=5000)


def test_3g_complete_shows_the_banner_and_keeps_start_packing(page, qtbot):
    view, bridge = page
    ended = []
    bridge.endSessionRequested.connect(lambda: ended.append(1))
    done = {"completed_orders": list(ORDERS), "skipped_orders": [], "in_progress": {}}
    _open_packing(bridge, qtbot, state=done)
    assert _shown(view, qtbot, "complete")
    assert _text(view, qtbot, "complete-text") == "4 of 4 orders packed."
    assert _text(view, qtbot, "head-left") == "All orders packed"
    assert not _shown(view, qtbot, "head-skipped")
    _click(view, qtbot, "tab-products")
    assert _shown(view, qtbot, "complete")  # on both tabs
    assert _shown(view, qtbot, "products-tab")
    _click(view, qtbot, "complete-end")
    qtbot.waitUntil(lambda: ended == [1], timeout=5000)


def test_an_unfinished_list_has_no_complete_banner(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    assert not _shown(view, qtbot, "complete")


def test_markup_in_a_product_name_is_text(page, qtbot):
    view, bridge = page
    orders = {"#1": {"items": [_line("<b>X</b>", "<img src=x onerror=alert(1)>", 1)]}}
    state = {"in_progress": {"#1": [{"row": 0, "packed": 0, "required": 1}]}}
    _open_packing(bridge, qtbot, orders=orders, state=state)
    assert _all(view, qtbot, ".app-item .app-item-sku") == ["<b>X</b>"]
    assert _eval(qtbot, view, "document.querySelectorAll('#rows img, #rows b').length") == 0


def test_a_toggled_row_keeps_the_keyboard(page, qtbot):
    # The redraw replaces the row: the new one must hold focus, or a second
    # Enter goes nowhere.
    view, bridge = page
    _open_packing(bridge, qtbot)
    row = "document.querySelector('.app-order[data-order=\"#11\"]')"
    _eval(qtbot, view, f"({row}.click(), true)")
    assert _eval(qtbot, view, "document.activeElement.dataset.order") == "#11"


def test_a_push_keeps_focus_on_the_same_order_row(page, qtbot):
    # Review focus 3: a push rebuilds every row; the focus must come back to
    # the row with the same number, not fall to the page.
    view, bridge = page
    _open_packing(bridge, qtbot)
    _eval(qtbot, view, "(document.querySelector('.app-order[data-order=\"#11\"]').focus(), true)")
    bridge.set_packing(packing_payload(ORDERS, dict(STATE, skipped_orders=[]), ""))
    _settle(qtbot, bridge)
    assert _eval(qtbot, view, "document.activeElement.dataset.order") == "#11"


def test_a_new_session_drops_what_the_packer_toggled(page, qtbot):
    view, bridge = page
    _open_packing(bridge, qtbot)
    row = "document.querySelector('.app-order[data-order=\"#11\"]')"
    _eval(qtbot, view, f"({row}.click(), true)")
    bridge.set_session(session_payload("open", list_name="Other", session_id="2026-10-08_1"))
    bridge.set_packing(packing_payload(ORDERS, {}))
    _settle(qtbot, bridge)
    assert _eval(qtbot, view, f"{row}.getAttribute('aria-expanded')") == "false"


PRODUCTS = {
    "fully_packed": 1,
    "couriers": [
        {"name": "DHL", "done": 0, "total": 2},
        {"name": "DPD", "done": 2, "total": 2},
    ],
    "skus": [
        {"sku": "CRM-50", "product": "Day cream", "total": 1, "packed": 0, "left": 1, "state": "pending"},
        {"sku": "LIP-RED", "product": "Lip balm, red", "total": 3, "packed": 3, "left": 0, "state": "packed"},
        {"sku": "LST-07", "product": "Lipstick, shade 07", "total": 1, "packed": 0, "left": 1, "state": "pending"},
        {"sku": "SPF-50", "product": "Sunscreen", "total": 3, "packed": 1, "left": 2, "state": "partial"},
    ],
}


def _open_products(bridge, qtbot, products=PRODUCTS):
    bridge.set_shell(client=True, clients=True, server_down=False)
    bridge.set_session(session_payload("open", list_name="DHL_Orders", session_id="2026-10-07_1"))
    bridge.set_products(products)
    _settle(qtbot, bridge)
    bridge.show_tab("products")
    _until_js(qtbot, view_of(bridge), "!document.getElementById('products-tab').hidden")


def view_of(bridge):
    return bridge.parent()


def _sku_order(view, qtbot):
    return _all(view, qtbot, ".app-sku .app-sku-code")


@pytest.mark.parametrize(("units", "shown"), [(1234, "1234"), (12345, "12\xa0345")])
def test_bg_head_numbers_follow_the_locale(bg, page, qtbot, units, shown):
    view, bridge = page
    orders = {"#1": {"items": [_line("A", "Alpha", units)]}}
    _open_packing(bridge, qtbot, orders=orders, state={})
    assert shown in _text(view, qtbot, "head-items")


def test_the_tab_is_kept_over_a_push_and_reset_by_another_list(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    assert _text(view, qtbot, "tab-products-count") == "4"
    bridge.set_products({**PRODUCTS, "fully_packed": 2})
    bridge.set_session(session_payload("open", list_name="DHL_Orders", session_id="2026-10-07_1", complete=True))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "products-tab")
    # Another list of the same session opens on Orders.
    bridge.set_session(session_payload("open", list_name="Other", session_id="2026-10-07_1"))
    _settle(qtbot, bridge)
    assert _shown(view, qtbot, "orders-tab")
    assert not _shown(view, qtbot, "products-tab")


def test_4b_couriers_are_bars(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    assert _all(view, qtbot, ".app-courier-name") == ["DHL", "DPD"]
    assert _all(view, qtbot, ".app-courier .track-fill", "e.style.width") == ["0%", "100%"]
    assert _all(view, qtbot, ".app-courier-left") == ["2 orders left", "All packed"]
    assert _all(view, qtbot, ".app-courier-done") == ["0 done", "2 done"]


def test_4b_the_sku_table_is_sorted_by_left_most_first(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    assert _sku_order(view, qtbot) == ["SPF-50", "CRM-50", "LST-07", "LIP-RED"]
    assert _text(view, qtbot, "sku-meta") == "4 SKUs · sorted by Left, most first · 1 fully packed"
    assert _eval(
        qtbot, view,
        "document.querySelector('[data-col=\"left\"]').getAttribute('aria-sort')",
    ) == "descending"
    assert _all(view, qtbot, ".app-sku .badge") == ["Partial", "Pending", "Pending", "Packed"]
    assert _all(view, qtbot, ".app-left.zero") == ["0"]


def test_a_header_click_sorts_and_a_second_click_reverses(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    sort = "document.querySelector('.app-sort[data-sort=\"sku\"]')"
    _eval(qtbot, view, f"({sort}.click(), true)")
    assert _sku_order(view, qtbot) == ["CRM-50", "LIP-RED", "LST-07", "SPF-50"]
    assert _text(view, qtbot, "sku-meta") == "4 SKUs · sorted by SKU · 1 fully packed"
    _eval(qtbot, view, f"({sort}.click(), true)")
    assert _sku_order(view, qtbot) == ["SPF-50", "LST-07", "LIP-RED", "CRM-50"]
    assert _text(view, qtbot, "sku-meta") == "4 SKUs · sorted by SKU · 1 fully packed"
    # A push keeps the sort the packer chose.
    bridge.set_products({**PRODUCTS, "fully_packed": 2})
    _settle(qtbot, bridge)
    assert _sku_order(view, qtbot) == ["SPF-50", "LST-07", "LIP-RED", "CRM-50"]


def test_sorting_by_status_goes_pending_partial_packed(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    _eval(qtbot, view, "(document.querySelector('.app-sort[data-sort=\"state\"]').click(), true)")
    assert _all(view, qtbot, ".app-sku .badge") == ["Pending", "Pending", "Partial", "Packed"]


def test_4c_complete_is_full_bars_and_grey_left(page, qtbot):
    view, bridge = page
    done = {
        "fully_packed": 4,
        "couriers": [{"name": "DHL", "done": 2, "total": 2}, {"name": "DPD", "done": 2, "total": 2}],
        "skus": [{**row, "packed": row["total"], "left": 0, "state": "packed"} for row in PRODUCTS["skus"]],
    }
    _open_products(bridge, qtbot, products=done)
    assert _all(view, qtbot, ".app-courier .track-fill", "e.style.width") == ["100%", "100%"]
    assert _text(view, qtbot, "sku-meta").endswith(" · 4 fully packed")
    assert _eval(qtbot, view, "document.querySelectorAll('.app-left.zero').length") == 4


def test_products_keeps_nothing_of_an_ended_session(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot)
    bridge.set_session(session_payload())
    bridge.set_products({})
    _settle(qtbot, bridge)
    assert _eval(qtbot, view, "document.querySelectorAll('.app-sku, .app-courier').length") == 0
    assert not _shown(view, qtbot, "packing")


def test_u6_an_open_session_with_no_couriers_or_skus_says_so(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot, {**PRODUCTS, "couriers": [], "skus": []})
    assert _text(view, qtbot, "couriers") == "No couriers yet"
    assert _text(view, qtbot, "sku-rows") == "No SKUs yet"


def test_u6_the_empty_line_goes_once_there_is_a_courier(page, qtbot):
    view, bridge = page
    _open_products(bridge, qtbot, {**PRODUCTS, "couriers": PRODUCTS["couriers"][:1], "skus": []})
    assert _all(view, qtbot, "#couriers .app-courier-name") == ["DHL"]
    assert _all(view, qtbot, ".app-empty-line") == ["No SKUs yet"]
