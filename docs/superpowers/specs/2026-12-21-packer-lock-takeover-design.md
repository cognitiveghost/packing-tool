# Stale-lock takeover race

Two PCs could both pass "is it stale?" and the second delete the lock the first had just created.

A lock is now removed by renaming it to a unique name (only one PC can win), reading what was
taken, and putting it back if it is not the lock that was judged. Creation stays exclusive and is
read back. Lock file format is unchanged.

Still open, much narrower: a stalled owner whose heartbeat is between its read and its rewrite
while the lock is taken over can overwrite the new lock.

Tests: `tests/test_session_lock_takeover.py`. Check on the Windows share: take over a stale list
from two PCs at once.
