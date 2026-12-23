"""The "+1 by hand" button: one press packs a unit, with guards against a stray one."""

import pytest
from test_packer_bridge import _eval, _row, _until_js, page  # noqa: F401
from test_packer_scanner_focus import _showing

ITEMS = [
    {"SKU": "A-1", "Product_Name": "Cream", "Quantity": 2, "Order_Number": "1"},
    {"SKU": "B-1", "Product_Name": "Soap", "Quantity": 1, "Order_Number": "1"},
]


def _state(*packed):
    return [{"row": row, "packed": n, "required": ITEMS[row]["Quantity"]} for row, n in enumerate(packed)]


def _open(qtbot, *packed):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, _state(*(packed or (0, 0))))
    sent = []
    widget.manual_confirm_requested.connect(lambda sku, _row: sent.append(sku))
    return widget, sent


def _press(widget, row):
    widget.bridge.confirmItem(row)


def _wait_over(widget):
    widget._hand_lock.stop()
    widget._push_rows()


def test_a_second_press_within_the_pause_packs_nothing(qtbot):
    widget, sent = _open(qtbot)
    _press(widget, 0)
    _press(widget, 0)
    _press(widget, 1)
    assert sent == ["A-1"]
    assert not any(r["hand_on"] for r in widget.bridge.items)
    assert not widget.bridge.footer["confirm"]


def test_the_buttons_come_back_after_the_pause(qtbot):
    widget, sent = _open(qtbot)
    widget._hand_lock.setInterval(20)
    _press(widget, 0)
    qtbot.waitUntil(lambda: all(r["hand_on"] for r in widget.bridge.items), timeout=2000)
    _press(widget, 0)
    assert sent == ["A-1", "A-1"]


def test_the_last_unit_of_an_order_takes_two_presses(qtbot):
    widget, sent = _open(qtbot, 2, 0)
    _press(widget, 1)
    assert sent == []
    assert widget.bridge.items[1]["hand_last"]
    _press(widget, 1)  # a double click: still inside the pause
    assert sent == []
    _wait_over(widget)
    _press(widget, 1)
    assert sent == ["B-1"]


def test_anything_else_happening_asks_for_the_last_unit_again(qtbot):
    widget, sent = _open(qtbot, 2, 0)
    for disturb in (
        lambda: widget.show_notification("Unknown SKU X", "status_danger"),
        lambda: widget.update_item_row(0, 2, True),
        lambda: widget.bridge.selectRow(0),
    ):
        _press(widget, 1)
        disturb()
        assert not widget.bridge.items[1]["hand_last"]
        _wait_over(widget)
    assert sent == []


def test_an_order_held_open_by_an_extra_item_needs_one_press(qtbot):
    widget, sent = _open(qtbot, 2, 0)
    widget.show_extras_panel({"c1": 1})
    _press(widget, 1)
    assert sent == ["B-1"]


def test_a_hand_confirm_does_nothing_while_the_scanner_is_off(qtbot):
    widget, sent = _open(qtbot)
    widget.pause_scanner()
    assert not any(r["hand_on"] for r in widget.bridge.items)
    _press(widget, 0)
    widget.resume_scanner()
    assert sent == []
    assert all(r["hand_on"] for r in widget.bridge.items)


def test_every_view_draws_the_button_on_unfinished_lines_only(page, qtbot):  # noqa: F811
    view, bridge = page
    calls = []
    bridge.confirmRequested.connect(calls.append)
    bridge.forceRequested.connect(lambda row: calls.append(("all", row)))
    bridge.set_items([
        _row(hand_on=True, hand_last=False),
        _row(row=1, sku="LIP-RED", required=2, packed=2, state="complete", hand_on=True),
    ])
    count = "document.querySelectorAll('#%s .hand-one').length"
    _until_js(qtbot, view, count % "sku-list" + " === 1")
    for holder in ("bench", "tiles", "count"):
        assert _eval(qtbot, view, count % holder) == 1, holder
    view.page().runJavaScript("document.querySelector('#sku-list .hand-one').click()")
    view.page().runJavaScript("document.querySelector('#sku-list .hand-all').click()")
    qtbot.waitUntil(lambda: calls == [0, ("all", 0)], timeout=5000)


