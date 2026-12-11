"""Calendar-month period arithmetic of `subscriptions.periods` (spec `subscription-periods`)."""

from datetime import UTC, datetime, timedelta

import pytest
from django.conf import settings

from tests.support import require


def _periods():
    periods = require("subscriptions.periods")
    for name in ("months_for", "boundary", "period_end"):
        assert callable(getattr(periods, name, None)), f"Implement subscriptions.periods.{name}"
    return periods


def _utc(*parts):
    return datetime(*parts, tzinfo=UTC)


def _assert_aware_utc(value):
    assert value.tzinfo is not None, value
    assert value.utcoffset() == timedelta(0), value


# (start, interval, interval_count, anchor_day, successive period ends)
PERIOD_TABLE = [
    pytest.param(_utc(2027, 1, 15, 10), "month", 1, 15, [_utc(2027, 2, 15, 10)], id="monthly"),
    pytest.param(_utc(2027, 1, 15, 10), "month", 3, 15, [_utc(2027, 4, 15, 10)], id="quarterly"),
    pytest.param(_utc(2027, 1, 15, 10), "year", 1, 15, [_utc(2028, 1, 15, 10)], id="yearly"),
    pytest.param(
        _utc(2027, 1, 31),
        "month",
        1,
        31,
        [_utc(2027, 2, 28), _utc(2027, 3, 31)],
        id="anchor-31-non-leap",
    ),
    pytest.param(
        _utc(2028, 1, 31),
        "month",
        1,
        31,
        [_utc(2028, 2, 29), _utc(2028, 3, 31)],
        id="anchor-31-leap",
    ),
    pytest.param(
        _utc(2027, 1, 30, 8),
        "month",
        1,
        30,
        [_utc(2027, 2, 28, 8), _utc(2027, 3, 30, 8)],
        id="anchor-30-february",
    ),
    pytest.param(
        _utc(2028, 2, 29),
        "year",
        1,
        29,
        [_utc(2029, 2, 28), _utc(2030, 2, 28)],
        id="yearly-anchor-29-february",
    ),
]


@pytest.mark.parametrize(("start", "interval", "count", "anchor", "expected_ends"), PERIOD_TABLE)
def test_successive_period_ends_follow_the_anchor_day(
    start, interval, count, anchor, expected_ends
):
    periods = _periods()
    ends = []
    current = start
    for _ in expected_ends:
        # Each period starts where the previous one ended; the anchor never follows a clamp.
        current = periods.period_end(
            current, interval=interval, interval_count=count, anchor_day=anchor
        )
        _assert_aware_utc(current)
        ends.append(current)
    assert ends == expected_ends


def test_consecutive_periods_are_contiguous():
    periods = _periods()
    first_end = periods.period_end(
        _utc(2027, 1, 15, 10), interval="month", interval_count=1, anchor_day=15
    )
    assert first_end == _utc(2027, 2, 15, 10)
    next_start = first_end
    next_end = periods.period_end(next_start, interval="month", interval_count=1, anchor_day=15)
    assert next_start == _utc(2027, 2, 15, 10)
    assert next_end == _utc(2027, 3, 15, 10)


@pytest.mark.parametrize(
    ("interval", "count", "months"),
    [("month", 1, 1), ("month", 3, 3), ("year", 1, 12), ("year", 2, 24)],
)
def test_months_for_multiplies_the_interval_by_the_count(interval, count, months):
    assert _periods().months_for(interval, count) == months


def test_months_for_refuses_an_unknown_interval():
    with pytest.raises(ValueError, match=r"^Unknown interval: week$"):
        _periods().months_for("week", 1)


@pytest.mark.parametrize("count", [0, -1])
def test_months_for_refuses_a_count_below_one(count):
    with pytest.raises(ValueError, match=r"^interval_count must be at least 1$"):
        _periods().months_for("month", count)


def test_period_end_refuses_an_unknown_interval():
    with pytest.raises(ValueError, match=r"^Unknown interval: week$"):
        _periods().period_end(_utc(2027, 1, 15), interval="week", interval_count=1, anchor_day=15)


@pytest.mark.parametrize(
    ("start", "months", "anchor", "expected"),
    [
        pytest.param(
            _utc(2027, 1, 31, 23, 59, 59),
            13,
            31,
            _utc(2028, 2, 29, 23, 59, 59),
            id="across-year-into-leap-february",
        ),
        # A start on a clamped day earlier than the anchor returns to the anchor.
        pytest.param(
            _utc(2027, 2, 28, 6, 30), 1, 31, _utc(2027, 3, 31, 6, 30), id="back-to-anchor"
        ),
        pytest.param(_utc(2027, 11, 30), 3, 30, _utc(2028, 2, 29), id="quarter-into-february"),
        pytest.param(_utc(2027, 3, 31, 12), 1, 31, _utc(2027, 4, 30, 12), id="thirty-day-month"),
    ],
)
def test_boundary_moves_whole_calendar_months_to_the_clamped_anchor(
    start, months, anchor, expected
):
    result = _periods().boundary(start, months, anchor)
    _assert_aware_utc(result)
    assert result == expected
    assert (result.hour, result.minute, result.second) == (start.hour, start.minute, start.second)


def test_subscriptions_app_is_installed_right_after_payments():
    apps_module = require("subscriptions.apps")
    config = getattr(apps_module, "SubscriptionsConfig", None)
    assert config is not None, "Implement subscriptions.apps.SubscriptionsConfig"
    assert config.name == "subscriptions"
    installed = list(settings.INSTALLED_APPS)
    assert "payments" in installed and "subscriptions" in installed, installed
    assert installed.index("subscriptions") == installed.index("payments") + 1
