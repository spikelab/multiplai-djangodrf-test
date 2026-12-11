from decimal import Decimal

from rest_framework import serializers

from catalog.fields import CurrencyField
from catalog.models import Price
from customers.models import Customer
from invoicing.models import Invoice, LineItem
from tenancy.fields import TenantPrimaryKeyRelatedField


class LineItemReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = LineItem
        fields = (
            "id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate",
            "subtotal", "discount", "tax", "total",
        )  # fmt: skip
        read_only_fields = fields


class InvoiceReadSerializer(serializers.ModelSerializer):
    lines = LineItemReadSerializer(many=True, read_only=True)
    amount_due = serializers.IntegerField(read_only=True)

    class Meta:
        model = Invoice
        fields = (
            "id", "organization", "customer", "currency", "discount_percent", "number",
            "status", "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited",
            "amount_refunded", "amount_due", "issued_at", "due_at", "period_start",
            "period_end", "created_at", "updated_at", "lines", "subscription",
        )  # fmt: skip
        read_only_fields = fields


class InvoiceUpdateSerializer(serializers.Serializer):
    """The draft fields a PATCH may change; any other key sent is ignored."""

    customer = TenantPrimaryKeyRelatedField(queryset=Customer.objects.all())
    discount_percent = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
    )


class InvoiceCreateSerializer(InvoiceUpdateSerializer):
    # No max_length, so "EURO" gets the currency message rather than a length one.
    currency = CurrencyField()


class LineItemUpdateSerializer(serializers.Serializer):
    """The line fields a PATCH may change. `invoice` is not one, so a value sent for it is
    neither looked up nor applied."""

    description = serializers.CharField(
        max_length=LineItem._meta.get_field("description").max_length
    )
    quantity = serializers.IntegerField(min_value=1)
    unit_amount = serializers.IntegerField(min_value=0, required=False)
    price = TenantPrimaryKeyRelatedField(
        queryset=Price.objects.all(), required=False, allow_null=True
    )
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
    )


class LineItemCreateSerializer(LineItemUpdateSerializer):
    invoice = TenantPrimaryKeyRelatedField(queryset=Invoice.objects.all())

    def validate(self, attrs: dict) -> dict:
        # Without a price there is nothing to copy `unit_amount` from.
        if attrs.get("price") is None and "unit_amount" not in attrs:
            message = self.fields["unit_amount"].error_messages["required"]
            raise serializers.ValidationError({"unit_amount": [message]})
        return attrs
