"""skip_order needs a valid reason and saves it with the skip (skip-order-reason spec)."""

import json

import pytest


def _open_and_scan(logic, order="ORDER-001", sku="SKU-AAA"):
    logic.start_order_packing(order)
    logic.process_sku_scan(sku)


def test_skip_without_a_valid_reason_is_refused(loaded_logic):
    _open_and_scan(loaded_logic)

    with pytest.raises(TypeError):
        loaded_logic.skip_order()
    with pytest.raises(ValueError):
        loaded_logic.skip_order("nope")
    with pytest.raises(ValueError):
        loaded_logic.skip_order("other", " ")

    assert loaded_logic.current_order_number == "ORDER-001"
    assert "ORDER-001" not in loaded_logic.session_packing_state["skipped_orders"]
    assert "ORDER-001" not in loaded_logic.session_packing_state.get("skipped_orders_reasons", {})


def test_a_skip_saves_its_reason(loaded_logic):
    _open_and_scan(loaded_logic)

    loaded_logic.skip_order("other", "  Box crushed ")

    reasons = loaded_logic.session_packing_state["skipped_orders_reasons"]
    assert reasons["ORDER-001"] == {"code": "other", "text": "Box crushed"}


def test_the_reason_survives_a_reload(loaded_logic, packer_logic_factory):
    _open_and_scan(loaded_logic)
    loaded_logic.skip_order("missing_sku")
    loaded_logic._state_writer.flush()

    on_disk = json.loads((loaded_logic.work_dir / "packing_state.json").read_text(encoding="utf-8"))
    assert on_disk["skipped_orders_reasons"] == {"ORDER-001": {"code": "missing_sku", "text": ""}}

    restarted = packer_logic_factory("M", loaded_logic.work_dir)
    assert restarted.session_packing_state["skipped_orders_reasons"]["ORDER-001"] == {
        "code": "missing_sku",
        "text": "",
    }


def test_the_summary_carries_the_reason(loaded_logic):
    _open_and_scan(loaded_logic)
    loaded_logic.skip_order("cancelled")

    summary = loaded_logic.generate_session_summary()
    entry = next(s for s in summary["skipped_orders"] if s["order_number"] == "ORDER-001")
    assert entry["reason"] == {"code": "cancelled", "text": ""}


def test_a_legacy_state_has_no_reasons(session_factory, packer_logic_factory):
    orders = [("ORDER-001", "DHL", [{"sku": "SKU-AAA", "quantity": 2, "product_name": "Widget"}])]
    _session_dir, work_dir, _list_path = session_factory(client_id="M", orders=orders)
    legacy_state = {
        "in_progress": {"ORDER-001": [{"sku": "SKU-AAA", "required": 2, "packed": 1}]},
        "completed_orders": [],
        "skipped_orders": ["ORDER-001"],
    }
    (work_dir / "packing_state.json").write_text(json.dumps(legacy_state), encoding="utf-8")

    logic = packer_logic_factory("M", work_dir)

    assert logic.session_packing_state["skipped_orders_reasons"] == {}
    summary = logic.generate_session_summary()
    entry = next(s for s in summary["skipped_orders"] if s["order_number"] == "ORDER-001")
    assert entry["reason"] is None


def test_a_second_skip_replaces_the_reason(loaded_logic):
    # ORDER-001 has two items, so one scan leaves it open to skip again.
    _open_and_scan(loaded_logic)
    loaded_logic.skip_order("cancelled")

    loaded_logic.start_order_packing("ORDER-001")
    loaded_logic.skip_order("damaged")

    assert loaded_logic.session_packing_state["skipped_orders_reasons"]["ORDER-001"]["code"] == "damaged"


def test_completing_a_skipped_order_drops_its_reason(loaded_logic):
    _open_and_scan(loaded_logic)
    loaded_logic.skip_order("cancelled")
    assert "ORDER-001" in loaded_logic.session_packing_state["skipped_orders_reasons"]

    loaded_logic.start_order_packing("ORDER-001")
    loaded_logic.process_sku_scan("SKU-AAA")
    loaded_logic.process_sku_scan("SKU-BBB")

    assert "ORDER-001" in loaded_logic.session_packing_state["completed_orders"]
    assert "ORDER-001" not in loaded_logic.session_packing_state["skipped_orders_reasons"]
