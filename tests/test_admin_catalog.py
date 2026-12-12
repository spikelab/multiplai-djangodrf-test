"""Operators view customers, catalogue and audit rows in Django admin; prices stay immutable."""

import pytest
from django.contrib import admin as django_admin
from django.forms.models import model_to_dict
from django.test import Client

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

PRICE_ADD = "/admin/catalog/price/add/"
PRICE_IMMUTABLE = "A price cannot be changed after creation; only active can be set to false."


def _audit_model():
    return require("audit.models").AuditLog


def _price_model():
    return require("catalog.models").Price


def _change(app, model, pk):
    return f"/admin/{app}/{model}/{pk}/change/"


def _delete(app, model, pk):
    return f"/admin/{app}/{model}/{pk}/delete/"


@pytest.fixture
def root():
    return make_user(username="root", is_staff=True, is_superuser=True)


@pytest.fixture
def admin_client(root):
    client = Client()
    client.force_login(root)
    return client


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def beta():
    return make_org(name="Beta", slug="beta")


def _page(client, url):
    """GET an admin form page and return it with the POST data a browser would submit."""
    page = client.get(url)
    assert page.status_code == 200, f"GET {url} -> {page.status_code}"
    data = {}
    for bound_field in page.context["adminform"].form:
        value = bound_field.value()
        if value is None or value is False:
            continue
        data[bound_field.html_name] = "on" if value is True else value
    return page, data


def _form_errors(response):
    assert response.status_code == 200, f"expected the form again, got {response.status_code}"
    return response.context["adminform"].form.errors


def _price_state(price):
    fresh = type(price).objects.get(pk=price.pk)
    return model_to_dict(fresh)


def _audit_row(org, actor):
    return _audit_model().objects.create(
        organization=org,
        actor=actor,
        action="customer.archived",
        object_type="customer",
        object_id=1,
        from_state="active",
        to_state="archived",
        data={"id": 1},
    )


# --- Registrations and changelists ----------------------------------------------------------


def test_catalogue_and_audit_admins_are_registered_with_the_named_classes():
    customers_admin = require("customers.admin")
    catalog_admin = require("catalog.admin")
    audit_admin = require("audit.admin")

    registry = django_admin.site._registry
    assert isinstance(registry[require("customers.models").Customer], customers_admin.CustomerAdmin)
    assert isinstance(registry[require("catalog.models").Product], catalog_admin.ProductAdmin)
    assert isinstance(registry[_price_model()], catalog_admin.PriceAdmin)
    assert isinstance(registry[_audit_model()], audit_admin.AuditLogAdmin)


def test_superuser_sees_every_changelist(admin_client, root, acme):
    make_membership(user=root, organization=acme, role="owner")
    make_customer(organization=acme)
    make_price(product=make_product(organization=acme))
    _audit_row(acme, root)

    for url in (
        "/admin/tenancy/organization/",
        "/admin/tenancy/membership/",
        "/admin/customers/customer/",
        "/admin/catalog/product/",
        "/admin/catalog/price/",
        "/admin/audit/auditlog/",
    ):
        response = admin_client.get(url)
        assert response.status_code == 200, f"GET {url} -> {response.status_code}"


def test_customer_changelist_is_not_tenant_scoped(admin_client, acme, beta):
    make_customer(organization=acme, name="Acme Buyer", email="buyer@acme.example")
    make_customer(organization=beta, name="Beta Buyer", email="buyer@beta.example")

    response = admin_client.get("/admin/customers/customer/")

    assert response.status_code == 200
    body = response.content.decode()
    assert "Acme Buyer" in body
    assert "Beta Buyer" in body


# --- Price immutability ---------------------------------------------------------------------


def test_price_change_page_offers_only_active(admin_client, acme):
    price = make_price(product=make_product(organization=acme))

    page = admin_client.get(_change("catalog", "price", price.pk))

    assert page.status_code == 200
    assert list(page.context["adminform"].form.fields) == ["active"]


