from decimal import Decimal

from rest_framework import serializers

from catalog.fields import CurrencyField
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
            "period_end", "created_at", "updated_at", "lines",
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
