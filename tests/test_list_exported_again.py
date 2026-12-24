"""The list is exported again in Fulfilment while Packer has it open.

An order must not be finished on the old contents without the packer knowing.
"""

import json
import os
import shutil

import pytest

from packing_tool.packer_logic import normalize_sku

ORDERS = [
    ("ORD-1", "DHL", [
        {"sku": "SKU-A", "quantity": 1, "product_name": "A"},
        {"sku": "SKU-B", "quantity": 1, "product_name": "B"},
    ]),
    ("ORD-2", "DHL", [{"sku": "SKU-C", "quantity": 1, "product_name": "C"}]),
]


@pytest.fixture
def opened(session_factory, packer_logic_factory):
    _session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=ORDERS)
    logic = packer_logic_factory("TESTCL", work_dir)
    logic.load_packing_list_json(list_path)
    return logic, list_path


def export_again(list_path, edit):
    """Rewrite the list the way Fulfilment does: a new file moved over the old one."""
    data = json.loads(list_path.read_text(encoding="utf-8"))
    edit({o["order_number"]: o for o in data["orders"]}, data["orders"])
    temp = list_path.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    stat = list_path.stat()
    os.replace(temp, list_path)
    # A coarse clock must not hide the new file from the test.
    os.utime(list_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


def add_product(by_number, _orders, number="ORD-1", sku="SKU-NEW"):
    by_number[number]["items"].append({"sku": sku, "quantity": 1, "product_name": "New"})


def test_a_product_added_to_the_open_order_stops_it_from_finishing(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-A")
    export_again(list_path, add_product)

    _result, status = logic.process_sku_scan("SKU-B")

    assert status == "LIST_CHANGED"
    assert logic.session_packing_state["completed_orders"] == []
    assert [(r["original_sku"], r["packed"]) for r in logic.current_order_state] == [
        ("SKU-A", 1), ("SKU-B", 1), ("SKU-NEW", 0),
    ]
    assert logic.process_sku_scan("SKU-NEW")[1] == "ORDER_COMPLETE"


def test_hand_confirm_does_not_finish_a_changed_order(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    export_again(list_path, lambda by, o: add_product(by, o, "ORD-2"))

    logic.force_confirm_item(0)

    assert logic.session_packing_state["completed_orders"] == []
    assert logic.list_check.order_changed


def test_resolving_an_extra_does_not_finish_a_changed_order(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-1")
    for sku in ("SKU-A", "SKU-A", "SKU-B"):
        logic.process_sku_scan(sku)
    export_again(list_path, add_product)

    _result, status = logic.remove_extra_item(next(iter(logic.current_extra_items)))

    assert status == "LIST_CHANGED"
    assert logic.session_packing_state["completed_orders"] == []


def test_a_removed_product_is_named_and_the_order_closes_by_its_barcode(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-B")
    export_again(list_path, lambda by, _o: by["ORD-1"]["items"].pop(1))

    assert logic.process_sku_scan("SKU-A")[1] == "LIST_CHANGED"
    assert logic.take_out_to_tell() == {"ORD-1": {"SKU-B": 1}}
    assert logic.close_packed_order()
    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]
    records = logic.completed_orders_metadata[0]["items"]
    assert [(r["sku"], r["row"]) for r in records] == [(normalize_sku("SKU-A"), 0)]


def test_an_open_order_taken_off_the_list_is_not_finished(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-A")
    export_again(list_path, lambda _by, orders: orders.pop(0))

    assert logic.process_sku_scan("SKU-B")[1] == "LIST_CHANGED"
    assert logic.current_order_number is None
    assert logic.list_check.order_dropped
    assert logic.take_out_to_tell() == {"ORD-1": {"SKU-A": 1, "SKU-B": 1}}


def test_a_packed_order_that_gained_a_product_is_reopened(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-C")
    logic.clear_current_order()
    export_again(list_path, lambda by, o: add_product(by, o, "ORD-2"))

    check = logic.refresh_list()

    assert check.status == "changed"
    assert logic.reopened_by_list == ["ORD-2"]


def test_a_new_export_with_the_same_contents_changes_nothing(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    export_again(list_path, lambda by, _o: by["ORD-2"].update(notes="new note"))

    assert logic.process_sku_scan("SKU-C")[1] == "ORDER_COMPLETE"
    assert logic.list_check is None


def test_a_withdrawn_list_finishes_nothing(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    list_path.unlink()

    assert logic.process_sku_scan("SKU-C")[1] == "LIST_CHANGED"
    assert logic.list_check.status == "withdrawn"
    assert logic.session_packing_state["completed_orders"] == []


def test_an_unreachable_folder_lets_the_order_finish_and_says_so(opened):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    shutil.rmtree(list_path.parent)

    assert logic.process_sku_scan("SKU-C")[1] == "ORDER_COMPLETE"
    assert logic.list_check.status == "unverified"


def test_a_slow_share_does_not_hold_the_order(opened, monkeypatch):
    logic, list_path = opened
    logic.start_order_packing("ORD-2")
    release = __import__("threading").Event()
    real_stat = os.stat

    def stuck_stat(path, *args, **kwargs):
        if str(path) == str(list_path):
            release.wait(5)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr("packing_tool.packer_logic.LIST_CHECK_SECONDS", 0.05)
    monkeypatch.setattr("packing_tool.packer_logic.os.stat", stuck_stat)
    try:
        assert logic.process_sku_scan("SKU-C")[1] == "ORDER_COMPLETE"
        assert logic.list_check.status == "unverified"
    finally:
        release.set()


# --- what the packer sees ------------------------------------------------------


@pytest.fixture
def packing(main_window, opened, monkeypatch):
    monkeypatch.setattr("gui.main_window.ORDER_CLEAR_MS", 40)
    logic, list_path = opened
    logic.item_packed.connect(main_window._on_item_packed)
    main_window.logic = logic
    main_window.current_packing_list = "DHL_Orders"
    main_window.current_session_path = str(list_path.parent.parent)
    main_window.current_work_dir = str(list_path.parent.parent / "packing" / "DHL_Orders")
    told = []
    monkeypatch.setattr(
        main_window, "_acknowledge_list_change", lambda body, title="": told.append(body)
    )
    taken_out = []
    monkeypatch.setattr(
        main_window, "_take_out_of_session_info",
        lambda _logic, numbers: taken_out.extend(numbers) or True,
    )
    return main_window, logic, list_path, told, taken_out


def test_the_packer_is_told_and_sees_the_new_line(packing):
    window, logic, list_path, told, _taken_out = packing
    window.on_scanner_input("ORD-1")
    window.on_scanner_input("SKU-A")
    export_again(list_path, add_product)

    window.on_scanner_input("SKU-B")

    assert told == ["Order #ORD-1 has changed. Check every item."]
    assert [r["sku"] for r in window.packer_mode_widget.bridge.items][-1] == "SKU-NEW"
    assert logic.current_order_number == "ORD-1"


def test_removed_units_are_named_and_the_order_barcode_closes_it(packing):
    window, logic, list_path, told, _taken_out = packing
    window.on_scanner_input("ORD-1")
    window.on_scanner_input("SKU-B")
    export_again(list_path, lambda by, _o: by["ORD-1"]["items"].pop(1))
    window.on_scanner_input("SKU-A")
    assert "Take out of the box: SKU-B × 1." in told[0]

    window.on_scanner_input("ORD-1")

    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]


def test_a_reopened_packed_order_is_named_when_the_next_one_is_scanned(packing):
    window, logic, list_path, told, taken_out = packing
    window.on_scanner_input("ORD-2")
    window.on_scanner_input("SKU-C")
    export_again(list_path, lambda by, o: add_product(by, o, "ORD-2"))

    window.on_scanner_input("ORD-1")

    assert taken_out == ["ORD-2"]
    assert "ORD-2" in told[0]
    assert logic.current_order_number == "ORD-1"


def test_a_withdrawn_list_opens_no_order(packing):
    window, logic, list_path, told, _taken_out = packing
    list_path.unlink()

    window.on_scanner_input("ORD-1")

    assert logic.current_order_number is None
    assert len(told) == 1


def test_a_scanners_enter_does_not_close_the_box(main_window, opened, qtbot):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication

    logic, _list_path = opened
    main_window.logic = logic
    seen = []

    def press():
        dialog = QApplication.activeModalWidget()
        qtbot.keyClick(dialog, Qt.Key.Key_Return)
        seen.append(dialog.isVisible())
        dialog.verb_button.click()

    QTimer.singleShot(50, press)
    main_window._acknowledge_list_change("x")

    assert seen == [True]


# --- orders that are not on screen ---------------------------------------------


def test_a_parked_order_names_its_removed_units_when_opened_again(packing):
    window, logic, list_path, told, _taken_out = packing
    window.on_scanner_input("ORD-1")
    window.on_scanner_input("SKU-B")
    logic.skip_order("other", "later")
    export_again(list_path, lambda by, _o: by["ORD-1"]["items"].pop(1))
    window.on_scanner_input("ORD-2")
    window.on_scanner_input("SKU-C")
    assert told == []

    window.on_scanner_input("ORD-1")

    assert told == ["Take out of the box: SKU-B × 1."]


def test_packed_orders_dropped_or_changed_are_named(packing):
    window, _logic, list_path, told, _taken_out = packing
    window.on_scanner_input("ORD-2")
    window.on_scanner_input("SKU-C")
    export_again(list_path, lambda _by, orders: orders.pop(1))

    window.on_scanner_input("ORD-1")

    assert "Packed orders taken off the list: #ORD-2." in told[0]


def test_a_packed_order_with_fewer_units_is_named(packing):
    window, _logic, list_path, told, _taken_out = packing
    for scan in ("ORD-1", "SKU-A", "SKU-B"):
        window.on_scanner_input(scan)
    export_again(list_path, lambda by, _o: by["ORD-1"]["items"].pop(1))

    window.on_scanner_input("ORD-2")

    assert told == ["Packed orders that changed: #ORD-1. Check each parcel."]


def test_a_withdrawn_list_still_shows_the_last_scan(packing):
    window, _logic, list_path, _told, _taken_out = packing
    window.on_scanner_input("ORD-2")
    list_path.unlink()

    window.on_scanner_input("SKU-C")

    assert [r["packed"] for r in window.packer_mode_widget.bridge.items] == [1]


def test_an_order_with_nothing_to_scan_is_not_closed_by_its_barcode(opened):
    logic, list_path = opened
    export_again(list_path, lambda by, _o: by["ORD-2"]["items"][0].update(sku=""))
    logic.refresh_list()
    logic.start_order_packing("ORD-2")

    assert not logic.close_packed_order()


def test_an_export_that_finishes_the_list_says_so(packing, qtbot):
    window, logic, list_path, _told, _taken_out = packing
    done = []
    logic.all_orders_complete.connect(lambda: done.append(True))
    window.on_scanner_input("ORD-2")
    window.on_scanner_input("SKU-C")
    window.on_scanner_input("ORD-1")
    export_again(list_path, lambda _by, orders: orders.pop(0))

    window.on_scanner_input("SKU-A")
    window.on_scanner_input("SKU-B")

    assert done == [True]


def test_a_slow_read_is_used_by_the_next_check(opened, monkeypatch):
    import threading

    logic, list_path = opened
    export_again(list_path, add_product)
    release = threading.Event()
    real_load = json.load

    def slow_load(handle):
        release.wait(5)
        return real_load(handle)

    monkeypatch.setattr("packing_tool.packer_logic.LIST_CHECK_SECONDS", 0.05)
    monkeypatch.setattr("packing_tool.packer_logic.json.load", slow_load)
    assert logic.refresh_list().status == "unverified"
    release.set()
    logic._list_reader.join(5)
    monkeypatch.setattr("packing_tool.packer_logic.json.load", real_load)

    assert logic.refresh_list().status == "changed"


@pytest.mark.parametrize(
    ("break_list", "title"),
    [
        (lambda path: path.unlink(), "The packing list was withdrawn"),
        (lambda path: path.write_text("{not json", encoding="utf-8"), "The packing list cannot be read"),
    ],
)
def test_the_box_is_titled_for_a_withdrawn_or_unreadable_list(
    main_window, opened, monkeypatch, break_list, title
):
    logic, list_path = opened
    main_window.logic = logic
    titles = []
    monkeypatch.setattr(
        "gui.main_window.ConfirmDialog.exec", lambda box: titles.append(box.windowTitle()) or True
    )
    break_list(list_path)

    main_window.on_scanner_input("ORD-1")

    assert titles == [title]
