"""Operators see webhook endpoints and deliveries in Django admin, unscoped.

Endpoints can be added, edited and deleted under the API's field rules; the signing secret is
never shown, `organization` is fixed once added, deliveries are view-only, and nothing written
here is audited.
"""

import json

import pytest
from django.contrib import admin as django_admin
from django.core.management import call_command
from django.test import Client

from tests.api import client_for
from tests.factories import (
    make_membership,
    make_org,
    make_user,
    make_webhook_delivery,
    make_webhook_endpoint,
)
from tests.support import require

pytestmark = pytest.mark.django_db

ENDPOINT_CHANGELIST = "/admin/webhooks/webhookendpoint/"
ENDPOINT_ADD = "/admin/webhooks/webhookendpoint/add/"
DELIVERY_CHANGELIST = "/admin/webhooks/webhookdelivery/"
DELIVERY_ADD = "/admin/webhooks/webhookdelivery/add/"
HOOK = "https://example.com/hook"


def _models():
    return require("webhooks.models")


def _admin_module():
    return require("webhooks.admin")


def _audit_count():
    return require("audit.models").AuditLog.objects.count()


def _endpoint_change(pk):
    return f"/admin/webhooks/webhookendpoint/{pk}/change/"


def _endpoint_delete(pk):
    return f"/admin/webhooks/webhookendpoint/{pk}/delete/"


def _delivery_change(pk):
    return f"/admin/webhooks/webhookdelivery/{pk}/change/"


def _delivery_delete(pk):
    return f"/admin/webhooks/webhookdelivery/{pk}/delete/"


def _row(model, pk):
    """Every stored column of one row, `signing_secret` included."""
    return model.objects.filter(pk=pk).values().get()


def _add_data(org, **overrides):
    data = {
        "organization": str(org.pk),
        "url": HOOK,
        "event_types": json.dumps(["invoice.paid"]),
        "active": "on",
    }
    data.update(overrides)
    return data


def _form_errors(response):
    assert response.status_code == 200, f"expected the form again, got {response.status_code}"
    return response.context_data["adminform"].form.errors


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


# --- Registration and visibility ------------------------------------------------------------


def test_both_models_are_registered_and_the_check_is_clean():
    models = _models()
    module = _admin_module()
    view_only = require("invoicing.admin").ViewOnlyAdmin

    assert django_admin.site.is_registered(models.WebhookEndpoint)
    assert django_admin.site.is_registered(models.WebhookDelivery)
    endpoint_admin = django_admin.site._registry[models.WebhookEndpoint]
    delivery_admin = django_admin.site._registry[models.WebhookDelivery]
    assert isinstance(endpoint_admin, module.WebhookEndpointAdmin)
    assert isinstance(delivery_admin, module.WebhookDeliveryAdmin)
    assert issubclass(module.WebhookDeliveryAdmin, view_only)
    assert issubclass(module.WebhookEndpointAdminForm, require("django.forms").ModelForm)
    assert endpoint_admin.form is module.WebhookEndpointAdminForm
    for names in (
        endpoint_admin.fields,
        endpoint_admin.list_display,
        endpoint_admin.readonly_fields,
        endpoint_admin.search_fields,
        module.WebhookEndpointAdminForm.Meta.fields,
    ):
        assert "signing_secret" not in names
    call_command("check", fail_level="WARNING")


def test_endpoint_changelist_lists_endpoints_of_every_organization(admin_client, acme, beta):
    acme_endpoint = make_webhook_endpoint(organization=acme, url="https://acme.example/hook")
    beta_endpoint = make_webhook_endpoint(organization=beta, url="https://beta.example/hook")

    response = admin_client.get(ENDPOINT_CHANGELIST)

    assert response.status_code == 200
    listed = {obj.pk for obj in response.context_data["cl"].result_list}
    assert listed == {acme_endpoint.pk, beta_endpoint.pk}
    body = response.content.decode()
    assert "https://acme.example/hook" in body
    assert "https://beta.example/hook" in body


