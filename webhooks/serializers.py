from rest_framework import serializers
from rest_framework.fields import empty

from webhooks.events import normalize_event_types
from webhooks.models import WebhookDelivery, WebhookEndpoint


class WebhookDeliverySerializer(serializers.ModelSerializer):
    """The delivery read form, also the `data` of delivery audit rows."""

    class Meta:
        model = WebhookDelivery
        fields = (
            "id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at",
            "last_error",
        )  # fmt: skip
        read_only_fields = fields


class WebhookEndpointSerializer(serializers.ModelSerializer):
    """The endpoint read form, also the `data` of endpoint audit rows. Never shows the secret."""

    class Meta:
        model = WebhookEndpoint
        fields = ("id", "organization", "url", "event_types", "active", "created_at")
        read_only_fields = fields


class WebhookEndpointCreateSerializer(WebhookEndpointSerializer):
    """The 201 body of a create: the only response that shows the signing secret."""

    class Meta(WebhookEndpointSerializer.Meta):
        fields = (*WebhookEndpointSerializer.Meta.fields, "signing_secret")
        read_only_fields = fields


class OptionalBooleanField(serializers.BooleanField):
    """A boolean that a form body may leave out, just as a JSON body may.

    DRF reads a missing form field as an unchecked checkbox, i.e. `False`. Here a missing field
    stays absent, so create falls back to the default and PUT keeps the stored value.
    """

    default_empty_html = empty


class WebhookEndpointWriteSerializer(serializers.Serializer):
    """The create, PUT and PATCH body. Client `organization` and `signing_secret` are ignored."""

    url = serializers.URLField(max_length=200)
    event_types = serializers.ListField(child=serializers.CharField())
    active = OptionalBooleanField(required=False)

    def validate_event_types(self, value):
        return normalize_event_types(value)
