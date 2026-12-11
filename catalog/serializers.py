from django.core.validators import MaxValueValidator
from rest_framework import serializers

from catalog.fields import CurrencyField
from catalog.models import Price, Product
from catalog.validation import validate_price_fields
from tenancy.fields import TenantPrimaryKeyRelatedField


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ("id", "name", "active")
        read_only_fields = ("id",)


def _column_max(field_name: str) -> int:
    """The bound of the model field's own MaxValueValidator, which the admin ModelForm applies.

    Reusing it keeps the API and admin in agreement, and an oversized integer gets a 400
    instead of overflowing SQLite's INTEGER on insert.
    """
    field = Price._meta.get_field(field_name)
    return min(v.limit_value for v in field.validators if isinstance(v, MaxValueValidator))


MAX_UNIT_AMOUNT = _column_max("unit_amount")
MAX_INTERVAL_COUNT = _column_max("interval_count")


class PriceSerializer(serializers.ModelSerializer):
    product = TenantPrimaryKeyRelatedField(queryset=Product.objects.all())
    currency = CurrencyField()
    unit_amount = serializers.IntegerField(min_value=0, max_value=MAX_UNIT_AMOUNT)
    # No min_value: the >= 1 rule comes from validate_price_fields.
    interval_count = serializers.IntegerField(
        allow_null=True, required=False, max_value=MAX_INTERVAL_COUNT
    )

    class Meta:
        model = Price
        fields = (
            "id",
            "product",
            "currency",
            "unit_amount",
            "type",
            "interval",
            "interval_count",
            "active",
        )
        read_only_fields = ("id",)
        # The model field is blank=True only to pair with null=True; "" is never an interval.
        extra_kwargs = {"interval": {"allow_blank": False}}

    def validate(self, attrs: dict) -> dict:
        validate_price_fields(attrs["type"], attrs.get("interval"), attrs.get("interval_count"))
        return attrs
