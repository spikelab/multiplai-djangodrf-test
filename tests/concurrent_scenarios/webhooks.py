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


def concurrent_redelivers() -> dict:
    from tests.api import client_for
    from tests.concurrent_scenarios import race
    from tests.factories import make_membership, make_org, make_webhook_endpoint

    delivery_model = require("webhooks.models").WebhookDelivery
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    delivery = make_webhook_delivery(
        endpoint=make_webhook_endpoint(organization=org),
        status="failed",
        attempts=5,
        last_error="timeout 5",
    )
    clients = [client_for(make_membership(organization=org, role="admin").user) for _ in range(2)]
    url = f"/api/orgs/acme/webhook-deliveries/{delivery.pk}/redeliver/"

    responses = race(*((lambda c=c: c.post(url)) for c in clients))

    fresh = delivery_model.objects.get(pk=delivery.pk)
    return {
        "statuses": [r["status"] for r in responses],
        "bodies": [r["body"] for r in responses],
        "status": str(fresh.status),
        "attempts": fresh.attempts,
        "redelivered_rows": audit_log.objects.filter(
            action="webhook_delivery.redelivered",
            object_type="webhookdelivery",
            object_id=delivery.pk,
        ).count(),
    }


def concurrent_endpoint_deactivations() -> dict:
    from tests.api import client_for
    from tests.concurrent_scenarios import race
    from tests.factories import make_membership, make_org, make_webhook_endpoint

    endpoint_model = require("webhooks.models").WebhookEndpoint
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    endpoint = make_webhook_endpoint(organization=org, active=True)
    clients = [client_for(make_membership(organization=org, role="admin").user) for _ in range(2)]
    url = f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/"

    responses = race(
        *((lambda c=c: c.patch(url, {"active": False}, format="json")) for c in clients)
    )

    rows = audit_log.objects.filter(
        action="webhook_endpoint.updated", object_type="webhookendpoint", object_id=endpoint.pk
    ).order_by("id")
    return {
        "statuses": [r["status"] for r in responses],
        "bodies": [r["body"] for r in responses],
        "active": endpoint_model.objects.get(pk=endpoint.pk).active,
        "updated_rows": [[row.from_state, row.to_state] for row in rows],
    }
