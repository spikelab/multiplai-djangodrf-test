from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from catalog.validation import CURRENCY_INVALID, normalize_currency


class CurrencyField(serializers.CharField):
    """A three-letter currency code, stored upper case."""

    # A blank value never reaches to_internal_value, so it gets the same message here.
    default_error_messages = {"blank": CURRENCY_INVALID}

    def to_internal_value(self, data) -> str:
        value = super().to_internal_value(data)
        try:
            return normalize_currency(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(CURRENCY_INVALID) from exc
