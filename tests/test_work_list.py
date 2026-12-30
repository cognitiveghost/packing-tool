"""The Packing page's work list: what it says (gui/sessions_payload.py) and how
it reads and acts (gui/work_list.py).

Real managers on a real folder; the answers arrive from the real worker.
"""

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from gui.app_bridge import AppBridge
from gui.sessions_payload import work_key, work_payload
from gui.work_list import WorkList
from packing_tool.session_lock_manager import SessionLockManager
from packing_tool.session_registry_manager import SessionRegistryManager

NOW = datetime.now().astimezone()
TODAY = NOW.date().isoformat()


def stamp(**ago) -> str:
    return (datetime.now().astimezone() - timedelta(**ago)).isoformat()


def entry(status="paused", session_id=f"{TODAY}_1", name="Wave", **over) -> dict:
    base = {
        "session_id": session_id, "packing_list_name": name, "status": status,
        "worker_id": "w1", "worker_name": "Maria", "pc_name": "WH-PC-02",
        "started_at": stamp(hours=2), "last_updated": stamp(hours=1),
        "total_orders": 120, "completed_orders": 38,
        "work_dir": "/srv/w", "session_path": "/srv/s",
    }
    base.update(over)
    return base


CLIENTS = [("A", "Acme"), ("B", "Nordic")]


def rows(payload, group):
    return next((g["rows"] for g in payload["groups"] if g["key"] == group), [])


# --- what it says -----------------------------------------------------------


def test_groups_come_in_order_and_an_empty_one_is_left_out():
    payload = work_payload(
        CLIENTS,
        {"A": [entry("in_progress"), entry("paused", name="P")],
         "B": [entry("not_started", created_at=stamp(minutes=1))]},
        now=NOW,
    )
    assert [g["key"] for g in payload["groups"]] == ["continue", "waiting", "busy"]
    assert rows(payload, "continue")[0]["count"] == "82 of 120 left"
    assert rows(payload, "waiting")[0]["count"] == "120 orders"
    assert rows(payload, "waiting")[0]["client"] == "Nordic"
    busy = rows(payload, "busy")[0]
    assert (busy["action"], busy["when"]) == ("", "Maria, WH-PC-02")
    only = work_payload(CLIENTS, {"A": [entry("not_started")]}, now=NOW)
    assert [g["key"] for g in only["groups"]] == ["waiting"]


@pytest.mark.parametrize("status, action", [
    ("paused", "Continue"), ("incomplete", "Continue"), ("abandoned", "Continue"),
    ("stale", "Take over…"),
])
def test_an_unfinished_list_can_be_continued(status, action):
    payload = work_payload(CLIENTS, {"A": [entry(status, last_updated=stamp(days=3))]}, now=NOW)
    assert rows(payload, "continue")[0]["action"] == action


def test_a_fully_packed_list_never_shows():
    done = [entry("completed"), entry("abandoned", completed_orders=120)]
    payload = work_payload(CLIENTS, {"A": done}, now=NOW)
    assert payload["groups"] == [] and payload["empty"]


def test_the_same_session_and_list_in_two_clients_are_two_rows():
    one = entry("not_started")
    payload = work_payload(CLIENTS, {"A": [one], "B": [dict(one)]}, now=NOW)
    keys = [row["key"] for row in rows(payload, "waiting")]
    assert keys == [work_key("A", one), work_key("B", one)]
    assert keys[0] != keys[1]


def test_within_a_group_the_oldest_is_first_and_only_one_button_is_primary():
    old = entry("not_started", name="Old", started_at="", created_at=stamp(days=2))
    new = entry("not_started", name="New", started_at="", created_at=stamp(minutes=5))
    payload = work_payload(CLIENTS, {"A": [new, old]}, now=NOW)
    assert [row["list"] for row in rows(payload, "waiting")] == ["Old", "New"]
    assert [row["primary"] for row in rows(payload, "waiting")] == [True, False]


