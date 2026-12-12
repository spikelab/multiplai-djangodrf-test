"""Concurrency scenarios for subscriptions."""

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import (
    make_customer,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
)
from tests.support import require


def concurrent_immediate_cancels() -> dict:
    subscription_model = require("subscriptions.models").Subscription
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    price = make_price(
        make_product(organization=org, name="Pro plan"),
        type="recurring",
        interval="month",
        interval_count=1,
        unit_amount=1000,
    )
    sub = make_subscription(org, make_customer(organization=org), price)
    clients = [client_for(make_membership(organization=org, role="admin").user) for _ in range(2)]
    url = f"/api/orgs/acme/subscriptions/{sub.pk}/cancel/"

    responses = race(
        *((lambda c=c: c.post(url, {"at_period_end": False}, format="json")) for c in clients)
    )

    return {
        "statuses": [r["status"] for r in responses],
        "bodies": [r["body"] for r in responses],
        "final_status": subscription_model.objects.get(pk=sub.pk).status,
        "canceled_rows": audit_log.objects.filter(
            action="subscription.canceled", object_type="subscription", object_id=sub.pk
        ).count(),
    }