def test_delivery_changelist_lists_deliveries_of_every_organization(admin_client, acme, beta):
    acme_delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=acme))
    beta_delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=beta))

    response = admin_client.get(DELIVERY_CHANGELIST)

    assert response.status_code == 200
    listed = {obj.pk for obj in response.context_data["cl"].result_list}
    assert listed == {acme_delivery.pk, beta_delivery.pk}


# --- Signing secret -------------------------------------------------------------------------


def test_admin_pages_never_show_the_signing_secret(admin_client, acme):
    endpoint = make_webhook_endpoint(organization=acme)
    secret = _row(_models().WebhookEndpoint, endpoint.pk)["signing_secret"]
    assert secret

    changelist = admin_client.get(ENDPOINT_CHANGELIST)
    change = admin_client.get(_endpoint_change(endpoint.pk))

    for response in (changelist, change):
        assert response.status_code == 200
        body = response.content.decode()
        assert secret not in body
        assert 'name="signing_secret"' not in body
    assert "signing_secret" not in change.context_data["adminform"].form.fields


def test_endpoint_added_in_admin_gets_a_generated_secret(admin_client, acme):
    add_page = admin_client.get(ENDPOINT_ADD)
    assert add_page.status_code == 200
    assert "signing_secret" not in add_page.context_data["adminform"].form.fields
    assert 'name="signing_secret"' not in add_page.content.decode()

    response = admin_client.post(ENDPOINT_ADD, _add_data(acme))

    assert response.status_code == 302, response.content.decode()[:2000]
    endpoint = _models().WebhookEndpoint.objects.get(organization=acme)
    assert endpoint.url == HOOK
    assert endpoint.event_types == ["invoice.paid"]
    assert endpoint.active is True
    assert endpoint.signing_secret


def test_two_endpoints_added_in_admin_get_different_secrets(admin_client, acme):
    first = admin_client.post(ENDPOINT_ADD, _add_data(acme, url="https://example.com/a"))
    second = admin_client.post(ENDPOINT_ADD, _add_data(acme, url="https://example.com/b"))

    assert (first.status_code, second.status_code) == (302, 302)
    secrets = list(
        _models().WebhookEndpoint.objects.filter(organization=acme).values_list(
            "signing_secret", flat=True
        )
    )
    assert len(secrets) == 2
    assert all(secrets)
    assert secrets[0] != secrets[1]


# --- Field rules ----------------------------------------------------------------------------


def test_admin_refuses_an_unknown_event_type(admin_client, acme):
    endpoints = _models().WebhookEndpoint.objects
    existing = make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])
    count = endpoints.count()
    unknown = json.dumps(["invoice.deleted"])

    add = admin_client.post(ENDPOINT_ADD, _add_data(acme, event_types=unknown))
    change = admin_client.post(
        _endpoint_change(existing.pk),
        {"url": existing.url, "event_types": unknown, "active": "on"},
    )

    assert _form_errors(add)["event_types"] == ["Unknown event type: invoice.deleted."]
    assert _form_errors(change)["event_types"] == ["Unknown event type: invoice.deleted."]
    assert endpoints.count() == count
    existing.refresh_from_db()
    assert existing.event_types == ["invoice.paid"]


def test_admin_refuses_an_empty_event_type_list(admin_client, acme):
    endpoints = _models().WebhookEndpoint.objects
    count = endpoints.count()

    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, event_types="[]"))

    assert _form_errors(response)["event_types"] == ["Select at least one event type."]
    assert endpoints.count() == count


def test_admin_refuses_missing_event_types_with_the_api_message(admin_client, acme):
    endpoints = _models().WebhookEndpoint.objects
    count = endpoints.count()

    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, event_types=""))

    assert _form_errors(response)["event_types"] == ["Enter a list of event type names."]
    assert endpoints.count() == count


