"""Concurrency scenarios for customers."""

from django.conf import settings

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import make_customer, make_membership, make_org
from tests.support import require


def concurrent_archive() -> dict:
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    clients = [client_for(make_membership(organization=org, role="member").user) for _ in range(2)]
    url = f"/api/orgs/acme/customers/{customer.pk}/archive/"

    responses = race(*((lambda c=c: c.post(url)) for c in clients))

    customer.refresh_from_db()
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "archived_rows": audit_log.objects.filter(
            action="customer.archived", object_type="customer", object_id=customer.pk
        ).count(),
        "archived_at_set": customer.archived_at is not None,
    }
