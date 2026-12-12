"""Webhook writes: fan-out of audited events into pending deliveries."""

import secrets

from django.utils import timezone
from rest_framework.serializers import DateTimeField

from audit.models import AuditLog
from webhooks.events import EVENT_TYPES
from webhooks.models import DeliveryStatus, WebhookDelivery, WebhookEndpoint


def generate_signing_secret() -> str:
    return secrets.token_urlsafe(32)


def _event_payload(entry: AuditLog) -> dict:
    """The delivery body: the audit row's own snapshot, never a second one."""
    return {
        "type": entry.action,
        "created_at": DateTimeField().to_representation(entry.created_at),
        "organization": entry.organization.slug,
        "data": entry.data,
    }


def enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]:
    """Store one pending delivery per active endpoint of the entry's organization subscribed to it.

    Runs in the caller's transaction, so the deliveries commit or roll back with the audit row.
    """
    if entry.action not in EVENT_TYPES:
        return []
    endpoints = WebhookEndpoint.objects.filter(
        organization_id=entry.organization_id, active=True
    ).order_by("id")
    # Filtered in Python: SQLite's JSONField has no `contains` lookup.
    subscribed = [ep for ep in endpoints if entry.action in ep.event_types]
    if not subscribed:
        return []
    payload = _event_payload(entry)
    now = timezone.now()
    return WebhookDelivery.objects.bulk_create(
        WebhookDelivery(
            endpoint=endpoint,
            event_type=entry.action,
            payload=payload,
            status=DeliveryStatus.PENDING,
            attempts=0,
            last_error="",
            next_attempt_at=now,
        )
        for endpoint in subscribed
    )