def test_admin_refuses_a_duplicate_event_type(admin_client, acme):
    endpoints = _models().WebhookEndpoint.objects
    count = endpoints.count()
    duplicate = json.dumps(["invoice.paid", "invoice.paid"])

    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, event_types=duplicate))

    assert _form_errors(response)["event_types"] == ["Duplicate event type: invoice.paid."]
    assert endpoints.count() == count


def test_admin_stores_event_types_in_list_order(admin_client, acme):
    reordered = json.dumps(["payment.created", "invoice.paid"])

    add = admin_client.post(ENDPOINT_ADD, _add_data(acme, event_types=reordered))

    assert add.status_code == 302, add.content.decode()[:2000]
    endpoint = _models().WebhookEndpoint.objects.get(organization=acme)
    assert endpoint.event_types == ["invoice.paid", "payment.created"]

    change = admin_client.post(
        _endpoint_change(endpoint.pk),
        {
            "url": endpoint.url,
            "event_types": json.dumps(["membership.deleted", "invoice.finalized"]),
            "active": "on",
        },
    )

    assert change.status_code == 302, change.content.decode()[:2000]
    endpoint.refresh_from_db()
    assert endpoint.event_types == ["invoice.finalized", "membership.deleted"]


@pytest.mark.parametrize("url", ["not a url", "example.com/hook"])
def test_admin_refuses_an_invalid_url(admin_client, acme, url):
    endpoints = _models().WebhookEndpoint.objects
    count = endpoints.count()

    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, url=url))

    assert _form_errors(response)["url"] == ["Enter a valid URL."]
    assert endpoints.count() == count


def test_api_refuses_the_scheme_less_url_admin_refuses(acme):
    admin_user = make_membership(organization=acme, role="admin").user
    endpoints = _models().WebhookEndpoint.objects
    count = endpoints.count()

    response = client_for(admin_user).post(
        "/api/orgs/acme/webhook-endpoints/",
        {"url": "example.com/hook", "event_types": ["invoice.paid"]},
        format="json",
    )

    assert response.status_code == 400
    assert response.json() == {"url": ["Enter a valid URL."]}
    assert endpoints.count() == count


def test_endpoint_organization_cannot_be_changed_in_admin(admin_client, acme, beta):
    endpoint = make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])
    delivery = make_webhook_delivery(endpoint=endpoint)
    url = _endpoint_change(endpoint.pk)

    page = admin_client.get(url)

    assert page.status_code == 200
    assert "organization" not in page.context_data["adminform"].form.fields
    assert "organization" in page.context_data["adminform"].readonly_fields
    assert 'name="organization"' not in page.content.decode()

    response = admin_client.post(
        url,
        {
            "organization": str(beta.pk),
            "url": endpoint.url,
            "event_types": json.dumps(["invoice.paid"]),
            "active": "on",
        },
    )

    assert response.status_code == 302, response.content.decode()[:2000]
    endpoint.refresh_from_db()
    assert endpoint.organization_id == acme.pk

    beta_admin = make_membership(organization=beta, role="admin").user
    acme_admin = make_membership(organization=acme, role="admin").user
    beta_list = client_for(beta_admin).get("/api/orgs/beta/webhook-deliveries/")
    acme_list = client_for(acme_admin).get("/api/orgs/acme/webhook-deliveries/")
    assert beta_list.status_code == 200
    assert acme_list.status_code == 200
    assert delivery.pk not in [item["id"] for item in beta_list.json()["results"]]
    assert delivery.pk in [item["id"] for item in acme_list.json()["results"]]


# --- Deletes --------------------------------------------------------------------------------


def test_admin_delete_of_an_endpoint_with_deliveries_is_refused(admin_client, acme):
    models = _models()
    endpoint = make_webhook_endpoint(organization=acme)
    delivery = make_webhook_delivery(endpoint=endpoint)
    endpoint_before = _row(models.WebhookEndpoint, endpoint.pk)
    delivery_before = _row(models.WebhookDelivery, delivery.pk)

    response = admin_client.post(_endpoint_delete(endpoint.pk), {"post": "yes"})

    assert response.status_code == 200
    assert response.context_data["protected"]
    assert _row(models.WebhookEndpoint, endpoint.pk) == endpoint_before
    assert _row(models.WebhookDelivery, delivery.pk) == delivery_before


