"""Reopening a packed order, and crediting each order to who packed it."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from test_save_retry import open_list, share  # noqa: F401 -- fixtures

from gui.main_window import end_check_dialog, end_check_text
from gui.sessions_payload import _row, details_payload, is_fully_packed
from packing_tool.session_stats import orders_by_worker
from packing_tool.worker_manager import WorkerProfile


def _info(window):
    path = f"{window.current_session_path}/session_info.json"
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _published(window):
    window.session_manager.update_session_metadata(
        window.current_session_path, "DHL_Orders", "completed", completed_orders=["ORD-1"]
    )


@pytest.fixture
def confirmed(monkeypatch):
    asked = []
    answer = {"value": True}
    monkeypatch.setattr(
        "gui.main_window.ConfirmDialog.ask", lambda *_a, **kwargs: asked.append(kwargs) or answer["value"]
    )
    return asked, answer


# --- reopen ------------------------------------------------------------------


def test_scanning_a_packed_order_offers_to_reopen_it(open_list):  # noqa: F811
    window, _logic = open_list
    window.on_scanner_input("ORD-1")
    assert window.packer_mode_widget.bridge.feedback["action"] == "reopen"
    window.on_scanner_input("NOPE")
    assert window.packer_mode_widget.bridge.feedback["action"] == ""


def test_reopening_takes_the_order_out_for_shopify_too(open_list, confirmed):  # noqa: F811
    window, logic = open_list
    assert window.lock_manager.acquire_lock("TESTCL", Path(window.current_work_dir))[0]
    _published(window)
    window.on_scanner_input("ORD-1")

    window.packer_mode_widget.bridge.reopenOrder()

    block = _info(window)["packing_progress"]["DHL_Orders"]
    assert block["completed_orders"] == []
    assert block["status"] == "in_progress"
    assert logic.session_packing_state["completed_orders"] == []
    assert logic.completed_orders_metadata == []
    _items, status = logic.start_order_packing("ORD-1")
    assert status == "ORDER_LOADED"
    assert [row["packed"] for row in logic.current_order_state] == [0]


def test_saying_no_changes_nothing(open_list, confirmed):  # noqa: F811
    window, logic = open_list
    _published(window)
    confirmed[1]["value"] = False
    window.on_scanner_input("ORD-1")

    window.packer_mode_widget.bridge.reopenOrder()

    assert _info(window)["packing_progress"]["DHL_Orders"]["completed_orders"] == ["ORD-1"]
    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]


def test_an_order_stays_packed_when_shopify_cannot_be_told(open_list, confirmed, monkeypatch):  # noqa: F811
    window, logic = open_list
    _published(window)

    def _down(*_args):
        raise OSError("share is down")

    monkeypatch.setattr(window.session_manager, "remove_packed_order", _down)
    window.on_scanner_input("ORD-1")

    window.packer_mode_widget.bridge.reopenOrder()

    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]
    assert window.packer_mode_widget.bridge.feedback["role"] == "danger"


def test_a_list_taken_over_is_not_reopened(open_list, confirmed, monkeypatch):  # noqa: F811
    window, logic = open_list
    _published(window)
    monkeypatch.setattr(window.lock_manager, "owns_lock", lambda *_a: False)
    window.on_scanner_input("ORD-1")

    window.packer_mode_widget.bridge.reopenOrder()

    assert _info(window)["packing_progress"]["DHL_Orders"]["completed_orders"] == ["ORD-1"]
    assert logic.session_packing_state["completed_orders"] == ["ORD-1"]


def test_an_order_counted_once_is_not_counted_again_after_reopening(open_list, confirmed):  # noqa: F811
    _window, logic = open_list
    logic.stats_recorded_orders = ["ORD-1"]
    assert logic.reopen_order("ORD-1") is True
    assert logic.stats_recorded_orders == ["ORD-1"]
    assert logic.reopen_order("ORD-1") is False


def test_a_finished_list_offers_reopen_on_its_details():
    entry = {"session_id": "s", "packing_list_name": "a", "status": "completed", "work_dir": "w"}
    assert details_payload(entry)["canReopen"] is True
    assert details_payload(entry, open_key="x|y")["canReopen"] is False
    assert details_payload(entry, server_down=True)["canReopen"] is False
    assert details_payload({**entry, "status": "incomplete"})["canReopen"] is False


# --- worker credit -----------------------------------------------------------


def test_orders_group_by_who_packed_them():
    orders = [
        {"order_number": "1", "worker_id": "a", "worker_name": "Ana", "items_count": 2, "duration_seconds": 30},
        {"order_number": "2", "worker_id": "b", "worker_name": "Boris", "items_count": 1, "duration_seconds": 10},
        {"order_number": "3", "items_count": 4},
    ]
    groups = orders_by_worker(orders, "b", "Boris")
    assert [(g["worker_id"], g["orders"], g["items"], g["seconds"]) for g in groups] == [
        ("a", 1, 2, 30),
        ("b", 2, 5, 10),
    ]


def test_each_packer_is_credited_and_not_whoever_ends(open_list, monkeypatch):  # noqa: F811
    window, logic = open_list
    logic.completed_orders_metadata[0].update(worker_id="ana", worker_name="Ana")
    logic.set_worker("boris", "Boris")
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-2")
    logic.clear_current_order()
    logic.set_worker("vera", "Vera")
    window.current_worker_id, window.current_worker_name = "vera", "Vera"
    recorded, credited = [], []
    monkeypatch.setattr(
        window.stats_manager, "record_packing",
        lambda **kw: recorded.append((kw["worker_id"], kw["orders_count"])),
    )
    monkeypatch.setattr(
        window.worker_manager, "update_worker_stats",
        lambda **kw: credited.append((kw["worker_id"], kw["orders"])),
    )
    summary_path = f"{window.current_work_dir}/session_summary.json"

    window.end_session()

    assert recorded == credited == [("ana", 1), ("boris", 1)]
    with open(summary_path, encoding="utf-8") as handle:
        summary = json.load(handle)
    assert [w["worker_id"] for w in summary["workers"]] == ["ana", "boris"]
    assert summary["worker_id"] != "vera"


def test_the_worker_survives_a_restart(open_list, packer_logic_factory):  # noqa: F811
    window, logic = open_list
    logic.completed_orders_metadata[0].update(worker_id="ana", worker_name="Ana")
    logic.save_state()
    again = packer_logic_factory("TESTCL", window.current_work_dir)
    again.load_packing_list_json(f"{window.current_session_path}/packing_lists/DHL_Orders.json")
    assert again.completed_orders_metadata[0]["worker_name"] == "Ana"


# --- end-of-session check ----------------------------------------------------


def test_the_check_lists_what_is_left_and_what_was_confirmed_by_hand(open_list):  # noqa: F811
    _window, logic = open_list
    assert logic.end_check()["unpacked"] == ["ORD-2"]
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("NOPE")
    logic.process_sku_scan("SKU-2", "manual")

    assert logic.end_check() == {
        "unpacked": [], "skipped": [], "manual": ["ORD-2"], "extra": [], "unknown": ["ORD-2"],
    }


def test_a_skipped_order_is_listed_once(open_list):  # noqa: F811
    _window, logic = open_list
    logic.start_order_packing("ORD-2")
    logic.skip_order("other", "no stock")
    found = logic.end_check()
    assert (found["unpacked"], found["skipped"]) == ([], ["ORD-2"])


def test_back_to_packing_keeps_the_session(open_list, monkeypatch):  # noqa: F811
    window, logic = open_list
    bodies = []
    monkeypatch.setattr(window, "_ask_end", lambda body: bodies.append(body) or False)

    window.end_session()

    assert window.logic is logic
    assert bodies == ["Not packed (1): #ORD-2"]


def test_a_clean_list_ends_without_asking(open_list, end_check_asked):  # noqa: F811
    window, logic = open_list
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-2")
    logic.clear_current_order()

    window.end_session()

    assert window.logic is None
    assert end_check_asked == []


def test_a_long_list_of_orders_is_cut():
    text = end_check_text({"unpacked": [str(n) for n in range(12)]})
    assert text.startswith("Not packed (12): #0, ")
    assert text.endswith("#7 and 4 more")
    assert end_check_text({"unpacked": []}) == ""


def test_the_check_box_is_tall_enough_for_wrapped_lines(main_window):
    numbers = [str(100000 + n) for n in range(8)]
    body = end_check_text({"unpacked": numbers, "skipped": numbers, "manual": numbers})
    dialog = end_check_dialog(main_window, body)
    dialog.show()
    label = dialog.body_label
    assert label.height() >= label.heightForWidth(label.width())
    assert dialog.cancel_button.isDefault()
    dialog.close()


# --- found on the Windows test build -----------------------------------------


def test_item_progress_counts_the_whole_list(open_list):  # noqa: F811
    window, logic = open_list
    total = sum(int(float(i["Quantity"])) for o in logic.orders_data.values() for i in o["items"])
    first = sum(int(float(i["Quantity"])) for i in logic.orders_data["ORD-1"]["items"])
    window._open_packer_document()
    progress = window.packer_mode_widget.bridge.progress
    assert (progress["items_packed"], progress["items_total"]) == (first, total)


def test_a_worker_without_created_at_still_loads():
    worker = WorkerProfile.from_dict({"id": "worker_001", "name": "Ana"})
    assert (worker.name, worker.created_at) == ("Ana", "")


# --- review findings ---------------------------------------------------------


def test_back_to_packing_after_the_last_order_turns_the_scanner_on(open_list, monkeypatch):  # noqa: F811
    window, logic = open_list
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-2", "manual")
    logic.clear_current_order()
    widget = window.packer_mode_widget
    widget.show_session_complete({"title": "Done", "body": ""})
    monkeypatch.setattr(window, "_ask_end", lambda _body: False)

    window.end_session()

    assert widget.scanner_input.isEnabled()


def test_a_takeover_while_the_check_is_open_writes_nothing(open_list, monkeypatch):  # noqa: F811
    window, logic = open_list
    monkeypatch.setattr(window, "_ask_end", lambda _body: logic.stop_writing() or True)

    window.end_session()

    assert not (Path(window.current_work_dir) / "reports" / "packing_completed.xlsx").exists()
    assert window.logic is logic


@pytest.mark.parametrize(("status", "done", "expected"), [
    ("completed", 2, True), ("abandoned", 2, True), ("abandoned", 1, False), ("paused", 2, False),
])
def test_a_finished_list_left_open_can_still_be_reopened(status, done, expected):
    entry = {"status": status, "completed_orders": done, "total_orders": 2}
    assert is_fully_packed(entry) is expected


# --- second Windows test -----------------------------------------------------


def _finish(logic):
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-2")
    logic.clear_current_order()


def test_a_finished_list_can_be_opened_and_an_order_reopened(open_list, qtbot):  # noqa: F811
    window, logic = open_list
    _finish(logic)
    widget = window.packer_mode_widget
    widget.show_session_complete({"title": "Done", "body": ""})
    window._push_pages()
    assert window.packer_mode_button.isEnabled()

    window.switch_to_packer_mode()
    qtbot.waitUntil(lambda: window.stacked_widget.currentWidget() is widget)

    assert widget.scanner_input.isEnabled()
    window.on_scanner_input("ORD-1")
    assert widget.bridge.feedback["action"] == "reopen"


def test_a_skipped_order_taken_by_someone_else_is_timed_from_then(open_list):  # noqa: F811
    _window, logic = open_list
    logic.set_worker("worker_001", "Ana")
    logic.start_order_packing("ORD-2")
    logic.current_order_start_time = "2020-01-01T10:00:00+00:00"
    logic.skip_order("other", "no stock")
    logic.set_worker("worker_002", "Boris")
    logic.start_order_packing("ORD-2")
    logic.process_sku_scan("SKU-2")

    taken = [o for o in logic.completed_orders_metadata if o["order_number"] == "ORD-2"]
    assert taken[0]["duration_seconds"] < 60


def test_time_a_packed_list_lay_closed_is_not_counted(open_list, packer_logic_factory):  # noqa: F811
    _window, logic = open_list
    _finish(logic)
    logic.save_state()
    path = Path(logic._get_state_file_path())
    state = json.loads(path.read_text(encoding="utf-8"))
    state["started_at"] = "2020-01-01T10:00:00+00:00"
    state["last_updated"] = "2020-01-01T10:05:00+00:00"
    path.write_text(json.dumps(state), encoding="utf-8")

    again = packer_logic_factory("TESTCL", path.parent)
    again.load_packing_list_json(path.parent.parent.parent / "packing_lists" / "DHL_Orders.json")

    summary = again.generate_session_summary("worker_001", "Ana")
    assert 295 <= summary["duration_seconds"] <= 400


def test_the_side_panel_names_every_packer():
    entry = {
        "status": "completed", "session_id": "s", "packing_list_name": "DHL",
        "worker_name": "Ana",
        "workers": [{"worker_name": "Ana", "orders": 3}, {"worker_name": "Boris", "orders": 1}],
    }
    row = _row(entry, datetime.now().astimezone(), open_key="", server_down=False)
    assert {"label": "Worker", "value": "Ana (3), Boris (1)"} in row["facts"]
