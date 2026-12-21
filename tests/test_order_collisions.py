"""Two orders whose numbers scan the same: warned at load, the scan refused."""

import pytest

ORDERS = [
    ("#1001", "DHL", [{"sku": "SKU-1", "quantity": 1, "product_name": "One"}]),
    ("1001", "DHL", [{"sku": "SKU-2", "quantity": 1, "product_name": "Two"}]),
    ("1002", "DHL", [{"sku": "SKU-3", "quantity": 1, "product_name": "Three"}]),
]


@pytest.fixture
def logic(packer_logic_factory, session_factory):
    _session_dir, work_dir, list_path = session_factory(client_id="M", orders=ORDERS)
    logic = packer_logic_factory("M", work_dir)
    logic.load_packing_list_json(list_path)
    return logic


def test_the_collision_is_listed_at_load(logic):
    assert logic.order_collisions() == [["#1001", "1001"]]


@pytest.mark.parametrize("scan", ["1001", "#1001"])
def test_a_scan_that_could_mean_either_is_refused(logic, scan):
    assert logic.start_order_packing(scan) == (None, "ORDER_AMBIGUOUS")
    assert logic.current_order_number is None
    assert logic.session_packing_state["in_progress"] == {}


def test_other_orders_open_and_a_colliding_barcode_still_reads_as_an_order(logic):
    assert logic.start_order_packing("1002")[1] == "ORDER_LOADED"
    assert logic.process_sku_scan("1001")[1] == "ORDER_BARCODE"


def test_the_window_shows_the_warning_and_the_refusal(main_window, logic):
    main_window.logic = logic
    main_window._open_packer_document()
    widget = main_window.packer_mode_widget
    assert "#1001, 1001" in widget.bridge.collisions

    main_window.on_scanner_input("1001")
    assert "#1001, 1001 scan as the same number" in widget.bridge.feedback["text"]
    assert logic.current_order_number is None

    widget.reset_for_new_session()
    assert widget.bridge.collisions == ""
    main_window.logic = None
