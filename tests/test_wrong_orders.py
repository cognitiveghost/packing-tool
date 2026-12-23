"""What may be packed (overnight test, 2026-12-23: R1-6, R3-1, R3-2, R3-4)."""

import json

import pytest

from packing_tool.session_manager import SessionManager

TWINS = [{"sku": "AB-1", "quantity": 1, "product_name": "Dash"},
         {"sku": "AB1", "quantity": 1, "product_name": "No dash"}]
CASE = [{"sku": "abc", "quantity": 1, "product_name": "Lower"},
        {"sku": "ABC", "quantity": 1, "product_name": "Upper"}]


@pytest.fixture
def load(session_factory, packer_logic_factory):
    """load(items) -> (logic, list_path, work_dir) for one order "ORD-1"."""

    def _load(items):
        _session, work_dir, list_path = session_factory(orders=[("ORD-1", "DHL", items)])
        logic = packer_logic_factory("M", work_dir)
        logic.load_packing_list_json(list_path)
        return logic, list_path, work_dir

    return _load


def _rewrite(list_path, items):
    data = json.loads(list_path.read_text(encoding="utf-8"))
    data["orders"][0]["items"] = items
    list_path.write_text(json.dumps(data), encoding="utf-8")


def _reopen(packer_logic_factory, work_dir, list_path):
    logic = packer_logic_factory("M", work_dir)
    logic.load_packing_list_json(list_path)
    return logic


def _packed(logic):
    return {r["original_sku"]: r["packed"] for r in logic.current_order_state}


# R1-6 ------------------------------------------------------------------

@pytest.mark.parametrize("items, first, second", [(TWINS, "AB1", "AB-1"), (CASE, "ABC", "abc")])
def test_a_sku_never_counts_for_its_look_alike(load, items, first, second):
    logic, _path, _work = load(items)
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan(first)[1] == "SKU_OK"
    assert logic.process_sku_scan(first)[1] == "SKU_EXTRA"
    assert _packed(logic) == {first: 1, second: 0}
    assert logic.current_extra_items == {first: 1}


def test_a_scan_that_fits_two_look_alikes_is_refused(load):
    logic, _path, _work = load(TWINS)
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan("ab 1")[1] == "SKU_AMBIGUOUS"
    assert _packed(logic) == {"AB-1": 0, "AB1": 0}
    assert logic.matching_skus("ab 1") == ["AB-1", "AB1"]


def test_case_alone_is_forgiven_when_only_one_look_alike_has_those_marks(load):
    logic, _path, _work = load(TWINS)
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan("ab-1")[1] == "SKU_OK"
    assert _packed(logic) == {"AB-1": 1, "AB1": 0}


@pytest.mark.parametrize("scan", ["ab1", "AB 1", "a-b-1"])
def test_one_sku_in_the_order_still_scans_despite_punctuation_and_case(load, scan):
    logic, _path, _work = load([TWINS[0]])
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan(scan)[1] == "ORDER_COMPLETE"


def test_a_mapped_barcode_picks_the_sku_it_names(load):
    logic, _path, _work = load(TWINS)
    logic.set_sku_map({"5900001": "AB1"})
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan("5900001")[1] == "SKU_OK"
    assert _packed(logic) == {"AB-1": 0, "AB1": 1}


def test_a_list_rewrite_does_not_move_a_count_between_look_alikes(load, packer_logic_factory):
    logic, list_path, work_dir = load(TWINS)
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("AB1")
    logic.save_state()
    _rewrite(list_path, [{**TWINS[0], "quantity": 2}, TWINS[1]])

    again = _reopen(packer_logic_factory, work_dir, list_path)
    again.start_order_packing("ORD-1")

    assert _packed(again) == {"AB-1": 0, "AB1": 1}


# R3-2 ------------------------------------------------------------------

A = {"sku": "SKU-A", "quantity": 2, "product_name": "A"}
B = {"sku": "SKU-B", "quantity": 1, "product_name": "B"}


def _pack_and_save(logic, *scans):
    logic.start_order_packing("ORD-1")
    for scan in scans:
        logic.process_sku_scan(scan)
    logic.clear_current_order()
    logic.save_state()


@pytest.mark.parametrize("new_items, waiting", [
    ([A, B], {"SKU-A": 0, "SKU-B": 1}),
    ([{**A, "quantity": 3}], {"SKU-A": 1}),
])
def test_an_item_added_to_a_packed_order_must_be_scanned(load, packer_logic_factory, new_items, waiting):
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    _rewrite(list_path, new_items)

    again = _reopen(packer_logic_factory, work_dir, list_path)

    assert again.session_packing_state["completed_orders"] == []
    assert again.list_changes == {"packed_reopened": 1}
    assert again.reopened_by_list == ["ORD-1"]
    assert not again.all_orders_packed()
    again.start_order_packing("ORD-1")
    assert {r["original_sku"]: r["required"] - r["packed"]
            for r in again.current_order_state} == waiting
    status = [again.process_sku_scan(sku)[1] for sku, n in waiting.items() for _ in range(n)]
    assert status[-1] == "ORDER_COMPLETE"
    assert again.completed_orders_metadata[-1]["items_count"] == sum(i["quantity"] for i in new_items)


