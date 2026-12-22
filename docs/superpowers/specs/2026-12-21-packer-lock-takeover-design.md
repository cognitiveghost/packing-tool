# Stale-lock takeover race

Two PCs could both pass "is it stale?" and the second delete the lock the first had just created.

Removing a lock and renewing its heartbeat both hold `.session.lock.takeover` (exclusive create)
while they re-read the lock and act. A live lock is never moved. A guard older than 60 s, measured
against a file just made on the share, was left by a crash and is cleared. Lock file format is
unchanged.

Still open: a PC stalled for over 60 s in the middle of a heartbeat rewrite can still overwrite a
lock taken over meanwhile.

Tests: `tests/test_session_lock_takeover.py`. Check on the Windows share: take over a stale list from
two PCs at once.
