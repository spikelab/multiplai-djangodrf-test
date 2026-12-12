"""Price field rules shared by the API serializer and the admin add form."""

import re

from django.core.exceptions import ValidationError

CURRENCY_INVALID = "Currency must be a 3-letter code."
REQUIRED_FOR_RECURRING = "Required for recurring prices."
EMPTY_FOR_ONE_OFF = "Must be empty for one-off prices."
INTERVAL_COUNT_TOO_LOW = "Ensure this value is greater than or equal to 1."
PERIOD_TOO_LONG = "A billing period cannot be longer than 100 years."
# The longest billing period in months. A longer one would end past the last date Python
# can hold, so every subscription to the price would fail.
MAX_PERIOD_MONTHS = 1200
MONTHS_PER_INTERVAL = {"month": 1, "year": 12}
PRICE_IMMUTABLE = "A price cannot be changed after creation; only active can be set to false."
# DRF's PrimaryKeyRelatedField message, for a product outside the price's organization.
PRODUCT_INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'


def normalize_currency(value: str) -> str:
    """The currency upper-cased; anything but three ASCII letters is refused."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{3}", value):
        raise ValidationError(CURRENCY_INVALID)
    return value.upper()


def validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None:
    """Tie `interval` and `interval_count` to `type`; raises a field-keyed `ValidationError`."""
    errors: dict[str, list[str]] = {}
    if type == "recurring":
        if not interval:
            errors["interval"] = [REQUIRED_FOR_RECURRING]
        if interval_count is None:
            errors["interval_count"] = [REQUIRED_FOR_RECURRING]
        elif interval_count < 1:
            errors["interval_count"] = [INTERVAL_COUNT_TOO_LOW]
        elif interval_count * MONTHS_PER_INTERVAL.get(interval, 1) > MAX_PERIOD_MONTHS:
            errors["interval_count"] = [PERIOD_TOO_LONG]
    elif type == "one_off":
        if interval is not None:
            errors["interval"] = [EMPTY_FOR_ONE_OFF]
        if interval_count is not None:
            errors["interval_count"] = [EMPTY_FOR_ONE_OFF]
    if errors:
        raise ValidationError(errors)
