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


class PriceSerializer(serializers.ModelSerializer):
    product = TenantPrimaryKeyRelatedField(queryset=Product.objects.all())
    currency = CurrencyField()
    unit_amount = serializers.IntegerField(min_value=0)
    # No min_value: the >= 1 rule comes from validate_price_fields.
    interval_count = serializers.IntegerField(allow_null=True, required=False)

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

    def validate(self, attrs: dict) -> dict:
        validate_price_fields(attrs["type"], attrs.get("interval"), attrs.get("interval_count"))
        return attrs
