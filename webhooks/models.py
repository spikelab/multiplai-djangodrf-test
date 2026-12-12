from django.db import models


class DeliveryStatus(models.TextChoices):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class WebhookEndpoint(models.Model):
    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, related_name="webhook_endpoints"
    )
    url = models.URLField(max_length=200)
    event_types = models.JSONField(default=list)
    active = models.BooleanField(default=True)
    signing_secret = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.url} (org {self.organization_id})"


class WebhookDelivery(models.Model):
    endpoint = models.ForeignKey(
        "webhooks.WebhookEndpoint", on_delete=models.PROTECT, related_name="deliveries"
    )
    event_type = models.CharField(max_length=64)
    payload = models.JSONField()
    status = models.CharField(
        max_length=16, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING
    )
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True)
    last_error = models.TextField(default="", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.event_type} -> endpoint {self.endpoint_id} ({self.status})"
