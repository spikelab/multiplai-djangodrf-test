"""Calendar-month period arithmetic for subscriptions. Pure date math, no ORM."""

import calendar
from datetime import datetime

MONTHS_PER_INTERVAL = {"month": 1, "year": 12}


def months_for(interval: str, interval_count: int) -> int:
    """Length in calendar months of one period on a price with this interval."""
    try:
        months_per_interval = MONTHS_PER_INTERVAL[interval]
    except KeyError:
        raise ValueError(f"Unknown interval: {interval}") from None
    if interval_count < 1:
        raise ValueError("interval_count must be at least 1")
    return months_per_interval * interval_count


def boundary(start: datetime, months: int, anchor_day: int) -> datetime:
    """`start` moved forward `months` calendar months, on the anchor day clamped to month end.

    The day comes from `anchor_day`, not from `start`, so a boundary clamped in a short month
    returns to the anchor in the next one. The time of day and `tzinfo` are kept.
    """
    year, month_index = divmod(start.month - 1 + months, 12)
    year += start.year
    month = month_index + 1
    day = min(anchor_day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime:
    """End of the period starting at `start`; the next period starts there."""
    return boundary(start, months_for(interval, interval_count), anchor_day)