def test_admin_delete_of_an_organization_with_deliveries_is_refused(admin_client):
    models = _models()
    org = make_org(name="Doomed", slug="doomed")
    endpoint = make_webhook_endpoint(organization=org)
    delivery = make_webhook_delivery(endpoint=endpoint)

    response = admin_client.post(f"/admin/tenancy/organization/{org.pk}/delete/", {"post": "yes"})

    assert response.status_code == 200
    assert response.context_data["protected"]
    assert type(org).objects.filter(pk=org.pk).exists()
    assert models.WebhookEndpoint.objects.filter(pk=endpoint.pk).exists()
    assert models.WebhookDelivery.objects.filter(pk=delivery.pk).exists()


def test_endpoint_without_deliveries_can_be_deleted_in_admin(admin_client, acme):
    models = _models()
    endpoint = make_webhook_endpoint(organization=acme)
    other = make_webhook_endpoint(organization=acme)

    response = admin_client.post(_endpoint_delete(endpoint.pk), {"post": "yes"})

    assert response.status_code == 302
    assert not models.WebhookEndpoint.objects.filter(pk=endpoint.pk).exists()
    assert models.WebhookEndpoint.objects.filter(pk=other.pk).exists()


# --- Deliveries are view-only ---------------------------------------------------------------


def test_delivery_cannot_be_added_changed_or_deleted_in_admin(admin_client, acme):
    models = _models()
    delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=acme))
    fields = ("status", "attempts", "next_attempt_at", "last_error")
    before = {name: _row(models.WebhookDelivery, delivery.pk)[name] for name in fields}
    assert before["status"] == "pending"
    count = models.WebhookDelivery.objects.count()

    add = admin_client.get(DELIVERY_ADD)
    change = admin_client.post(
        _delivery_change(delivery.pk),
        {
            "endpoint": str(delivery.endpoint_id),
            "event_type": delivery.event_type,
            "payload": json.dumps(delivery.payload),
            "status": "succeeded",
            "attempts": "1",
            "last_error": "",
        },
    )
    delete = admin_client.post(_delivery_delete(delivery.pk), {"post": "yes"})
    view = admin_client.get(_delivery_change(delivery.pk))

    assert add.status_code == 403
    assert change.status_code == 403
    assert delete.status_code == 403
    assert view.status_code == 200
    after = {name: _row(models.WebhookDelivery, delivery.pk)[name] for name in fields}
    assert after == before
    assert models.WebhookDelivery.objects.count() == count


def test_delivery_changelist_offers_no_bulk_delete(admin_client, acme):
    delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=acme))

    response = admin_client.post(
        DELIVERY_CHANGELIST,
        {"action": "delete_selected", "_selected_action": [str(delivery.pk)], "post": "yes"},
    )

    assert response.status_code in (200, 302)
    assert _models().WebhookDelivery.objects.filter(pk=delivery.pk).exists()
    page = admin_client.get(DELIVERY_CHANGELIST)
    assert page.status_code == 200
    assert 'value="delete_selected"' not in page.content.decode()


# --- No audit -------------------------------------------------------------------------------


def test_admin_changes_write_no_audit_row(admin_client, acme):
    audit_before = _audit_count()

    add = admin_client.post(ENDPOINT_ADD, _add_data(acme))

    assert add.status_code == 302, add.content.decode()[:2000]
    endpoint = _models().WebhookEndpoint.objects.get(organization=acme)
    assert endpoint.active is True

    change = admin_client.post(
        _endpoint_change(endpoint.pk),
        {"url": endpoint.url, "event_types": json.dumps(endpoint.event_types)},
    )

    assert change.status_code == 302, change.content.decode()[:2000]
    endpoint.refresh_from_db()
    assert endpoint.active is False
    assert _audit_count() == audit_before
