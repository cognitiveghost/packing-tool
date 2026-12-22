# Retry failed packing-state saves

## Problem
One failed write of `packing_state.json` raised the "not saved" banner and was never tried again.
The file stayed stale until the next scan, even after the share came back.

## Design
- `AsyncStateWriter` keeps the newest state whose write failed and retries it every 5 s.
  A newer `schedule()` replaces it, so an older state can never land last.
- `flush()` waits for the attempt in flight, not for retries, and returns whether everything landed.
- If the last completed order is not on disk, `start_order_packing` returns `SAVE_PENDING`
  and the window says "Progress is not saved yet. Waiting for the server."
  The order already open can still be scanned.
- Losing the session lock drops the pending state and ends the retries.
- A write that follows a failed one first asks who owns the lock. Another PC: drop it and stop
  writing. Lock unreadable: keep the state and try again.
- End Session and closing the window wait for the write on a worker thread. If it does not land the
  packer chooses: try again, leave without saving, or stay. If the share drops later, the teardown
  says the saved file may be missing the last scans.
- The writer stops before the lock is released.

## Left on the UI thread
These still wait for one write attempt on the UI thread:
- the save when an order completes (it is the checkpoint that decides `SAVE_PENDING`);
- the save when extras are pending on a finished order;
- the progress publisher flush in End Session and on closing the window.

## Tests
`tests/test_save_retry.py`.

## Check by hand on Windows
Unplug the share mid-order, finish the order, scan the next one, plug it back in.
