# Stale-lock takeover race

Two PCs could both pass "is it stale?" and the second delete the lock the first had just created.

Every removal of a lock now holds `.session.lock.takeover` (exclusive create) while it re-reads the
lock and deletes it. A live lock is never moved. A guard older than 60 s was left by a crash and is
cleared. Lock file format is unchanged.

Still open, much narrower: a stalled owner whose heartbeat is between its read and its rewrite while
the lock is taken over can overwrite the new lock.

Tests: `tests/test_session_lock_takeover.py`. Check on the Windows share: take over a stale list from
two PCs at once.