def test_lists_older_than_two_weeks_are_counted_not_shown():
    old = entry("paused", started_at=stamp(days=20), last_updated=stamp(days=15))
    touched = entry("paused", name="Touched", started_at=stamp(days=20),
                    last_updated=stamp(days=1))
    payload = work_payload(CLIENTS, {"A": [old, touched]}, now=NOW)
    assert [row["list"] for row in rows(payload, "continue")] == ["Touched"]
    assert payload["older"] == "1 older list is in Sessions"


def test_the_when_column_names_who_and_since_when():
    def when(e, **kw):
        payload = work_payload(CLIENTS, {"A": [e]}, now=NOW, **kw)
        return payload["groups"][0]["rows"][0]["when"]

    assert when(entry("paused"), worker_id="w1").startswith("You paused it, ")
    assert when(entry("paused"), worker_id="w2").startswith("Paused by Maria, ")
    assert when(entry("paused", worker_name="", worker_id="")).startswith("Paused, ")
    assert when(entry("stale")).startswith("WH-PC-02 stopped responding, ")
    assert when(entry("abandoned", last_updated=stamp(days=3, hours=1))) == "Not touched for 3 days"
    assert when(entry("not_started", created_at=stamp(days=1))) == "Left from yesterday"
    assert when(entry("not_started", created_at=NOW.isoformat())).startswith("Ready since ")
    assert when(entry("not_started")) == ""


def test_nothing_says_nothing_to_pack_while_loading_or_after_a_failure():
    assert work_payload(CLIENTS, {}, now=NOW, loading=True)["loading"]
    assert not work_payload(CLIENTS, {}, now=NOW, loading=True)["empty"]
    failed = work_payload(CLIENTS, {"A": []}, now=NOW, failed={"B"})
    assert failed["failed"] == ["Nordic: could not be read"]
    assert not failed["empty"]


def test_with_the_server_down_the_rows_stay_and_their_buttons_are_off():
    payload = work_payload(CLIENTS, {"A": [entry("paused")]}, now=NOW, server_down=True)
    assert not rows(payload, "continue")[0]["enabled"]


# --- `since` ------------------------------------------------------------------


def write_list(server_root, client, session_id, name="Wave", info=None) -> str:
    session = server_root / "Sessions" / f"CLIENT_{client}" / session_id
    (session / "packing_lists").mkdir(parents=True, exist_ok=True)
    (session / "packing_lists" / f"{name}.json").write_text(
        json.dumps({"created_at": NOW.isoformat(), "total_orders": 3, "orders": []}),
        encoding="utf-8",
    )
    if info is not None:
        (session / "session_info.json").write_text(json.dumps(info), encoding="utf-8")
    return str(session)


def test_since_skips_old_folders_without_withdrawing_their_lists(profile_manager, server_root):
    registry = SessionRegistryManager(profile_manager)
    old = write_list(server_root, "A", "2000-01-01_1")
    write_list(server_root, "A", "not-a-date")
    registry.refresh_available_lists("A")
    write_list(server_root, "A", "2000-01-01_2")  # old, never seen
    write_list(server_root, "A", "handmade")
    (server_root / "Sessions" / "CLIENT_A" / "2000-01-01_1" / "packing_lists" / "Wave.json").unlink()

    registry.refresh_available_lists("A", since=date(2026, 1, 1))
    found = {e["session_id"] for e in registry.get_all_entries("A")}
    assert found == {"2000-01-01_1", "not-a-date", "handmade"}
    assert old  # its JSON is gone, but its folder was not opened

    registry.refresh_available_lists("A")
    found = {e["session_id"] for e in registry.get_all_entries("A")}
    assert found == {"2000-01-01_2", "not-a-date", "handmade"}


def test_a_stopped_scan_withdraws_nothing(profile_manager, server_root):
    registry = SessionRegistryManager(profile_manager)
    session = write_list(server_root, "A", f"{TODAY}_1")
    registry.refresh_available_lists("A")
    (server_root / "Sessions" / "CLIENT_A" / f"{TODAY}_1" / "packing_lists" / "Wave.json").unlink()
    registry.refresh_available_lists("A", stop=lambda: True)
    assert [e["session_path"] for e in registry.get_all_entries("A")] == [session]


