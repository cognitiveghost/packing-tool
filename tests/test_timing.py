"""timed(): elapsed-time logging that never hides an exception."""
import logging
import re

import pytest

from packing_tool.timing import timed

LOGGER = "packing_tool.timing"
TOOK = re.compile(r"x took \d+ ms")


def test_logs_at_info_with_elapsed_ms(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    with timed("x"):
        pass

    records = [r for r in caplog.records if r.name == LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert TOOK.fullmatch(records[0].getMessage())


def test_block_under_over_ms_logs_at_debug(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    with timed("y", over_ms=10_000):
        pass

    records = [r for r in caplog.records if r.name == LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.DEBUG


def test_logs_even_when_block_raises_and_does_not_swallow(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    with pytest.raises(ValueError):
        with timed("z"):
            raise ValueError("boom")

    records = [r for r in caplog.records if r.name == LOGGER]
    assert len(records) == 1
    assert "z took" in records[0].getMessage()
