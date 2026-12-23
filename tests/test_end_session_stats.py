"""End Session keeps trying for statistics that did not save (overnight test R2-1)."""

import json

import pytest

from packing_tool.session_manager import SessionManager

ORDERS = [("ORD-1", "DHL", [{"sku": "SKU-1", "quantity": 1, "product_name": "One"}])]


@pytest.fixture
def end(main_window, session_factory, packer_logic_factory, monkeypatch):
    """end(failing=..., times=..., answers=...) ends a packed list while `failing` raises.

    failing: "record_packing" or "update_worker_stats"; times: how many calls
    fail; answers: what the retry question is answered, in order.
    """

    def _end(failing, times, answers, on_ask=lambda **_kw: None):
        session_dir, work_dir, list_path = session_factory(client_id="TESTCL", orders=ORDERS)
        (session_dir / "session_info.json").write_text(
            json.dumps({"session_id": session_dir.name}), encoding="utf-8"
        )
        logic = packer_logic_factory("TESTCL", work_dir)
        logic.load_packing_list_json(list_path)
        logic.start_order_packing("ORD-1")
        logic.process_sku_scan("SKU-1")
        logic.clear_current_order()

        worker = main_window.worker_manager.create_worker("Ann")
        main_window.current_worker_id = worker.id
        main_window.current_worker_name = worker.name
        logic.set_worker(worker.id, worker.name)

        main_window.lock_manager.acquire_lock(
            "TESTCL", work_dir, worker_id=worker.id, worker_name=worker.name
        )
        main_window.logic = logic
        main_window.current_client_id = "TESTCL"
        main_window.current_work_dir = str(work_dir)
        main_window.current_session_path = str(session_dir)
        main_window.current_packing_list = "DHL_Orders"
        main_window.session_manager = SessionManager(client_id="TESTCL")

        manager = main_window.stats_manager if failing == "record_packing" else main_window.worker_manager
        real, left = getattr(manager, failing), [times]

        def held(*args, **kwargs):
            if left[0]:
                left[0] -= 1
                raise OSError("held by another program")
            return real(*args, **kwargs)

        monkeypatch.setattr(manager, failing, held)
        asked, toasts = [], []
        replies = iter(answers)
        monkeypatch.setattr(
            main_window, "_ask_stats_retry",
            lambda: on_ask(logic=logic, work_dir=work_dir) or asked.append(True) or next(replies),
        )
        monkeypatch.setattr(main_window, "_toast", lambda text, **_kw: toasts.append(text))
        main_window.end_session()

        state = json.loads((work_dir / "packing_state.json").read_text(encoding="utf-8"))
        return {
            "asked": len(asked),
            "toast": toasts[-1],
            "packed": main_window.stats_manager.get_global_stats()["total_orders_packed"],
            "worker_orders": main_window.worker_manager.get_worker(worker.id).total_orders,
            "recorded": state["stats_recorded_orders"],
        }

    return _end


@pytest.mark.parametrize("failing", ["record_packing", "update_worker_stats"])
def test_try_again_saves_what_did_not_save_and_counts_it_once(end, failing):
    out = end(failing, times=2, answers=[True, True])

    assert out["asked"] == 2
    assert (out["packed"], out["worker_orders"]) == (1, 1)
    assert out["recorded"] == ["ORD-1"]
    assert "not saved" not in out["toast"]


def test_ending_without_statistics_says_they_were_not_saved(end):
    out = end("record_packing", times=99, answers=[False])

    assert out["asked"] == 1
    assert (out["packed"], out["worker_orders"]) == (0, 0)
    assert out["recorded"] == []
    assert "Statistics were not saved." in out["toast"]


def test_nothing_is_asked_when_statistics_save(end):
    out = end("record_packing", times=0, answers=[])

    assert out["asked"] == 0
    assert (out["packed"], out["worker_orders"]) == (1, 1)


def test_what_saved_is_on_disk_before_the_question(end):
    seen = []

    def look(logic, work_dir):
        logic.wait_saved()
        state = json.loads((work_dir / "packing_state.json").read_text(encoding="utf-8"))
        seen.append(state["stats_recorded_orders"])

    end("update_worker_stats", times=99, answers=[False], on_ask=look)

    assert seen == [["ORD-1"]]


def test_nothing_is_retried_once_another_pc_holds_the_list(end, main_window, monkeypatch):
    def taken(**_kw):
        monkeypatch.setattr(main_window.lock_manager, "owns_lock", lambda _dir: False)

    out = end("record_packing", times=1, answers=[True], on_ask=taken)

    assert out["asked"] == 1
    assert out["packed"] == 0
