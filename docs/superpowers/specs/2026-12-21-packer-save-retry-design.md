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
- End Session waits for the pending write on its worker thread and warns the packer
  if the newest state did not land. The session still ends.

## Left on the UI thread
These still wait for one write attempt on the UI thread:
- the save when an order completes (it is the checkpoint that decides `SAVE_PENDING`);
- the save when extras are pending on a finished order;
- the save after End Session records the stats;
- the save and the progress publisher flush when the window closes, and the publisher flush in End Session.

## Tests
`tests/test_save_retry.py`.

## Check by hand on Windows
Unplug the share mid-order, finish the order, scan the next one, plug it back in.