def test_posted_changes_to_fields_other_than_active_are_not_applied(admin_client, acme, beta):
    product = make_product(organization=acme)
    price = make_price(
        product=product, currency="USD", unit_amount=1999, type="one_off", active=True
    )
    other_acme_product = make_product(organization=acme)
    before = _price_state(price)
    audit_count = _audit_model().objects.count()
    url = _change("catalog", "price", price.pk)
    _, data = _page(admin_client, url)
    data.update(
        {
            "unit_amount": "2500",
            "currency": "EUR",
            "type": "recurring",
            "interval": "month",
            "interval_count": "3",
            "product": str(other_acme_product.pk),
            "organization": str(beta.pk),
        }
    )

    response = admin_client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    assert _price_state(price) == before
    assert _audit_model().objects.count() == audit_count


def test_posting_active_false_deactivates_the_price_and_nothing_else(admin_client, acme):
    price = make_price(product=make_product(organization=acme), active=True)
    before = _price_state(price)
    audit_count = _audit_model().objects.count()
    url = _change("catalog", "price", price.pk)
    _, data = _page(admin_client, url)
    data.pop("active", None)
    data["unit_amount"] = "1"

    response = admin_client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    after = _price_state(price)
    assert after["active"] is False
    assert {k: v for k, v in after.items() if k != "active"} == {
        k: v for k, v in before.items() if k != "active"
    }
    assert _audit_model().objects.count() == audit_count


def test_reactivating_a_price_is_refused_with_a_form_error(admin_client, acme):
    price = make_price(product=make_product(organization=acme), active=False)
    before = _price_state(price)
    url = _change("catalog", "price", price.pk)
    _, data = _page(admin_client, url)
    data["active"] = "on"

    response = admin_client.post(url, data)

    errors = _form_errors(response)
    assert PRICE_IMMUTABLE in [message for messages in errors.values() for message in messages]
    assert _price_state(price) == before
    assert before["active"] is False


def test_price_delete_confirmation_is_forbidden(admin_client, acme):
    price = make_price(product=make_product(organization=acme))
    before = _price_state(price)
    url = _delete("catalog", "price", price.pk)

    assert admin_client.get(url).status_code == 403
    response = admin_client.post(url, {"post": "yes"})

    assert response.status_code == 403
    assert _price_state(price) == before


def test_bulk_delete_action_removes_no_price_and_no_audit_row(admin_client, root, acme):
    price = make_price(product=make_product(organization=acme))
    row = _audit_row(acme, root)

    for changelist, pk in (
        ("/admin/catalog/price/", price.pk),
        ("/admin/audit/auditlog/", row.pk),
    ):
        page = admin_client.get(changelist)
        assert page.status_code == 200
        action_form = page.context.get("action_form")
        if action_form is not None:
            choices = [value for value, _ in action_form.fields["action"].choices]
            assert "delete_selected" not in choices, changelist
        admin_client.post(
            changelist, {"action": "delete_selected", "_selected_action": [pk], "post": "yes"}
        )

    assert _price_model().objects.filter(pk=price.pk).exists()
    assert _audit_model().objects.filter(pk=row.pk).exists()


# --- Price add form -------------------------------------------------------------------------


def _price_add_data(org, product, **overrides):
    data = {
        "organization": str(org.pk),
        "product": str(product.pk),
        "currency": "USD",
        "unit_amount": "500",
        "type": "one_off",
        "interval": "",
        "interval_count": "",
        "active": "on",
    }
    data.update(overrides)
    return data


def test_price_add_form_uses_the_add_form_and_upper_cases_currency(admin_client, acme):
    catalog_admin = require("catalog.admin")
    product = make_product(organization=acme)
    page = admin_client.get(PRICE_ADD)
    assert page.status_code == 200
    assert isinstance(page.context["adminform"].form, catalog_admin.PriceAddForm)
    audit_count = _audit_model().objects.count()

    response = admin_client.post(
        PRICE_ADD,
        _price_add_data(
            acme, product, currency="eur", type="recurring", interval="month", interval_count="1"
        ),
    )

    assert response.status_code == 302, response.content.decode()[:2000]
    price = _price_model().objects.get(product=product)
    assert price.organization_id == acme.pk
    assert (price.currency, price.unit_amount, price.type) == ("EUR", 500, "recurring")
    assert (price.interval, price.interval_count, price.active) == ("month", 1, True)
    assert _audit_model().objects.count() == audit_count


