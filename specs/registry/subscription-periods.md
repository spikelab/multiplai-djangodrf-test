## ADDED Requirements

### Requirement: Period length follows the price interval
A subscription period SHALL last `interval_count` × the price's interval in calendar months. An interval of `month` counts as 1 month and an interval of `year` counts as 12 months. Each period starts where the previous period ends.

#### Scenario: Monthly price with interval_count 1
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `month` and interval_count 1
- **THEN** the period ends at 2027-02-15T10:00:00Z

#### Scenario: Monthly price with interval_count 3
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `month` and interval_count 3
- **THEN** the period ends at 2027-04-15T10:00:00Z

#### Scenario: Yearly price
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `year` and interval_count 1
- **THEN** the period ends at 2028-01-15T10:00:00Z

#### Scenario: Consecutive periods are contiguous
- **WHEN** the period after a period ending at 2027-02-15T10:00:00Z is computed
- **THEN** that period's start is 2027-02-15T10:00:00Z

### Requirement: Period boundaries are computed from the anchor day
Each period boundary SHALL fall on the subscription's `billing_anchor_day`. In a month that lacks that day, the boundary SHALL fall on the month's last day. The boundary SHALL keep the time of day of the first period's start. A boundary is computed from the anchor day, not from the previous boundary's day, so a boundary moved to an earlier day in a short month returns to the anchor day in the next month.

#### Scenario: Anchor 31 in a non-leap year
- **WHEN** a monthly subscription with `billing_anchor_day` 31 has a period starting 2027-01-31T00:00:00Z and the next two periods are computed
- **THEN** the periods end at 2027-02-28T00:00:00Z and then at 2027-03-31T00:00:00Z

#### Scenario: Anchor 31 in a leap year
- **WHEN** a monthly subscription with `billing_anchor_day` 31 has a period starting 2028-01-31T00:00:00Z and the next two periods are computed
- **THEN** the periods end at 2028-02-29T00:00:00Z and then at 2028-03-31T00:00:00Z

#### Scenario: Anchor 30 across February
- **WHEN** a monthly subscription with `billing_anchor_day` 30 has a period starting 2027-01-30T08:00:00Z and the next two periods are computed
- **THEN** the periods end at 2027-02-28T08:00:00Z and then at 2027-03-30T08:00:00Z

#### Scenario: Yearly anchor on 29 February
- **WHEN** a yearly subscription with `billing_anchor_day` 29 has a period starting 2028-02-29T00:00:00Z
- **THEN** the period ends at 2029-02-28T00:00:00Z, and the following period ends at 2030-02-28T00:00:00Z

### Requirement: Subscription datetimes are timezone-aware UTC
`current_period_start`, `current_period_end`, and every invoice `period_start`, `period_end`, `issued_at` and `due_at` written by this component SHALL be timezone-aware UTC datetimes. R10 (`TIME_ZONE = "UTC"` and `USE_TZ = True` in `config/settings.py`) stays as it is, and this component relies on it.

#### Scenario: Stored subscription datetimes are aware UTC
- **WHEN** a subscription is created and then renewed by `run_billing`, and its datetimes and its invoices' datetimes are read back from the database
- **THEN** every one of them has `tzinfo` set and a UTC offset of zero

#### Scenario: Settings unchanged
- **WHEN** `django.conf.settings` is read in the test suite
- **THEN** `TIME_ZONE` equals `"UTC"` and `USE_TZ` is `True`
