"""Small defects left from the Windows test rounds (2026-12-23)."""

from unittest.mock import MagicMock

import pytest

from packing_tool.progress_publisher import ProgressPublisher
from tests.test_packer_scan_routing import _feedback, _scan, packing  # noqa: F401


@pytest.fixture
def held(packing, monkeypatch):  # noqa: F811
    """ORD-1 just packed and still on screen."""
    monkeypatch.setattr("gui.main_window.ORDER_CLEAR_MS", 60_000)
    window, logic = packing
    _scan(window, "ORD-1", "SKU-A", "SKU-B")
    return window, logic


def test_the_next_order_opens_while_the_packed_one_is_on_screen(held):
    window, logic = held
    widget = window.packer_mode_widget
    assert widget.scanner_input.isEnabled()
    assert not widget.skip_order_button.isEnabled()
    _scan(window, "ORD-2")
    assert logic.current_order_number == "ORD-2"
    assert widget.skip_order_button.isEnabled()


def test_a_wrong_scan_during_the_hold_keeps_its_message(held):
    window, logic = held
    _scan(window, "NOPE-9")
    assert _feedback(window) == ("No order matches NOPE-9", "danger")
    assert window.packer_mode_widget.bridge.items == []
    assert logic.current_order_number is None


def test_rescanning_the_open_order_says_it_is_open(packing):  # noqa: F811
    window, logic = packing
    _scan(window, "ORD-1", "ORD-1")
    assert _feedback(window) == ("Order ORD-1 is already open", "info")
    assert logic.current_order_number == "ORD-1"


def test_another_orders_item_is_not_called_unknown(packing):  # noqa: F811
    window, _logic = packing
    _scan(window, "ORD-1", "SKU-C")
    assert _feedback(window) == ("SKU-C is not in this order", "danger")


def test_an_item_on_no_order_is_still_unknown(packing):  # noqa: F811
    window, _logic = packing
    _scan(window, "ORD-1", "ZZZ")
    assert _feedback(window) == ("Unknown SKU ZZZ — scan again or map it", "danger")


@pytest.mark.parametrize("broken", ["metadata", "registry"])
def test_a_failed_publish_is_reported_to_the_writer(broken):
    sessions, registry = MagicMock(), MagicMock()
    if broken == "metadata":
        sessions.update_session_metadata.return_value = False
    else:
        registry.update_session_progress.side_effect = OSError("share gone")
    publisher = ProgressPublisher(sessions, registry, "M", "/s/1", "DHL", sync_mode=True)
    publisher.publish(["1"], 0)
    assert publisher._writer.has_unsaved()

    sessions.update_session_metadata.return_value = None
    registry.update_session_progress.side_effect = None
    publisher.publish(["1", "2"], 0)
    assert not publisher._writer.has_unsaved()


@pytest.mark.parametrize("owner, written", [(False, 1), (True, 2)])
def test_a_publish_after_a_failure_checks_who_owns_the_list(owner, written):
    sessions = MagicMock()
    sessions.update_session_metadata.return_value = False
    publisher = ProgressPublisher(
        sessions, None, "M", "/s/1", "DHL", sync_mode=True, may_write=lambda: owner
    )
    publisher.publish(["1"], 0)
    publisher.publish(["1"], 0)
    assert sessions.update_session_metadata.call_count == written


def test_closing_does_not_try_a_failed_publish_again():
    sessions = MagicMock()
    sessions.update_session_metadata.return_value = False
    publisher = ProgressPublisher(sessions, None, "M", "/s/1", "DHL")
    publisher.publish(["1"], 0)
    publisher.close()
    assert sessions.update_session_metadata.call_count == 1


def test_the_hold_timer_keeps_a_half_arrived_scan(held):
    window, _logic = held
    widget = window.packer_mode_widget
    widget.scanner_input.setText("ORD")
    widget.clear_screen()
    assert widget.scanner_input.text() == "ORD"


@pytest.mark.parametrize("quantity", [0, -2])
def test_a_line_with_no_quantity_has_nothing_to_pack(
    quantity, main_window, session_factory, packer_logic_factory
):
    orders = [("ORD-9", "DHL", [
        {"sku": "SKU-Z", "quantity": quantity, "product_name": "Z"},
        {"sku": "SKU-A", "quantity": 1, "product_name": "A"},
    ])]
    _session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=orders)
    logic = packer_logic_factory("TESTCL", work_dir)
    logic.load_packing_list_json(list_path)
    main_window.logic = logic
    main_window.current_packing_list = "DHL_Orders"
    _scan(main_window, "ORD-9")
    row = main_window.packer_mode_widget.bridge.items[0]
    assert (row["required"], row["state"], row["confirm"]) == (0, "complete", False)
    assert logic.session_item_counts() == (0, 1)
    _scan(main_window, "SKU-A")
    assert "ORD-9" in logic.session_packing_state["completed_orders"]
