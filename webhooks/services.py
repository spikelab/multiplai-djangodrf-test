"""Webhook writes: fan-out of audited events into pending deliveries, attempts and redelivery."""

import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.serializers import DateTimeField

from audit import services as audit_services
from audit.models import AuditLog
from tenancy import hooks, locking
from tenancy.exceptions import Conflict
from tenancy.guard import recheck_caller
from tenancy.roles import Role
from webhooks.events import EVENT_TYPES
from webhooks.messages import DELIVERY_NOT_PENDING, ONLY_FAILED_REDELIVER
from webhooks.models import DeliveryStatus, WebhookDelivery, WebhookEndpoint
from webhooks.serializers import WebhookDeliverySerializer

MAX_ATTEMPTS = 5


class DeliveryNotPending(Exception):
    """An attempt was recorded on a delivery that is already succeeded or failed."""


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


def _backoff(attempts: int) -> timedelta:
    """Wait after failure number `attempts`: 1, 2, 4, 8 and 16 minutes."""
    return timedelta(minutes=2 ** (attempts - 1))


def _audit_delivery(delivery: WebhookDelivery, *, actor, action: str, from_state: str) -> None:
    """Audit a delivery's change to its current status, with its read form as `data`."""
    audit_services.record_event(
        delivery.endpoint.organization,
        actor,
        action,
        delivery,
        from_state,
        delivery.status,
        WebhookDeliverySerializer(delivery).data,
    )


def record_attempt(
    delivery: WebhookDelivery, ok: bool, error: str | None = None
) -> WebhookDelivery:
    """Record one delivery attempt, checked against the row as it stands under the write lock.

    Only `delivery.pk` is used: a stale instance cannot bypass the pending check. A lock that
    cannot be taken in time raises the raw `OperationalError` to the caller.
    """
    hooks.before_transaction("webhooks.record_attempt", delivery_id=delivery.pk)
    with transaction.atomic():
        locking.lock_row(WebhookDelivery, delivery.pk)
        fresh = WebhookDelivery.objects.select_related("endpoint__organization").get(pk=delivery.pk)
        if fresh.status != DeliveryStatus.PENDING:
            raise DeliveryNotPending(DELIVERY_NOT_PENDING.format(id=fresh.pk, status=fresh.status))

        fresh.attempts += 1
        if ok:
            fresh.status = DeliveryStatus.SUCCEEDED
            fresh.next_attempt_at = None
            fresh.save(update_fields=["attempts", "status", "next_attempt_at"])
            _audit_delivery(
                fresh,
                actor=None,
                action="webhook_delivery.succeeded",
                from_state=DeliveryStatus.PENDING,
            )
            return fresh

        fresh.last_error = error or ""
        # Kept on a failed delivery: it records when the next attempt would have been due.
        fresh.next_attempt_at = timezone.now() + _backoff(fresh.attempts)
        if fresh.attempts >= MAX_ATTEMPTS:
            fresh.status = DeliveryStatus.FAILED
        fresh.save(update_fields=["attempts", "status", "next_attempt_at", "last_error"])
        if fresh.status == DeliveryStatus.FAILED:
            _audit_delivery(
                fresh,
                actor=None,
                action="webhook_delivery.failed",
                from_state=DeliveryStatus.PENDING,
            )
        return fresh


def redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery:
    """Reset a failed delivery to pending, checked against the row under the write lock.

    The organization id comes from the instance: an endpoint's organization never changes.
    """
    hooks.before_transaction("webhooks.redeliver", delivery_id=delivery.pk)
    with transaction.atomic():
        locking.lock_row(WebhookDelivery, delivery.pk)
        recheck_caller(
            organization_id=delivery.endpoint.organization_id, user=actor, min_role=Role.ADMIN
        )
        fresh = (
            WebhookDelivery.objects.select_for_update()
            .select_related("endpoint__organization")
            .filter(pk=delivery.pk)
            .first()
        )
        if fresh is None:
            raise NotFound()
        if fresh.status != DeliveryStatus.FAILED:
            raise Conflict(ONLY_FAILED_REDELIVER)

        fresh.status = DeliveryStatus.PENDING
        fresh.attempts = 0
        fresh.last_error = ""
        fresh.next_attempt_at = timezone.now()
        fresh.save(update_fields=["status", "attempts", "last_error", "next_attempt_at"])
        _audit_delivery(
            fresh,
            actor=actor,
            action="webhook_delivery.redelivered",
            from_state=DeliveryStatus.FAILED,
        )
        return fresh