def test_the_band_offers_undo_after_a_hand_confirm(page, qtbot):  # noqa: F811
    view, bridge = page
    calls = []
    bridge.undoLastRequested.connect(lambda: calls.append("undo"))
    bridge.set_view("tiles", "")
    bridge.set_feedback("Cream — 1 of 2, by hand", "success", "A-1", action="undo", item=True)
    button = "document.getElementById('feedback-reopen')"
    _until_js(qtbot, view, f"{button}.textContent === 'Undo' && !{button}.hidden")
    assert _eval(qtbot, view, "getComputedStyle(document.getElementById('feedback')).display") != "none"
    view.page().runJavaScript(f"{button}.click()")
    qtbot.waitUntil(lambda: calls == ["undo"], timeout=5000)


def test_a_hand_confirm_is_reported_as_one_and_can_be_undone(main_window, session_factory, packer_logic_factory):
    orders = [("#10429", "DHL", [{"sku": "TS-4409-B", "quantity": 2, "product_name": "Widget A"}])]
    _session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=orders)
    logic = packer_logic_factory("TESTCL", work_dir)
    logic.load_packing_list_json(list_path)
    main_window.logic = logic
    main_window.on_scanner_input("#10429")
    widget = main_window.packer_mode_widget
    widget.bridge.confirmItem(0)
    assert widget.bridge.feedback["action"] == "undo"
    assert "by hand" in widget.bridge.feedback["text"]
    widget._on_undo_last()
    assert widget.bridge.items[0]["packed"] == 0


def _window(main_window, session_factory, packer_logic_factory, items):
    orders = [("#1", "DHL", items)]
    _session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=orders)
    logic = packer_logic_factory("TESTCL", work_dir)
    logic.load_packing_list_json(list_path)
    main_window.logic = logic
    main_window.on_scanner_input("#1")
    return main_window.packer_mode_widget


def _line(sku, quantity, name):
    return {"sku": sku, "quantity": quantity, "product_name": name}


def test_the_unit_goes_to_the_line_pressed_when_two_share_a_sku(
    main_window, session_factory, packer_logic_factory
):
    items = [_line("NO_SKU", 2, "Lab Sample"), _line("NO_SKU", 2, "Extra nights")]
    widget = _window(main_window, session_factory, packer_logic_factory, items)
    widget.bridge.confirmItem(1)
    assert [r["packed"] for r in widget.bridge.items] == [0, 1]


def test_a_line_without_a_sku_neither_counts_nor_offers_the_button(
    main_window, session_factory, packer_logic_factory
):
    items = [_line("A-1", 1, "Cream"), _line("", 1, "Leaflet")]
    widget = _window(main_window, session_factory, packer_logic_factory, items)
    assert [r["confirm"] for r in widget.bridge.items] == [True, False]
    widget.bridge.confirmItem(0)  # this unit closes the order: it asks first
    assert widget.bridge.items[0]["hand_last"]
    assert widget.bridge.items[0]["packed"] == 0


def test_the_band_drops_undo_once_another_line_changes(
    main_window, session_factory, packer_logic_factory
):
    items = [_line("A-1", 3, "Cream"), _line("B-1", 6, "Soap")]
    widget = _window(main_window, session_factory, packer_logic_factory, items)
    widget.bridge.confirmItem(0)
    widget.bridge.forceItem(1)
    widget.bridge.answerQuestion(True)
    assert widget.bridge.items[1]["packed"] == 6
    assert widget.bridge.feedback["action"] == ""


# Where each hand button sits on the page, by its row.
SPOTS = (
    "Object.fromEntries(Array.from(document.querySelectorAll('#list .hand-one'))"
    ".filter(b => b.offsetParent).map(b => { const r = b.getBoundingClientRect();"
    " return [b.dataset.row, [Math.round(r.x), Math.round(r.y)]]; }))"
)


def _lines(done=()):
    return [
        _row(row=i, sku=f"S-{i}", required=8, packed=8 if i in done else 0,
             state="complete" if i in done else "pending", force=i not in done, hand_on=True)
        for i in range(4)
    ]


@pytest.mark.parametrize("view_name", ["table", "bench", "tiles", "count"])
def test_no_button_moves_between_presses(page, qtbot, view_name):  # noqa: F811
    view, bridge = page
    bridge.set_view(view_name, "")
    bridge.set_items(_lines())
    bridge.set_feedback("Cream — 1 of 8", "success", "A-1", item=True)
    drawn = "document.querySelectorAll('#list .hand-one').length >= 4"
    _until_js(qtbot, view, drawn)
    before = _eval(qtbot, view, SPOTS)
    bridge.set_feedback(
        "A very long product name, the kind a shop writes, 250 ml, twin pack — 1 of 8, by hand",
        "success", "A-1", action="undo", item=True,
    )
    bridge.set_items(_lines(done=(1,)))
    _until_js(qtbot, view, "!document.querySelector('#list .hand-one[data-row=\\'1\\']')")
    after = _eval(qtbot, view, SPOTS)
    assert after == {row: spot for row, spot in before.items() if row != "1"}


