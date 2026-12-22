"""Two PCs taking over the same stale lock: one wins, a live lock is never removed."""

import json
import threading
from datetime import datetime, timedelta

import pytest

import packing_tool.session_lock_manager as lock_module
from packing_tool.session_lock_manager import SessionLockManager


def _lock(pc, pid, age_seconds=0):
    stamp = (datetime.now().astimezone() - timedelta(seconds=age_seconds)).isoformat()
    return {"locked_by": pc, "user_name": "u", "lock_time": stamp, "heartbeat": stamp, "process_id": pid}


def _manager(profile_manager, pc, pid):
    manager = SessionLockManager(profile_manager)
    manager.hostname, manager.process_id = pc, pid
    return manager


@pytest.fixture
def work_dir(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


def _lock_path(work_dir):
    return work_dir / SessionLockManager.LOCK_FILENAME


def _write(work_dir, data):
    _lock_path(work_dir).write_text(json.dumps(data), encoding="utf-8")


def _owner(work_dir):
    return json.loads(_lock_path(work_dir).read_text(encoding="utf-8"))["locked_by"]


def _leftovers(work_dir):
    return [p.name for p in work_dir.iterdir() if p.name != SessionLockManager.LOCK_FILENAME]


def test_a_takeover_that_comes_late_leaves_the_new_owners_lock(profile_manager, work_dir, monkeypatch):
    """PC-B judged the stale lock; PC-A replaced it before PC-B's removal."""
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    b = _manager(profile_manager, "PC-B", 3)
    real_take = b._take_guard

    def _a_wins_first(guard):
        _write(work_dir, _lock("PC-A", 2))
        return real_take(guard)

    monkeypatch.setattr(b, "_take_guard", _a_wins_first)
    assert b.force_release_lock(work_dir, expected=stale) is False
    assert _owner(work_dir) == "PC-A"
    assert _leftovers(work_dir) == []


def test_two_pcs_taking_over_at_once_end_with_one_owner(profile_manager, work_dir):
    a = _manager(profile_manager, "PC-A", 2)
    b = _manager(profile_manager, "PC-B", 3)
    for _round in range(100):
        stale = _lock("PC-DEAD", 1, age_seconds=600)
        _write(work_dir, stale)
        start = threading.Barrier(2)
        won = []

        def take(manager, stale=stale, start=start, won=won):
            start.wait()
            manager.force_release_lock(work_dir, expected=stale)
            if manager.acquire_lock("M", work_dir)[0]:
                won.append(manager.hostname)

        threads = [threading.Thread(target=take, args=(m,)) for m in (a, b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)

        assert len(won) == 1, (_round, won)
        assert _owner(work_dir) == won[0]
        assert _leftovers(work_dir) == []
        _lock_path(work_dir).unlink()


def test_release_leaves_a_lock_that_changed_hands_mid_release(profile_manager, work_dir, monkeypatch):
    a = _manager(profile_manager, "PC-A", 2)
    _write(work_dir, _lock("PC-A", 2))
    real_take = a._take_guard

    def _b_takes_it_first(guard):
        _write(work_dir, _lock("PC-B", 3))
        return real_take(guard)

    monkeypatch.setattr(a, "_take_guard", _b_takes_it_first)
    assert a.release_lock(work_dir) is False
    assert _owner(work_dir) == "PC-B"


def test_no_lock_is_removed_while_another_pc_holds_the_guard(profile_manager, work_dir, monkeypatch):
    monkeypatch.setattr(lock_module, "LOCK_READ_RETRY_SECONDS", 0)
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    guard = work_dir / f"{SessionLockManager.LOCK_FILENAME}.takeover"
    guard.touch()
    b = _manager(profile_manager, "PC-B", 3)
    assert b.force_release_lock(work_dir, expected=stale) is False
    assert not b.acquire_lock("M", work_dir)[0]
    assert _owner(work_dir) == "PC-DEAD"
    assert guard.exists()


def test_a_heartbeat_does_not_write_while_the_lock_is_being_taken_over(profile_manager, work_dir, monkeypatch):
    monkeypatch.setattr(lock_module, "LOCK_READ_RETRY_SECONDS", 0)
    a = _manager(profile_manager, "PC-A", 2)
    _write(work_dir, _lock("PC-A", 2, age_seconds=600))
    before = _lock_path(work_dir).read_text(encoding="utf-8")
    guard = work_dir / f"{SessionLockManager.LOCK_FILENAME}.takeover"
    guard.touch()
    assert a.update_heartbeat(work_dir) is False
    assert _lock_path(work_dir).read_text(encoding="utf-8") == before
    guard.unlink()
    assert a.update_heartbeat(work_dir) is True


def test_a_pc_with_a_wrong_clock_does_not_break_a_live_guard(profile_manager, work_dir, monkeypatch):
    monkeypatch.setattr(lock_module, "LOCK_READ_RETRY_SECONDS", 0)
    monkeypatch.setattr(lock_module.time, "time", lambda: 4_000_000_000.0)
    guard = work_dir / f"{SessionLockManager.LOCK_FILENAME}.takeover"
    guard.touch()
    assert _manager(profile_manager, "PC-B", 3)._take_guard(guard) is False
    assert guard.exists()


def test_a_guard_left_by_a_crash_does_not_block_the_list_for_good(profile_manager, work_dir):
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    guard = work_dir / f"{SessionLockManager.LOCK_FILENAME}.takeover"
    guard.touch()
    old = guard.stat().st_mtime - lock_module.GUARD_ABANDONED_SECONDS - 5
    lock_module.os.utime(guard, (old, old))
    b = _manager(profile_manager, "PC-B", 3)
    assert b.force_release_lock(work_dir, expected=stale) is True
    assert b.acquire_lock("M", work_dir)[0]
    assert not guard.exists()


def test_an_old_format_lock_without_worker_fields_can_still_be_taken_over(profile_manager, work_dir):
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    b = _manager(profile_manager, "PC-B", 3)
    locked, info = b.is_locked(work_dir)
    assert locked
    assert b.force_release_lock(work_dir, expected=info) is True
    assert b.acquire_lock("M", work_dir)[0]
