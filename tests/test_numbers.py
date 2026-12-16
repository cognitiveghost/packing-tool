from datetime import UTC, datetime, timedelta

import pytest

from gui.numbers import fmt_number
from gui.sessions_payload import fmt_age, fmt_duration, fmt_time
from shared import i18n

NBSP = " "
NOW = datetime(2026, 10, 7, 14, 6, 31, tzinfo=UTC)


@pytest.fixture
def bg():
    from main import APP_ROOT

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))


def test_en_numbers():
    assert fmt_number(1234) == "1,234"
    assert fmt_number(11.84, 1) == "11.8"
    assert fmt_number(0.034, 2) == "0.03"


def test_bg_numbers(bg):
    assert fmt_number(1234) == "1234"
    assert fmt_number(12345) == f"12{NBSP}345"
    assert fmt_number(1234567) == f"1{NBSP}234{NBSP}567"
    assert fmt_number(11.84, 1) == "11,8"
    assert fmt_number(12345.5, 1) == f"12{NBSP}345,5"


def test_en_durations_unchanged():
    assert fmt_duration(3 * 3600 + 12 * 60) == "3h 12m"
    assert fmt_duration(129) == "2m 9s"


def test_bg_durations(bg):
    assert fmt_duration(3 * 3600 + 12 * 60) == "3 ч 12 мин"
    assert fmt_duration(129) == "2 мин 9 с"
    assert fmt_duration(9) == "9 с"


def test_bg_ages(bg):
    assert fmt_age((NOW - timedelta(minutes=25)).isoformat(), NOW) == "25 мин"
    assert fmt_age((NOW - timedelta(hours=3, minutes=10)).isoformat(), NOW) == "3 ч"
    assert fmt_age((NOW - timedelta(days=13, hours=2)).isoformat(), NOW) == "13 д"


def test_bg_measured_times(bg):
    assert fmt_time(31.74) == "31,7 с"
    assert fmt_time(9) == "9 с"
