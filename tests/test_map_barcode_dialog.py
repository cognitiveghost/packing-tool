"""The small Map barcode window: an unmatched scan mapped over the open order."""

from test_packer_bridge import _eval, _row, _until_js, page  # noqa: F401
from test_packer_scanner_focus import ITEMS, STATE, _showing
from test_setup_scanner import UNKNOWN, in_packer_mode, packing, replayed, saved  # noqa: F401

from packing_tool.profile_manager import ProfileManagerError


def _ask(window):
    window.on_scanner_input(UNKNOWN)
    widget = window.packer_mode_widget
    widget.bridge.mapBarcode(UNKNOWN)
    return widget, widget.bridge


def test_it_offers_the_unpacked_lines_with_the_scanner_off(packing, replayed):  # noqa: F811
    widget, bridge = _ask(packing)
    asked = bridge.mapping
    assert asked["barcode"] == UNKNOWN
    assert asked["lines"] and all(x["packed"] < x["required"] for x in asked["lines"])
    assert in_packer_mode(packing)  # the order stays on screen
    assert not widget.scanner_input.isEnabled()

    bridge.cancelBarcode()
    assert bridge.mapping == {} and widget.scanner_input.isEnabled()
    assert UNKNOWN not in saved(packing)


def test_esc_closes_it_and_skips_nothing(packing):  # noqa: F811
    widget, bridge = _ask(packing)
    assert widget._skip_escape.isEnabled()
    widget._skip_escape.activated.emit()
    assert bridge.mapping == {} and bridge.skip == {}


def test_saving_maps_the_barcode_and_replays_the_scan(packing, replayed):  # noqa: F811
    _widget, bridge = _ask(packing)
    sku = bridge.mapping["lines"][0]["sku"]
    replayed.clear()
    bridge.saveBarcode("NOT-ON-THIS-ORDER", "")  # never offered, never saved
    assert UNKNOWN not in saved(packing)

    bridge.saveBarcode(sku, "")
    assert saved(packing)[UNKNOWN] == sku
    assert bridge.mapping == {}
    assert replayed == [UNKNOWN]
    assert UNKNOWN not in packing.logic.unknown_scans


def test_replace_drops_only_the_mapping_the_window_showed(packing):  # noqa: F811
    _widget, bridge = _ask(packing)
    sku = bridge.mapping["lines"][0]["sku"]

    def other_pc(value):
        packing.profile_manager.update_sku_mapping(packing.current_client_id, {UNKNOWN: value})

    other_pc("OTHER-SKU")
    bridge.saveBarcode(sku, "")
    assert bridge.mapping["problem"] == "This barcode already maps to OTHER-SKU."
    assert bridge.mapping["replacing"] == "OTHER-SKU"

    bridge.saveBarcode(sku, "")  # a double-click: that button never said Replace
    assert saved(packing)[UNKNOWN] == "OTHER-SKU"

    other_pc("THIRD-SKU")  # changed again while the window showed OTHER-SKU
    bridge.saveBarcode(sku, "OTHER-SKU")
    assert saved(packing)[UNKNOWN] == "THIRD-SKU"
    assert bridge.mapping["replacing"] == "THIRD-SKU"

    bridge.saveBarcode(sku, "THIRD-SKU")
    assert saved(packing)[UNKNOWN] == sku and bridge.mapping == {}


def test_a_failed_save_keeps_the_window_open(packing, monkeypatch):  # noqa: F811
    widget, bridge = _ask(packing)
    sku = bridge.mapping["lines"][0]["sku"]

    def fail(*args, **kwargs):
        raise ProfileManagerError("share gone")

    monkeypatch.setattr(packing.profile_manager, "change_sku_mapping", fail)
    bridge.saveBarcode(sku, "")
    assert bridge.mapping["problem"].startswith("Not saved. Try again.")
    assert bridge.mapping["replacing"] == ""
    assert not widget.scanner_input.isEnabled()


def test_a_new_order_or_a_takeover_drops_it(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    assert widget.ask_barcode("999", "Acme")
    widget.clear_screen()
    assert widget.bridge.mapping == {}
    assert not widget.ask_barcode("999", "Acme")  # no order open

    widget.display_order(ITEMS, STATE)
    assert widget.ask_barcode("999", "Acme")
    widget.show_takeover("WH-PC-02", "DHL_Orders")
    assert widget.bridge.mapping == {}


def test_the_page_draws_the_window_and_saves_the_picked_line(page, qtbot):  # noqa: F811
    view, bridge = page
    picked, other = [], []
    bridge.barcodeSaveRequested.connect(lambda sku, old: picked.append((sku, old)))
    bridge.barcodeElsewhereRequested.connect(lambda: other.append(1))
    bridge.set_items([_row()])
    lines = [
        {"sku": f"SKU-{n}", "product": "Cream", "packed": 0, "required": 2} for n in range(14)
    ]
    payload = {"barcode": "4006381333931", "order": "#1001", "client": "Acme",
               "lines": lines, "problem": "", "replacing": ""}
    bridge.set_mapping(payload)

    def text(element):
        return _eval(qtbot, view, f"document.getElementById('{element}').textContent")

    def click(selector):
        view.page().runJavaScript(f'document.querySelector("{selector}").click()')

    _until_js(qtbot, view, "!document.getElementById('map').hidden")
    assert text("map-save") == "Save"
    assert _eval(qtbot, view, "document.getElementById('map-save').disabled") is True
    assert _eval(qtbot, view, "document.querySelectorAll('.map-line[aria-checked=true]').length") == 0
    assert "more lines below." in text("map-more")
    assert text("map-saved") == "Saved for Acme on every PC."

    click(".map-line[data-sku='SKU-3']")
    _until_js(qtbot, view, "document.getElementById('map-save').textContent === 'Save as SKU-3'")
    click("#map-save")
    qtbot.waitUntil(lambda: picked == [("SKU-3", "")], timeout=5000)

    # A refused save keeps the pick.
    bridge.set_mapping({**payload, "problem": "This barcode already maps to X.", "replacing": "X"})
    _until_js(qtbot, view, "document.getElementById('map-save').textContent === 'Replace with SKU-3'")
    assert text("map-problem") == "This barcode already maps to X."

    qtbot.wait(600)  # past the double-click guard
    click("#map-save")
    qtbot.waitUntil(lambda: picked[-1] == ("SKU-3", "X"), timeout=5000)

    click(".map-other")
    qtbot.waitUntil(lambda: other == [1], timeout=5000)
    bridge.set_mapping({})
    _until_js(qtbot, view, "document.getElementById('map').hidden")
