"""A list is complete only when every order is packed, and Keep is remembered."""

from datetime import UTC, datetime
from pathlib import Path

from gui.packer_bridge import waiting_payload
from gui.sessions_payload import _packed_order
from shared import i18n

ROOT = Path(__file__).resolve().parent.parent


def _count_signals(logic):
    seen = []
    logic.all_orders_complete.connect(lambda: seen.append(True))
    return seen


def test_a_skipped_order_holds_the_list_open(loaded_logic):
    seen = _count_signals(loaded_logic)
    loaded_logic.start_order_packing("ORDER-001")
    loaded_logic.skip_order("cancelled")
    loaded_logic.start_order_packing("ORDER-002")
    loaded_logic.process_sku_scan("SKU-CCC")
    loaded_logic.clear_current_order()

    assert not seen
    overview = loaded_logic.waiting_overview()
    assert overview["left"] == 0
    assert [entry["order"] for entry in overview["back"]] == ["ORDER-001"]

    loaded_logic.start_order_packing("ORDER-001")
    for sku in ("SKU-AAA", "SKU-AAA", "SKU-BBB"):
        loaded_logic.process_sku_scan(sku)
    assert seen == [True]


def test_the_waiting_screen_offers_to_end_only_when_only_skipped_are_left():
    overview = {"left": 0, "couriers": [], "back": [
        {"order": "ORDER-001", "started": False, "reason": None}], "last": None}
    assert waiting_payload(overview)["canEnd"] is True
    assert waiting_payload({**overview, "left": 1})["canEnd"] is False
    assert waiting_payload({**overview, "back": []})["canEnd"] is True


def _pack_with_an_extra(logic):
    logic.start_order_packing("ORDER-001")
    for sku in ("SKU-AAA", "SKU-AAA", "SKU-AAA", "SKU-BBB"):
        logic.process_sku_scan(sku)


def test_keep_is_recorded_and_remove_is_not(loaded_logic):
    _pack_with_an_extra(loaded_logic)
    loaded_logic.confirm_keep_extra("skuaaa")
    assert loaded_logic.completed_orders_metadata[0]["kept_extras"] == {"SKU-AAA": 1}
    assert loaded_logic.end_check()["kept"] == ["ORDER-001"]


def test_remove_records_nothing_kept(loaded_logic):
    _pack_with_an_extra(loaded_logic)
    loaded_logic.remove_extra_item("skuaaa")
    assert "kept_extras" not in loaded_logic.completed_orders_metadata[0]
    assert loaded_logic.end_check()["kept"] == []


def test_kept_extras_survive_a_skip_and_a_restart(packer_logic_factory, session_factory):
    orders = [("ORDER-X", "DHL", [
        {"sku": "SKU-1", "quantity": 1, "product_name": "A"},
        {"sku": "SKU-2", "quantity": 1, "product_name": "B"},
    ])]
    _session_dir, work_dir, list_path = session_factory(client_id="M", orders=orders)
    logic = packer_logic_factory("M", work_dir)
    logic.load_packing_list_json(list_path)
    logic.start_order_packing("ORDER-X")
    logic.process_sku_scan("SKU-1")
    logic.process_sku_scan("SKU-1")
    logic.confirm_keep_extra("sku1")
    logic.skip_order("cancelled")
    assert logic.end_check()["kept"] == ["ORDER-X"]
    assert logic.save_state()

    again = packer_logic_factory("M", work_dir)
    again.load_packing_list_json(list_path)
    again.start_order_packing("ORDER-X")
    again.process_sku_scan("SKU-2")
    assert again.completed_orders_metadata[0]["kept_extras"] == {"SKU-1": 1}

    third = packer_logic_factory("M", work_dir)
    third.load_packing_list_json(list_path)
    assert third.completed_orders_metadata[0]["kept_extras"] == {"SKU-1": 1}


def test_session_details_shows_what_was_kept():
    order = {"order_number": "#1", "items": [], "kept_extras": {"SKU-AAA": 2}}
    row = _packed_order(order, datetime.now(UTC))
    assert any(flag["label"] == "2 kept" for flag in row["flags"])
    assert any(item["name"].startswith("SKU-AAA · ") and item["count"] == "×2" for item in row["items"])
    assert row["check"]


def test_minus_takes_the_kept_extra_out_before_a_packed_unit(loaded_logic):
    loaded_logic.start_order_packing("ORDER-001")
    for sku in ("SKU-AAA", "SKU-AAA", "SKU-AAA"):
        loaded_logic.process_sku_scan(sku)
    loaded_logic.confirm_keep_extra("skuaaa")
    result, status = loaded_logic.cancel_item_scan(0)
    assert (status, result["packed"]) == ("KEPT_TAKEN_OUT", 2)
    assert loaded_logic.current_order_kept_extras == {}
    assert loaded_logic.cancel_item_scan(0)[1] == "ITEM_DECREMENTED"


def test_keep_on_a_line_taken_back_to_short_records_nothing(loaded_logic):
    loaded_logic.start_order_packing("ORDER-001")
    for sku in ("SKU-AAA", "SKU-AAA", "SKU-AAA"):
        loaded_logic.process_sku_scan(sku)
    loaded_logic.cancel_item_scan(0)
    loaded_logic.confirm_keep_extra("skuaaa")
    assert loaded_logic.current_order_kept_extras == {}


def test_one_kept_unit_is_singular_in_bulgarian():
    order = {"order_number": "#1", "items": [], "kept_extras": {"SKU-AAA": 1}}
    i18n.set_language("bg", i18n.catalogue_files(ROOT, "bg"))
    try:
        row = _packed_order(order, datetime.now(UTC))
    finally:
        i18n.set_language("en", [])
    assert any(flag["label"] == "1 оставен" for flag in row["flags"])