def test_it_stays_reopened_when_the_list_is_closed_without_a_scan(load, packer_logic_factory):
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    _rewrite(list_path, [A, B])
    _reopen(packer_logic_factory, work_dir, list_path).save_state()

    third = _reopen(packer_logic_factory, work_dir, list_path)

    assert third.session_packing_state["completed_orders"] == []
    third.start_order_packing("ORD-1")
    assert _packed(third) == {"SKU-A": 2, "SKU-B": 0}


@pytest.mark.parametrize("new_items", [[A], [{**A, "quantity": 1}], [{**A, "sku": "sku a"}]])
def test_a_packed_order_with_nothing_added_stays_packed(load, packer_logic_factory, new_items):
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    _rewrite(list_path, new_items)

    again = _reopen(packer_logic_factory, work_dir, list_path)

    assert again.session_packing_state["completed_orders"] == ["ORD-1"]
    assert again.list_changes == {}


@pytest.mark.parametrize("new_items, reopened", [([A], False), ([A, B], True)])
def test_an_order_packed_by_the_current_version_is_checked_from_its_scans(
    load, packer_logic_factory, new_items, reopened
):
    """Saved before orders recorded their lines."""
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    state_file = work_dir / "packing_state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    for order in state["completed"]:
        order.pop("lines", None)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    _rewrite(list_path, new_items)

    again = _reopen(packer_logic_factory, work_dir, list_path)

    assert (again.session_packing_state["completed_orders"] == []) is reopened


def test_a_packed_order_with_no_record_of_its_items_is_left_alone(load, packer_logic_factory):
    _logic, list_path, work_dir = load([A])
    state = {"version": "1.3.0", "completed": ["ORD-1"], "in_progress": {}}
    (work_dir / "packing_state.json").write_text(json.dumps(state), encoding="utf-8")
    _rewrite(list_path, [A, B])

    again = _reopen(packer_logic_factory, work_dir, list_path)

    assert again.session_packing_state["completed_orders"] == ["ORD-1"]


# R3-1 and R3-4, through the window -------------------------------------

@pytest.fixture
def start(main_window, session_factory, monkeypatch):
    """A list in TESTCL with no work folder yet; start(status=None) presses Start packing."""
    session_dir, work_dir, list_path = session_factory(
        client_id="TESTCL", orders=[("ORD-1", "DHL", [A])]
    )
    work_dir.rmdir()
    work_dir.parent.rmdir()
    failures = []
    monkeypatch.setattr(
        main_window, "_show_start_failure", lambda *args: failures.append(args)
    )

    def _start(status=None, work=None):
        if status is not None:
            (session_dir / "session_info.json").write_text(
                json.dumps({"session_id": session_dir.name, "status": status}), encoding="utf-8"
            )
        main_window._start_or_resume_from_browser(
            "TESTCL", "DHL_Orders", session_dir, list_path, work_dir=work
        )
        return failures

    _start.session_dir, _start.work_dir, _start.list_path = session_dir, work_dir, list_path
    yield _start
    if main_window.logic:
        main_window.heartbeat_timer.stop()
        main_window.logic.close()


def test_a_withdrawn_list_leaves_no_work_folder(main_window, start):
    """Fulfilment reads the folder as "started" and stops withdrawing the list."""
    start.list_path.unlink()

    failures = start()

    assert len(failures) == 1
    assert main_window.logic is None
    assert not start.work_dir.exists()


@pytest.mark.parametrize("broken", ["{not json", '{"orders": [{"items": []}]}'])
def test_a_list_that_fails_to_load_leaves_no_work_folder(main_window, start, broken):
    start.list_path.write_text(broken, encoding="utf-8")

    failures = start()

    assert len(failures) == 1
    assert not start.work_dir.exists()


def test_a_failed_start_keeps_a_work_folder_that_has_files(main_window, start):
    start.work_dir.mkdir(parents=True)
    (start.work_dir / "packing_state.json").write_text("{broken", encoding="utf-8")

    failures = start()

    assert len(failures) == 1
    assert (start.work_dir / "packing_state.json").read_text(encoding="utf-8") == "{broken"


@pytest.mark.parametrize("status", ["abandoned", "archived"])
@pytest.mark.parametrize("resume", [False, True])
def test_a_session_closed_off_in_fulfilment_cannot_be_packed(main_window, start, status, resume):
    if resume:
        start.work_dir.mkdir(parents=True)

    failures = start(status, work=start.work_dir if resume else None)

    assert len(failures) == 1
    assert "Active" in failures[0][1]
    assert main_window.logic is None
    assert start.work_dir.exists() is resume
    assert not (start.work_dir / ".session.lock").exists()


