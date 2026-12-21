# Orders that scan the same

Packer ignores characters such as `#` when matching a scan, so "#1001" and "1001" matched alike
and one was picked silently. (Fulfilment barcodes keep `#`, so preferring an exact match could open
such orders later; a typed number would still be ambiguous.) The groups are now found at load, shown in a banner in Packer Mode, and a scan that could
mean either is refused. Those orders stay unpacked until the numbers are fixed in Fulfilment Tool.

Tests: `tests/test_order_collisions.py`. Stacked on the save-retry PR (both change
`start_order_packing`).