# --- how it reads and acts ------------------------------------------------------


@pytest.fixture
def made(qapp, qtbot, profile_manager, server_root):
    bridge = AppBridge()
    locks = SessionLockManager(profile_manager)
    registry = SessionRegistryManager(profile_manager)
    state = {"can_read": True, "showing": True}
    work = WorkList(
        bridge, registry, locks,
        can_read=lambda: state["can_read"], is_showing=lambda: state["showing"],
        worker_id=lambda: "w1",
    )
    started, resumed = [], []
    work.startRequested.connect(started.append)
    work.resumeRequested.connect(resumed.append)

    def read():
        work.set_clients(CLIENTS)
        work.refresh()
        finish()

    def finish():
        work.wait()
        qtbot.waitUntil(lambda: work._worker is None, timeout=10000)

    yield SimpleNamespace(work=work, bridge=bridge, locks=locks, registry=registry,
                          state=state, started=started, resumed=resumed, read=read,
                          finish=finish, root=server_root)
    work.shutdown()


def listed(made):
    return [row for group in made.bridge.work["groups"] for row in group["rows"]]


def test_new_lists_of_every_client_are_found_and_start(made):
    path = write_list(made.root, "A", f"{TODAY}_1")
    write_list(made.root, "B", f"{TODAY}_1")
    made.read()
    assert [row["client"] for row in listed(made)] == ["Acme", "Nordic"]
    made.bridge.workAction(listed(made)[1]["key"])
    assert made.started[0]["client_id"] == "B"
    assert made.started[0]["session_path"] != path
    assert made.started[0]["list_file"].endswith("Wave.json")


def test_one_client_unreadable_leaves_the_others(made):
    write_list(made.root, "A", f"{TODAY}_1")
    write_list(made.root, "B", f"{TODAY}_1")
    (made.root / "Sessions" / "CLIENT_B" / "registry_index.json").write_text("{", encoding="utf-8")
    made.read()
    assert [row["client"] for row in listed(made)] == ["Acme"]
    assert made.bridge.work["failed"] == ["Nordic: could not be read"]


@pytest.mark.parametrize("status", ["abandoned", "archived"])
def test_a_closed_session_is_not_listed(made, status):
    write_list(made.root, "A", f"{TODAY}_1", info={"status": status})
    made.read()
    assert listed(made) == []
    assert made.bridge.work["empty"]


def test_a_deleted_session_is_not_listed(made):
    write_list(made.root, "A", f"{TODAY}_1")
    made.read()
    folder = made.root / "Sessions" / "CLIENT_A" / f"{TODAY}_1"
    (folder / "packing_lists" / "Wave.json").unlink()
    (folder / "packing_lists").rmdir()
    folder.rmdir()
    made.work.refresh()
    made.finish()
    assert listed(made) == []


def test_no_read_while_a_list_is_open(made):
    made.work.set_clients(CLIENTS)
    made.state["can_read"] = False
    made.work.refresh()
    assert made.work._worker is None
    assert made.bridge.work["loading"]


def test_the_timer_reads_only_while_the_page_is_showing(made):
    made.work.set_clients(CLIENTS)
    made.state["showing"] = False
    made.work._on_tick()
    assert made.work._worker is None
    made.state["showing"] = True
    made.work._on_tick()
    assert made.work._worker is not None
    made.finish()


def test_a_server_that_cannot_be_listed_keeps_the_rows(made, qtbot, monkeypatch):
    write_list(made.root, "A", f"{TODAY}_1")
    made.read()
    lost = []
    made.work.serverUnreachable.connect(lambda: lost.append(1))
    monkeypatch.setattr(made.registry.profile_manager, "base_path", made.root / "gone")
    made.work.refresh()
    made.finish()
    qtbot.waitUntil(lambda: lost == [1], timeout=5000)
    assert len(listed(made)) == 1
    made.work.set_server_down(True)
    assert not listed(made)[0]["enabled"]
    made.bridge.workAction(listed(made)[0]["key"])
    assert made.started == []


