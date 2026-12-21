# Orders that scan the same

The barcode drops characters such as `#`, so "#1001" and "1001" scan alike and one was picked
silently. The groups are now found at load, shown in a banner in Packer Mode, and a scan that could
mean either is refused. Those orders stay unpacked until the numbers are fixed in Fulfilment Tool.

Tests: `tests/test_order_collisions.py`. Stacked on the save-retry PR (both change
`start_order_packing`).
