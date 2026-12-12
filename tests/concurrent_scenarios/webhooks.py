"""Concurrency scenarios for webhook delivery attempts."""

from tests.concurrent_scenarios import race_calls
from tests.factories import make_webhook_delivery
from tests.support import require


def _race_attempts(**kwargs):
    services = require("webhooks.services")
    delivery_model = require("webhooks.models").WebhookDelivery
    delivery = make_webhook_delivery(status="pending", attempts=0)
    pk = delivery.pk

    # Each thread loads its own instance, on its own connection.
    def attempt():
        services.record_attempt(delivery_model.objects.get(pk=pk), **kwargs)

    results = race_calls(attempt, attempt)
    fresh = delivery_model.objects.get(pk=pk)
    return pk, results, fresh


def concurrent_final_attempts() -> dict:
    audit_log = require("audit.models").AuditLog
    pk, results, fresh = _race_attempts(ok=True)
    return {
        "results": results,
        "status": str(fresh.status),
        "attempts": fresh.attempts,
        "succeeded_rows": audit_log.objects.filter(
            action="webhook_delivery.succeeded", object_type="webhookdelivery", object_id=pk
        ).count(),
    }


def concurrent_failures() -> dict:
    _, results, fresh = _race_attempts(ok=False, error="x")
    return {"results": results, "status": str(fresh.status), "attempts": fresh.attempts}
