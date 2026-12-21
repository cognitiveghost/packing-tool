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
    return [p.name for p in work_dir.iterdir() if p.name.endswith(".old")]


def test_a_takeover_that_comes_late_leaves_the_new_owners_lock(profile_manager, work_dir, monkeypatch):
    """PC-B judged the stale lock; PC-A replaced it just before PC-B's removal."""
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    b = _manager(profile_manager, "PC-B", 3)
    real_rename = lock_module.os.rename

    def _a_wins_first(src, dst):
        monkeypatch.setattr(lock_module.os, "rename", real_rename)
        _write(work_dir, _lock("PC-A", 2))
        real_rename(src, dst)

    monkeypatch.setattr(lock_module.os, "rename", _a_wins_first)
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
    real_rename = lock_module.os.rename

    def _b_takes_it_first(src, dst):
        monkeypatch.setattr(lock_module.os, "rename", real_rename)
        _write(work_dir, _lock("PC-B", 3))
        real_rename(src, dst)

    monkeypatch.setattr(lock_module.os, "rename", _b_takes_it_first)
    assert a.release_lock(work_dir) is False
    assert _owner(work_dir) == "PC-B"


def test_a_lock_moved_away_right_after_creation_is_not_claimed(profile_manager, work_dir, monkeypatch):
    a = _manager(profile_manager, "PC-A", 2)
    real_dump = lock_module.json.dump

    def _dump_then_lose(data, handle, **kwargs):
        real_dump(data, handle, **kwargs)
        handle.flush()
        _lock_path(work_dir).unlink()

    monkeypatch.setattr(lock_module.json, "dump", _dump_then_lose)
    success, message, _info = a.acquire_lock("M", work_dir)
    assert success is False
    assert message


def test_an_old_format_lock_without_worker_fields_can_still_be_taken_over(profile_manager, work_dir):
    stale = _lock("PC-DEAD", 1, age_seconds=600)
    _write(work_dir, stale)
    b = _manager(profile_manager, "PC-B", 3)
    locked, info = b.is_locked(work_dir)
    assert locked
    assert b.force_release_lock(work_dir, expected=info) is True
    assert b.acquire_lock("M", work_dir)[0]
