"""The fixed list of reasons an order can be skipped for (skip_reasons.py)."""

import pytest

from packing_tool.skip_reasons import (
    MAX_TEXT,
    SKIP_REASONS,
    clean_reason,
    reason_label,
    reason_options,
)


def test_codes_in_order():
    assert [c for c, _ in SKIP_REASONS] == [
        "missing_sku", "cancelled", "reprioritised", "out_of_stock", "damaged", "other",
    ]


def test_clean_reason_drops_text_for_a_fixed_reason():
    assert clean_reason("cancelled", "x") == {"code": "cancelled", "text": ""}


def test_other_needs_text():
    with pytest.raises(ValueError):
        clean_reason("other", "   ")
    with pytest.raises(ValueError):
        clean_reason("other")


def test_other_text_is_stripped_and_capped():
    assert clean_reason("other", "  " + "a" * 250 + " ")["text"] == "a" * MAX_TEXT


def test_unknown_code_is_refused():
    with pytest.raises(ValueError):
        clean_reason("nope")
    with pytest.raises(ValueError):
        clean_reason("")


def test_options_carry_labels():
    options = reason_options()
    assert options[0] == {"code": "missing_sku", "label": "Missing SKU"}
    assert len(options) == 6


def test_reason_label():
    assert reason_label({"code": "damaged", "text": ""}) == "Damaged item"
    assert reason_label({"code": "other", "text": "Box crushed"}) == "Other: Box crushed"
    assert reason_label({"code": "future_code"}) == "future_code"
    assert reason_label(None) == ""
    assert reason_label("cancelled") == ""
