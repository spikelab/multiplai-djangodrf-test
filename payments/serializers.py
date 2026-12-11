from rest_framework import serializers

from catalog.fields import CurrencyField
from invoicing.models import Invoice
from payments.models import CreditNote, Payment, Refund
from tenancy.fields import TenantPrimaryKeyRelatedField


class PaymentReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = (
            "id", "organization", "invoice", "amount", "currency", "method", "received_at",
            "created_at",
        )  # fmt: skip
        read_only_fields = fields


class PaymentCreateSerializer(serializers.Serializer):
    """What a client may send; `currency` and `received_at` default in the service."""

    invoice = TenantPrimaryKeyRelatedField(queryset=Invoice.objects.all())
    amount = serializers.IntegerField(min_value=1)
    method = serializers.CharField(max_length=Payment._meta.get_field("method").max_length)
    currency = CurrencyField(required=False)
    received_at = serializers.DateTimeField(required=False)


class RefundReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Refund
        fields = ("id", "organization", "payment", "amount", "reason", "created_at")
        read_only_fields = fields


class RefundCreateSerializer(serializers.Serializer):
    payment = TenantPrimaryKeyRelatedField(queryset=Payment.objects.all())
    amount = serializers.IntegerField(min_value=1)
    reason = serializers.CharField()


class CreditNoteReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = CreditNote
        fields = ("id", "organization", "invoice", "amount", "reason", "created_at")
        read_only_fields = fields


class CreditNoteCreateSerializer(serializers.Serializer):
    invoice = TenantPrimaryKeyRelatedField(queryset=Invoice.objects.all())
    amount = serializers.IntegerField(min_value=1)
    reason = serializers.CharField()