def test_a_stopped_read_reads_no_further_client(made, qtbot):
    write_list(made.root, "A", f"{TODAY}_1")
    made.work.set_clients(CLIENTS)
    made.work.refresh()
    made.work.stop()
    made.work.wait()
    qtbot.wait(50)  # its queued answers arrive, and are dropped
    assert listed(made) == []
    assert not made.bridge.work["empty"]


def paused(made, client="A", lock=None):
    """A started list in the registry, with a stale lock left by `lock`."""
    session = write_list(made.root, client, f"{TODAY}_1")
    work_dir = made.root / "Sessions" / f"CLIENT_{client}" / f"{TODAY}_1" / "packing" / "Wave"
    work_dir.mkdir(parents=True)
    made.registry.register_session_start(
        client, f"{TODAY}_1", "Wave", "w1", "Maria", "WH-PC-02", 3, 3, str(work_dir), session)
    if lock:
        (work_dir / SessionLockManager.LOCK_FILENAME).write_text(json.dumps({
            "locked_by": lock, "process_id": 1, "heartbeat": stamp(hours=1),
            "lock_time": stamp(hours=2), "user_name": "Maria",
        }), encoding="utf-8")
    else:
        made.registry.register_session_paused(client, f"{TODAY}_1", "Wave")
    return work_dir


def test_continue_resumes_the_list_of_its_own_client(made):
    work_dir = paused(made, "B")
    made.read()
    made.bridge.workAction(listed(made)[0]["key"])
    assert made.resumed[0]["client_id"] == "B"
    assert made.resumed[0]["work_dir"] == str(work_dir)
    assert made.resumed[0]["take_over"] is None


def test_take_over_asks_first_and_only_yes_resumes(made):
    paused(made, lock="WH-PC-09")
    made.read()
    row = listed(made)[0]
    assert row["action"] == "Take over…"
    made.bridge.workAction(row["key"])
    assert made.bridge.confirm and not made.resumed
    made.bridge.answerTakeOver(False)
    assert not made.bridge.confirm and not made.resumed
    made.bridge.workAction(row["key"])
    made.bridge.answerTakeOver(True)
    assert made.resumed[0]["take_over"]["locked_by"] == "WH-PC-09"


def test_a_question_that_was_replaced_is_not_answered_by_the_next_yes(made):
    paused(made, lock="WH-PC-09")
    made.read()
    made.bridge.workAction(listed(made)[0]["key"])
    made.bridge.set_confirm({})  # the client picker changed
    made.bridge.set_confirm({"key": "other"})
    made.bridge.answerTakeOver(True)
    assert made.resumed == []


@pytest.mark.parametrize("break_it", ["scan", "write", "busy"])
def test_a_list_that_could_not_be_registered_is_not_nothing_to_pack(made, monkeypatch, break_it):
    from shared.file_lock import FileLockError

    write_list(made.root, "A", f"{TODAY}_1")
    made.registry.ensure_registry("A")
    registry_file = made.root / "Sessions" / "CLIENT_A" / "registry_index.json"
    registry_file.write_text(
        json.dumps({"version": "1.0", "sessions": {}, "available_lists": {}}), encoding="utf-8")

    def fail(*args, **kwargs):
        raise PermissionError("no") if break_it == "scan" else FileLockError("busy")

    if break_it == "write":
        monkeypatch.setattr(made.registry, "write_registry", lambda *args: False)
    elif break_it == "scan":
        monkeypatch.setattr(made.registry, "_register_available_from_file", fail)
    else:
        monkeypatch.setattr(made.registry, "_locked", fail)
    made.read()
    assert "Acme: could not be read" in made.bridge.work["failed"]
    assert not made.bridge.work["empty"]


def test_a_stopped_first_scan_writes_no_half_registry(profile_manager, server_root):
    registry = SessionRegistryManager(profile_manager)
    write_list(server_root, "A", f"{TODAY}_1")
    assert not registry.ensure_registry("A", stop=lambda: True)
    assert not registry.registry_exists("A")


