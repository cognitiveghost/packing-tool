"""Bulgarian text is not cut off at 1366x697, the small window the packers use.

Each test switches to BG, sizes its view to 1366x697 and asserts the clip
probe finds nothing cut. The probe's result goes in the assertion message.
"""

import pytest
from clip_probe import cut_text
from setup_web import mounted
from test_app_sessions_page import (  # `page` and `detailed` are fixtures
    ENTRIES,
    STALE,
    _eval,
    _select,
    _settle,
    _until_js,
    detailed,  # noqa: F401
    entry,
    page,  # noqa: F401
    payload,
)
from test_packer_scanner_focus import ITEMS, STATE, _showing
from test_setup_page_web import show_mapping, show_workers

from gui.theme import PACKING_DENSITY, THEME_DARK, THEME_LIGHT, apply_theme
from main import APP_ROOT
from shared import i18n
from shared.theme import get_density, set_density

WIDTH, HEIGHT = 1366, 697


@pytest.fixture
def bg(qtbot):
    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))


def _resize(qtbot, widget_or_view, bridge):
    widget_or_view.resize(WIDTH, HEIGHT)
    qtbot.wait(100)
    qtbot.waitUntil(lambda: bridge.painted_revision >= bridge.revision, timeout=20000)


def _assert_nothing_cut(qtbot, view):
    cut = cut_text(qtbot, view)
    assert cut == [], f"clipped text at {WIDTH}x{HEIGHT}: {cut}"


@pytest.fixture
def sessions_with_pane(bg, page, qtbot):  # noqa: F811 (page is a fixture)
    """The Sessions list with a long `why` line and a warning note open in the pane."""
    view, bridge = page
    long_pc = "WH-PC-02 east loading bay, north rack"
    entries = [entry("2026-10-07_2", "stale", pc_name=long_pc)] + ENTRIES[1:]
    bridge.set_sessions(payload(entries))
    _settle(qtbot, bridge)
    _select(view, qtbot, STALE)
    _resize(qtbot, view, bridge)
    return view, bridge


def test_bg_sessions_list_with_pane_open(sessions_with_pane, qtbot):
    view, _bridge = sessions_with_pane
    _assert_nothing_cut(qtbot, view)
    # The facts scroll; the warning and both actions stay on screen.
    seen = _eval(qtbot, view,
                 "['p-note','p-action','p-details'].every(function (id) {"
                 "var box = document.getElementById(id).getBoundingClientRect();"
                 "return box.height > 0 && box.bottom <= window.innerHeight;})")
    assert seen is True


def test_bg_session_details(bg, detailed, qtbot):  # noqa: F811 (detailed is a fixture)
    view, bridge = detailed
    _resize(qtbot, view, bridge)
    _assert_nothing_cut(qtbot, view)


def test_bg_packer_mode_order(bg, qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    _resize(qtbot, widget, widget.bridge)
    _assert_nothing_cut(qtbot, widget.document_view)


def test_bg_worker_selection(bg, qtbot):
    view, bridge = mounted(qtbot)
    show_workers((view, bridge), qtbot)
    _resize(qtbot, view, bridge)
    _assert_nothing_cut(qtbot, view)


def test_bg_sku_mapping(bg, qtbot):
    view, bridge = mounted(qtbot)
    show_mapping((view, bridge), qtbot)
    _resize(qtbot, view, bridge)
    _assert_nothing_cut(qtbot, view)


@pytest.fixture
def floor_sheet(qapp):
    """The app sheet at floor density, as a packing station runs it (gui.theme.load_saved_theme)."""
    before = get_density()
    set_density(PACKING_DENSITY)
    apply_theme(qapp, THEME_LIGHT)
    yield
    set_density(before)
    apply_theme(qapp, THEME_DARK)


def test_bg_sidebar_labels_are_not_elided(bg, floor_sheet, qtbot):
    from PySide6.QtGui import QFontMetrics

    from gui.components.sidebar import Sidebar
    from shared.i18n import _

    bar = Sidebar()
    qtbot.addWidget(bar)
    bar.show()
    bar.set_worker("Ана Петрова")
    bar.set_connection("ok", r"\\fs01\packer")
    # The footer item's visible text is "SKU mapping"; "…" lives in its tooltip.
    assert bar.sku_button.text() == _("SKU mapping")
    # Qt elides a tool button's text when the button is narrower than its size hint.
    assert bar.sku_button.sizeHint().width() <= bar.sku_button.width()
    link = bar.worker_link
    assert QFontMetrics(link.font()).horizontalAdvance(link.text()) <= link.contentsRect().width()
    assert bar.connection_label.text() == _("Server connected")


# The close-up view's side columns at 1366x768 and at 125% Windows scaling.
_SIDEWAYS = ("Array.from(document.querySelectorAll('#near-side, #near-side *, .nq, .nq *'))"
             ".filter(function (n) { return n.offsetParent && n.clientWidth &&"
             " !n.title && n.scrollWidth > n.clientWidth + 1; })"
             ".map(function (n) { return n.id || n.className; })")


@pytest.mark.parametrize("size", [(1366, 697), (1093, 558)], ids=["100%", "125%"])
@pytest.mark.parametrize("between", [True, False], ids=["between-orders", "order-open"])
def test_bg_close_up_side_columns(bg, floor_sheet, qtbot, size, between):
    widget = _showing(qtbot)
    widget.set_close_view(True)
    bridge = widget.bridge
    if between:
        widget.set_waiting_source(lambda: {
            "left": 81, "couriers": [], "back": [],
            "last": {"order": "10406", "courier": "Speedy Express", "items": 24}})
        widget.clear_screen()
    else:
        widget.display_order(ITEMS, STATE, metadata={
            "destination_country": "Bosnia and Herzegovina", "shipping_provider": "Speedy Express",
            "order_min_box": "XL", "order_type": "Wholesale", "system_note": "Repeat",
            "tags": ["Gift wrapping requested", "VERYLONGTAGWITHOUTANYSPACES"]})
        widget.log_scan("4006381333931", i18n._("not in order"))
    widget.resize(*size)
    qtbot.wait(150)
    view = widget.document_view
    qtbot.waitUntil(lambda: bridge.painted_revision >= bridge.revision, timeout=20000)
    if between:
        _until_js(qtbot, view, "!document.getElementById('near-last').hidden")
    assert (cut_text(qtbot, view), _eval(qtbot, view, _SIDEWAYS)) == ([], [])
