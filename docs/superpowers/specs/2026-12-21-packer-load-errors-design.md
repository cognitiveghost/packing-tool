# Plain load errors

A session start that fails says what is wrong and what to do, with keys and column names written as
words. The English detail stays in the log. A session registry that cannot be read now raises, so the
Sessions page shows its error state with Retry instead of an empty list; only a missing file reads as
empty.

Tests: `tests/test_app_payload.py`, `tests/test_registry_read_errors.py`.
