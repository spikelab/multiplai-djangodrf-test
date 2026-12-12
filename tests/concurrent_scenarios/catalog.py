"""Concurrency scenarios for the catalog."""

from django.conf import settings

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import make_membership, make_org, make_product
from tests.support import require


def concurrent_product_deactivate() -> dict:
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    product = make_product(organization=org, name="Hosting")
    clients = [client_for(make_membership(organization=org, role="admin").user) for _ in range(2)]
    url = f"/api/orgs/acme/products/{product.pk}/"

    responses = race(
        *((lambda c=c: c.patch(url, {"active": False}, format="json")) for c in clients)
    )

    product.refresh_from_db()
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "deactivated_rows": list(
            audit_log.objects.filter(
                action="product.deactivated", object_type="product", object_id=product.pk
            ).values("from_state", "to_state")
        ),
        "activated_rows": audit_log.objects.filter(action="product.activated").count(),
        "active": product.active,
    }


def concurrent_price_deactivate() -> dict:
    from tests.factories import make_price

    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    price = make_price(make_product(organization=org, name="Hosting"), unit_amount=1999)
    clients = [client_for(make_membership(organization=org, role="admin").user) for _ in range(2)]
    url = f"/api/orgs/acme/prices/{price.pk}/"

    responses = race(
        *((lambda c=c: c.patch(url, {"active": False}, format="json")) for c in clients)
    )

    price.refresh_from_db()
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "deactivated_rows": list(
            audit_log.objects.filter(
                action="price.deactivated", object_type="price", object_id=price.pk
            ).values("from_state", "to_state")
        ),
        "active": price.active,
        "unit_amount": price.unit_amount,
    }