def test_recurring_price_without_interval_is_refused(admin_client, acme):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(
        PRICE_ADD, _price_add_data(acme, product, type="recurring", interval_count="1")
    )

    assert _form_errors(response)["interval"] == ["Required for recurring prices."]
    assert _price_model().objects.count() == count


def test_recurring_price_longer_than_100_years_is_refused(admin_client, acme):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(
        PRICE_ADD,
        _price_add_data(acme, product, type="recurring", interval="year", interval_count="101"),
    )

    assert _form_errors(response)["interval_count"] == [
        "A billing period cannot be longer than 100 years."
    ]
    assert _price_model().objects.count() == count


def test_price_for_a_product_of_another_organization_is_refused(admin_client, acme, beta):
    beta_product = make_product(organization=beta)
    count = _price_model().objects.count()

    response = admin_client.post(PRICE_ADD, _price_add_data(acme, beta_product))

    assert _form_errors(response)["product"] == [
        f'Invalid pk "{beta_product.pk}" - object does not exist.'
    ]
    assert _price_model().objects.count() == count


def test_recurring_price_with_interval_count_zero_is_refused(admin_client, acme):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(
        PRICE_ADD,
        _price_add_data(acme, product, type="recurring", interval="month", interval_count="0"),
    )

    assert _form_errors(response)["interval_count"] == [
        "Ensure this value is greater than or equal to 1."
    ]
    assert _price_model().objects.count() == count


@pytest.mark.parametrize(
    ("price_type", "interval", "message"),
    [
        ("recurring", "month", "Ensure this value is greater than or equal to 1."),
        ("one_off", "", "Must be empty for one-off prices."),
    ],
)
def test_negative_interval_count_gets_the_api_message(
    admin_client, acme, price_type, interval, message
):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(
        PRICE_ADD,
        _price_add_data(acme, product, type=price_type, interval=interval, interval_count="-1"),
    )

    assert _form_errors(response)["interval_count"] == [message]
    assert _price_model().objects.count() == count


@pytest.mark.parametrize("currency", ["US1", "USDX"])
def test_bad_currency_is_refused_with_the_api_message(admin_client, acme, currency):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(PRICE_ADD, _price_add_data(acme, product, currency=currency))

    assert _form_errors(response)["currency"] == ["Currency must be a 3-letter code."]
    assert _price_model().objects.count() == count


def test_one_off_price_with_an_interval_is_refused(admin_client, acme):
    product = make_product(organization=acme)
    count = _price_model().objects.count()

    response = admin_client.post(PRICE_ADD, _price_add_data(acme, product, interval="month"))

    assert _form_errors(response)["interval"] == ["Must be empty for one-off prices."]
    assert _price_model().objects.count() == count


# --- Read-only organization -----------------------------------------------------------------


def test_customer_organization_is_fixed_on_the_change_page(admin_client, acme, beta):
    customer = make_customer(organization=acme, name="C", email="c@example.com")
    audit_count = _audit_model().objects.count()
    url = _change("customers", "customer", customer.pk)
    page, data = _page(admin_client, url)
    assert "organization" not in page.context["adminform"].form.fields
    data.update({"organization": str(beta.pk), "name": "Renamed"})

    response = admin_client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    customer.refresh_from_db()
    assert customer.organization_id == acme.pk
    assert customer.name == "Renamed"
    assert _audit_model().objects.count() == audit_count