@pytest.mark.parametrize("status", ["active", "completed", None])
def test_other_statuses_open_as_before(main_window, start, status):
    failures = start(status)

    assert failures == []
    assert main_window.logic is not None


def test_a_reopened_order_is_taken_out_of_what_fulfilment_reads_as_packed(main_window, start):
    start("active")
    logic = main_window.logic
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-A")
    logic.process_sku_scan("SKU-A")
    logic.clear_current_order()
    main_window.end_session()
    info_file = start.session_dir / "session_info.json"
    assert json.loads(info_file.read_text(encoding="utf-8"))[
        "packing_progress"]["DHL_Orders"]["completed_orders"] == ["ORD-1"]
    _rewrite(start.list_path, [A, B])

    start(work=start.work_dir)

    block = json.loads(info_file.read_text(encoding="utf-8"))["packing_progress"]["DHL_Orders"]
    assert block["completed_orders"] == []
    assert block["status"] == "in_progress"


def test_confirm_on_a_look_alike_line_packs_that_line_despite_a_mapping(load):
    logic, _path, _work = load(TWINS)
    logic.set_sku_map({"AB1": "AB-1"})
    logic.start_order_packing("ORD-1")

    assert logic.process_sku_scan("AB1", "manual")[1] == "SKU_OK"
    assert _packed(logic) == {"AB-1": 0, "AB1": 1}


def test_an_added_item_taken_off_again_leaves_the_order_packed(load, packer_logic_factory):
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    _rewrite(list_path, [A, B])
    _reopen(packer_logic_factory, work_dir, list_path).save_state()
    _rewrite(list_path, [A])

    third = _reopen(packer_logic_factory, work_dir, list_path)

    assert third.session_packing_state["completed_orders"] == ["ORD-1"]
    assert third.session_packing_state["in_progress"] == {}
    assert third.restored_by_list == ["ORD-1"]
    assert third.completed_orders_metadata[-1]["items_count"] == 2


def test_it_stays_open_once_a_new_item_was_scanned(load, packer_logic_factory):
    logic, list_path, work_dir = load([A])
    _pack_and_save(logic, "SKU-A", "SKU-A")
    _rewrite(list_path, [A, {**B, "quantity": 2}])
    second = _reopen(packer_logic_factory, work_dir, list_path)
    _pack_and_save(second, "SKU-B")
    _rewrite(list_path, [A])

    third = _reopen(packer_logic_factory, work_dir, list_path)

    assert third.session_packing_state["completed_orders"] == []


def test_a_failed_removal_from_session_info_is_tried_again(main_window, start, monkeypatch):
    start("active")
    logic = main_window.logic
    logic.start_order_packing("ORD-1")
    logic.process_sku_scan("SKU-A")
    logic.process_sku_scan("SKU-A")
    logic.clear_current_order()
    main_window.end_session()
    _rewrite(start.list_path, [A, B])
    real = SessionManager.remove_packed_order

    def busy(*_args):
        raise OSError("held")

    monkeypatch.setattr(SessionManager, "remove_packed_order", busy)
    start(work=start.work_dir)
    main_window.end_session()
    monkeypatch.setattr(SessionManager, "remove_packed_order", real)

    start(work=start.work_dir)

    info = json.loads((start.session_dir / "session_info.json").read_text(encoding="utf-8"))
    assert info["packing_progress"]["DHL_Orders"]["completed_orders"] == []


# Barcodes that carry the order number as written (Fulfilment #416) ------

@pytest.fixture
def orders(session_factory, packer_logic_factory):
    def _load(*numbers):
        _session, work_dir, list_path = session_factory(
            orders=[(number, "DHL", [A]) for number in numbers]
        )
        logic = packer_logic_factory("M", work_dir)
        logic.load_packing_list_json(list_path)
        return logic

    return _load


@pytest.mark.parametrize("scan", ["#1002.1", "1002.1", "#100 21", "#10/021"])
def test_a_number_with_a_separator_does_not_open_the_order_without_it(orders, scan):
    logic = orders("#10021")

    assert logic.start_order_packing(scan)[1] == "ORDER_NOT_FOUND"
    assert logic.matched_order(scan) is None


@pytest.mark.parametrize("number, scan", [
    ("#1002.1", "#1002.1"), ("#1002.1", "1002.1"), ("#1002.1", "#10021"),
    ("#10021", "#10021\r"), ("Test Order", "TestOrder"), ("Test Order", "Test Order"),
])
def test_a_scan_still_opens_the_order_it_names(orders, number, scan):
    logic = orders(number)

    assert logic.start_order_packing(scan)[1] == "ORDER_LOADED"
