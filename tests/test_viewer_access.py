import pytest

from tests.api import client_for
from tests.factories import (
    make_customer,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_user,
)
from tests.support import require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}


def _models():
    tenancy = require("tenancy.models")
    catalog = require("catalog.models")
    price_model = getattr(catalog, "Price", None)
    assert price_model is not None, "Implement catalog.models.Price"
    return (
        tenancy.Organization,
        tenancy.Membership,
        require("customers.models").Customer,
        catalog.Product,
        price_model,
        require("audit.models").AuditLog,
    )


def _snapshot():
    organization, membership, customer, product, price, audit_log = _models()
    return {
        "organizations": sorted(
            organization.objects.values_list("id", "name", "slug", "payment_terms_days")
        ),
        "memberships": sorted(membership.objects.values_list("id", "user_id", "role")),
        "customers": sorted(customer.objects.values_list("id", "name", "email")),
        "products": sorted(product.objects.values_list("id", "name", "active")),
        "prices": sorted(price.objects.values_list("id", "product_id", "unit_amount", "active")),
        "audit_rows": audit_log.objects.count(),
    }


def _viewer_of_acme():
    org = make_org(name="Acme", slug="acme", payment_terms_days=30)
    product = make_product(organization=org, name="Hosting")
    make_price(product)
    make_customer(organization=org, name="Buyer", email="buyer@example.com")
    make_membership(organization=org, role="owner")
    viewer = make_membership(organization=org, role="viewer")
    return org, product, client_for(viewer.user)


def test_viewer_reads_this_components_tenant_data():
    _, _, client = _viewer_of_acme()

    settings_response = client.get("/api/orgs/acme/")
    lists = {
        name: client.get(f"/api/orgs/acme/{name}/")
        for name in ("memberships", "customers", "products", "prices")
    }

    assert settings_response.status_code == 200
    assert settings_response.json()["slug"] == "acme"
    for name, response in lists.items():
        assert response.status_code == 200, name
        assert response.json()["count"] >= 1, name
    assert lists["prices"].json()["results"][0]["currency"] == "USD"


def test_viewer_writes_are_refused_and_change_nothing():
    _, product, client = _viewer_of_acme()
    outsider = make_user()
    before = _snapshot()

    responses = {
        "customers": client.post(
            "/api/orgs/acme/customers/", {"name": "New", "email": "new@example.com"}
        ),
        "products": client.post("/api/orgs/acme/products/", {"name": "Storage"}),
        "prices": client.post(
            "/api/orgs/acme/prices/",
            {"product": product.pk, "currency": "usd", "unit_amount": 1999, "type": "one_off"},
        ),
        "memberships": client.post(
            "/api/orgs/acme/memberships/", {"username": outsider.username, "role": "viewer"}
        ),
        "organization": client.patch("/api/orgs/acme/", {"payment_terms_days": 14}),
    }

    for name, response in responses.items():
        assert response.status_code == 403, name
        assert response.json() == FORBIDDEN, name
    assert _snapshot() == before