def test_customer_email_clash_on_the_change_page_is_a_form_error(admin_client, acme, beta):
    make_customer(organization=acme, name="Buyer", email="buyer@example.com")
    customer = make_customer(organization=acme, name="Other", email="other@example.com")
    make_customer(organization=beta, name="Beta Buyer", email="shared@example.com")
    url = _change("customers", "customer", customer.pk)
    _, data = _page(admin_client, url)
    data["email"] = "BUYER@Example.com"

    response = admin_client.post(url, data)

    assert _form_errors(response)["email"] == [
        "A customer with this email already exists in this organization."
    ]
    customer.refresh_from_db()
    assert (customer.organization_id, customer.email) == (acme.pk, "other@example.com")
    assert acme.customers.filter(email__iexact="buyer@example.com").count() == 1

    # The same email in another organization is not a clash.
    data["email"] = "SHARED@example.com"
    response = admin_client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    customer.refresh_from_db()
    assert customer.email == "SHARED@example.com"


def test_customer_email_clash_on_the_add_page_gets_the_api_message(admin_client, acme):
    make_customer(organization=acme, name="Buyer", email="buyer@example.com")
    count = acme.customers.count()

    response = admin_client.post(
        "/admin/customers/customer/add/",
        {"organization": str(acme.pk), "name": "Dup", "email": "Buyer@EXAMPLE.com"},
    )

    assert _form_errors(response) == {
        "email": ["A customer with this email already exists in this organization."]
    }
    assert acme.customers.count() == count


def test_product_organization_is_fixed_on_the_change_page(admin_client, acme, beta):
    product = make_product(organization=acme, name="Hosting")
    audit_count = _audit_model().objects.count()
    url = _change("catalog", "product", product.pk)
    page, data = _page(admin_client, url)
    assert "organization" not in page.context["adminform"].form.fields
    data.update({"organization": str(beta.pk), "name": "Hosting Plus"})
    data.pop("active", None)

    response = admin_client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    product.refresh_from_db()
    assert product.organization_id == acme.pk
    assert (product.name, product.active) == ("Hosting Plus", False)
    assert _audit_model().objects.count() == audit_count


def test_customer_and_product_add_pages_set_the_organization(admin_client, acme):
    audit_count = _audit_model().objects.count()

    customer = admin_client.post(
        "/admin/customers/customer/add/",
        {"organization": str(acme.pk), "name": "New", "email": "new@example.com"},
    )
    product = admin_client.post(
        "/admin/catalog/product/add/",
        {"organization": str(acme.pk), "name": "Support", "active": "on"},
    )

    assert customer.status_code == 302, customer.content.decode()[:2000]
    assert product.status_code == 302, product.content.decode()[:2000]
    assert acme.customers.filter(email="new@example.com").exists()
    assert acme.products.filter(name="Support", active=True).exists()
    assert _audit_model().objects.count() == audit_count


# --- Audit log in admin ---------------------------------------------------------------------


def test_audit_log_add_page_is_forbidden(admin_client):
    count = _audit_model().objects.count()

    assert admin_client.get("/admin/audit/auditlog/add/").status_code == 403
    assert _audit_model().objects.count() == count


def test_audit_row_delete_is_forbidden_and_change_page_is_view_only(admin_client, root, acme):
    row = _audit_row(acme, root)
    other = _audit_row(acme, root)
    before = list(_audit_model().objects.order_by("pk").values())

    deleted = admin_client.post(_delete("audit", "auditlog", row.pk), {"post": "yes"})
    assert deleted.status_code == 403

    change_url = _change("audit", "auditlog", row.pk)
    page = admin_client.get(change_url)
    assert page.status_code == 200
    assert page.context["has_change_permission"] is False
    changed = admin_client.post(change_url, {"action": "customer.renamed", "object_id": "9"})
    assert changed.status_code == 403

    assert list(_audit_model().objects.order_by("pk").values()) == before
    assert other.pk in {r["id"] for r in before}


def test_audit_log_changelist_shows_the_listed_columns(admin_client, root, acme):
    audit_admin = require("audit.admin")
    _audit_row(acme, root)

    assert audit_admin.AuditLogAdmin.list_display == (
        "created_at",
        "organization",
        "action",
        "object_type",
        "object_id",
        "actor",
    )
    response = admin_client.get("/admin/audit/auditlog/")
    assert response.status_code == 200
    assert "customer.archived" in response.content.decode()