def test_closing_does_not_wait_for_a_read_that_cannot_be_stopped(made, monkeypatch):
    import threading
    import time

    import gui.work_list

    release = threading.Event()
    monkeypatch.setattr(made.registry, "ensure_registry", lambda *a, **k: release.wait(30))
    monkeypatch.setattr(gui.work_list, "CLOSE_WAIT_MS", 50)
    made.work.set_clients(CLIENTS)
    made.work.refresh()
    worker = made.work._worker
    began = time.monotonic()
    made.work.shutdown()
    assert time.monotonic() - began < 5
    release.set()
    assert worker.wait(10000)


def test_a_list_started_elsewhere_since_the_read_is_not_started_again(made):
    session = write_list(made.root, "A", f"{TODAY}_1")
    toasts = []
    made.work._toast = toasts.append
    made.read()
    row = listed(made)[0]
    work_dir = made.root / "Sessions" / "CLIENT_A" / f"{TODAY}_1" / "packing" / "Wave"
    work_dir.mkdir(parents=True)
    made.registry.register_session_start(
        "A", f"{TODAY}_1", "Wave", "w2", "Georgi", "WH-PC-09", 3, 3, str(work_dir), session)
    made.bridge.workAction(row["key"])
    assert made.started == []
    assert len(toasts) == 1
    assert listed(made)[0]["action"] != "Start"


def test_lists_with_the_same_name_show_their_session():
    same = [entry("not_started", session_id=f"{TODAY}_{n}") for n in (1, 2)]
    payload = work_payload(CLIENTS, {"A": same, "B": [same[0]]}, now=NOW)
    shown = sorted((r["client"], r["list"]) for r in rows(payload, "waiting"))
    assert shown == [("Acme", f"Wave · {TODAY}_1"), ("Acme", f"Wave · {TODAY}_2"),
                     ("Nordic", "Wave")]


def test_the_server_coming_back_starts_a_fresh_read(made):
    made.work.set_clients(CLIENTS)
    made.work.refresh()
    first = made.work._worker
    made.work.set_server_down(True)
    made.work.set_server_down(False)
    assert made.work._worker is not first
    assert first.isInterruptionRequested()
    made.finish()


def test_an_unread_client_is_tried_again_once(made):
    broken = made.root / "Sessions" / "CLIENT_B"
    broken.mkdir(parents=True)
    (broken / "registry_index.json").write_text("{", encoding="utf-8")
    made.read()
    assert made.work._retry.isActive()
    made.work._retry.stop()
    made.work.refresh()
    made.finish()
    assert not made.work._retry.isActive()


# --- what the command bar asks to see ----------------------------------------

TWO = {"A": [entry("paused", name="Morning_wave")], "B": [entry("not_started", name="DHL")]}


@pytest.mark.parametrize("query, lists", [
    ("morning", ["Morning_wave"]), ("NORD", ["DHL"]), (f"{TODAY}_1", ["Morning_wave", "DHL"]),
])
def test_the_search_keeps_rows_by_client_list_or_session(query, lists):
    payload = work_payload(CLIENTS, TWO, now=NOW, query=query)
    assert [r["list"] for g in payload["groups"] for r in g["rows"]] == lists
    assert not payload["noMatch"]


def test_a_search_with_no_match_does_not_say_nothing_to_pack():
    payload = work_payload(CLIENTS, TWO, now=NOW, query="zzz")
    assert payload["noMatch"] and not payload["empty"] and payload["groups"] == []


def test_one_clients_filter_draws_it_alone_and_counts_stay_whole(made):
    write_list(made.root, "A", f"{TODAY}_1")
    write_list(made.root, "B", f"{TODAY}_1")
    assert made.work.lists() is None
    made.read()
    made.work.set_filter("B", "")
    assert [row["client"] for row in listed(made)] == ["Nordic"]
    assert {client: len(rows) for client, rows in made.work.lists().items()} == {"A": 1, "B": 1}
    made.work.set_filter("", "")
    assert len(listed(made)) == 2