def test_big_count_keeps_every_button_on_the_screen(page, qtbot):  # noqa: F811
    view, bridge = page
    view.resize(1366, 708)  # a 768 window less the command bar
    bridge.set_view("count", "")
    bridge.set_items(_lines() + [_row(row=4, sku="S-4", required=30, packed=1, just_changed=True, hand_on=True)])
    bridge.set_feedback("Cream — 1 of 8, by hand", "success", "A-1", action="undo", item=True)
    _until_js(qtbot, view, "document.querySelectorAll('.count-line .hand-one').length === 5")
    assert _eval(
        qtbot, view,
        "Math.max(...Array.from(document.querySelectorAll('.count-line .btn'))"
        ".map(b => b.getBoundingClientRect().bottom))"
        " <= document.getElementById('list').getBoundingClientRect().bottom",
    )


def test_a_press_does_not_scroll_the_list(page, qtbot):  # noqa: F811
    view, bridge = page
    view.resize(1366, 500)
    bridge.set_view("bench", "")
    rows = [_row(row=i, sku=f"S-{i}", packed=1, hand_on=True) for i in range(6)]
    bridge.set_items(rows)
    top = "document.getElementById('list-scroll').scrollTop"
    _until_js(qtbot, view, "document.querySelectorAll('#bench-cards .hand-one').length === 6")
    view.page().runJavaScript(
        "const b = document.querySelectorAll('#bench-cards .hand-one')[5];"
        " b.scrollIntoView({block: 'nearest'}); b.click()"
    )
    before = _eval(qtbot, view, top)
    assert before > 0
    bridge.set_items(rows[:5] + [_row(row=5, sku="S-5", packed=2, just_changed=True, hand_on=True)])
    _until_js(qtbot, view, "document.querySelectorAll('.bench-card--new').length === 1")
    assert _eval(qtbot, view, top) == before


LONG = "An unusually long product name a shop might write, with every variant listed " * 3


def _count_page(mounted, qtbot, size, just_changed):
    view, bridge = mounted
    view.resize(*size)
    bridge.set_view("count", "")
    rows = _lines()
    rows[0] = _row(row=0, sku="S-0", product=LONG, hand_on=True, just_changed=just_changed)
    bridge.set_items(rows)
    bridge.set_feedback(f"{LONG} — 4 of 7, by hand", "success", "S-0", action="undo", item=True)
    _until_js(qtbot, view, "document.querySelectorAll('.count-line .hand-one').length === 4")
    return view, bridge, rows


def _inside(inner, outer):
    return (
        f"Array.from(document.querySelectorAll('{inner}')).every(n => n.getBoundingClientRect().bottom"
        f" <= document.querySelector('{outer}').getBoundingClientRect().bottom + 1)"
    )


@pytest.mark.parametrize("size", [(1366, 708), (1920, 960), (2560, 1250)])
def test_long_names_cut_neither_the_count_nor_the_buttons(page, qtbot, size):  # noqa: F811
    view, _bridge, _rows = _count_page(page, qtbot, size, just_changed=True)
    assert _eval(qtbot, view, _inside(".count-line .btn", "#list"))
    assert _eval(qtbot, view, _inside(".count-line__product", ".count-line"))
    assert _eval(
        qtbot, view,
        "Array.from(document.querySelectorAll('.count-line__product'))"
        ".every(n => n.clientHeight >= n.scrollHeight)",
    )
    assert _eval(qtbot, view, "document.querySelector('.feedback__tail').textContent") == " — 4 of 7, by hand"
    assert _eval(qtbot, view, _inside(".feedback__tail", "#feedback"))
    assert _eval(qtbot, view, _inside(".count-product", ".count-main"))


def test_the_lines_stay_put_when_the_first_number_appears(page, qtbot):  # noqa: F811
    view, bridge, rows = _count_page(page, qtbot, (1366, 610), just_changed=False)  # a tall strip
    before = _eval(qtbot, view, SPOTS)
    rows[0]["just_changed"] = True
    bridge.set_items(rows)
    _until_js(qtbot, view, "document.getElementById('count-num').textContent !== ''")
    assert _eval(qtbot, view, SPOTS) == before
