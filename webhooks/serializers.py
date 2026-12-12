from rest_framework import serializers

from webhooks.models import WebhookDelivery


class WebhookDeliverySerializer(serializers.ModelSerializer):
    """The delivery read form, also the `data` of delivery audit rows."""

    class Meta:
        model = WebhookDelivery
        fields = (
            "id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at",
            "last_error",
        )  # fmt: skip
        read_only_fields = fields
