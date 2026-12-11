"""Concurrency scenarios for organization settings."""

from django.conf import settings

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import make_membership, make_org
from tests.support import require


def identical_settings_patch() -> dict:
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme", payment_terms_days=30)
    clients = [client_for(make_membership(organization=org, role="owner").user) for _ in range(2)]
    before = audit_log.objects.filter(action="organization.updated").count()

    responses = race(
        *(
            (lambda c=c: c.patch("/api/orgs/acme/", {"payment_terms_days": 14}, format="json"))
            for c in clients
        )
    )

    org.refresh_from_db()
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "new_audit_rows": audit_log.objects.filter(action="organization.updated").count()
        - before,
        "payment_terms_days": org.payment_terms_days,
    }
