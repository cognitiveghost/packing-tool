# Safe file writes

The client configs (`packer_config.json`, `client_config.json`) use `shared.atomic_write`. The session
report and the two Sessions exports are written to a temp file beside the target and renamed over it
(`packing_tool/atomic_file.py`). A failed write keeps the previous file.

Tests: `tests/test_atomic_outputs.py`. Check on Windows: export over a file that is open in Excel
(it should fail after a few seconds and keep the file).
