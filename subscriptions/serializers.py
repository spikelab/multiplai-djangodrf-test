from rest_framework import serializers

from catalog.models import Price
from customers.models import Customer
from subscriptions.models import Subscription
from tenancy.fields import TenantPrimaryKeyRelatedField


class SubscriptionSerializer(serializers.ModelSerializer):
    """The read form, also the `data` of subscription audit rows."""

    class Meta:
        model = Subscription
        fields = (
            "id", "organization", "customer", "price", "status", "current_period_start",
            "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at",
            "updated_at",
        )  # fmt: skip
        read_only_fields = fields


class SubscriptionCreateSerializer(serializers.Serializer):
    """What a client may send on create; every other field is set by the server."""

    customer = TenantPrimaryKeyRelatedField(queryset=Customer.objects.all())
    price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all())


class SubscriptionUpdateSerializer(serializers.Serializer):
    """What a client may send on PATCH: only `price`; every other field is ignored."""

    price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all(), required=False)
