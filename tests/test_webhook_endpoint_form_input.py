"""Endpoint writes sent as form bodies: a missing `active` means the same as in a JSON body,
so create stores the default `true` and PUT or PATCH keeps the stored value."""

from urllib.parse import urlencode

import pytest

from tests.api import client_for
from tests.factories import make_membership, make_org, make_webhook_endpoint
from tests.support import require

FORMATS = ("multipart", "urlencoded")


def _endpoint_model():
    return require("webhooks.models").WebhookEndpoint


def _audit_model():
    return require("audit.models").AuditLog


def _send(user, method, url, body, fmt):
    client = client_for(user)
    call = getattr(client, method)
    if fmt == "multipart":
        return call(url, body, format="multipart")
    if fmt == "urlencoded":
        return call(
            url, urlencode(body, doseq=True), content_type="application/x-www-form-urlencoded"
        )
    return call(url, body, format="json")


def _rows(action, endpoint_id):
    return _audit_model().objects.filter(
        action=action, object_type="webhookendpoint", object_id=endpoint_id
    )


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin")


def _endpoint(acme, *, active):
    return make_webhook_endpoint(
        organization=acme,
        url="https://example.com/hook",
        event_types=["invoice.paid"],
        active=active,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("fmt", FORMATS)
def test_form_create_without_active_stores_an_active_endpoint(acme, admin, fmt):
    response = _send(
        admin.user,
        "post",
        "/api/orgs/acme/webhook-endpoints/",
        {"url": "https://example.com/hook", "event_types": ["invoice.paid"]},
        fmt,
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["active"] is True
    assert body["event_types"] == ["invoice.paid"]
    assert _endpoint_model().objects.get(pk=body["id"]).active is True
    created = _rows("webhook_endpoint.created", body["id"]).get()
    assert (created.from_state, created.to_state) == (None, "active")


@pytest.mark.django_db
@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("method", ["put", "patch"])
def test_form_update_without_active_keeps_an_active_endpoint_active(acme, admin, method, fmt):
    endpoint = _endpoint(acme, active=True)

    response = _send(
        admin.user,
        method,
        f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/",
        {"url": "https://example.com/new", "event_types": ["invoice.paid"]},
        fmt,
    )

    assert response.status_code == 200, response.content
    assert response.json()["active"] is True
    endpoint.refresh_from_db()
    assert endpoint.active is True
    assert endpoint.url == "https://example.com/new"
    updated = list(_rows("webhook_endpoint.updated", endpoint.pk))
    assert [(r.from_state, r.to_state) for r in updated] == [("active", "active")]


@pytest.mark.django_db
@pytest.mark.parametrize("fmt", (*FORMATS, "json"))
def test_put_without_active_keeps_an_inactive_endpoint_inactive(acme, admin, fmt):
    endpoint = _endpoint(acme, active=False)
    audit_rows = _audit_model().objects.count()

    response = _send(
        admin.user,
        "put",
        f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/",
        {"url": "https://example.com/hook", "event_types": ["invoice.paid"]},
        fmt,
    )

    assert response.status_code == 200, response.content
    assert response.json()["active"] is False
    endpoint.refresh_from_db()
    assert endpoint.active is False
    assert _audit_model().objects.count() == audit_rows


@pytest.mark.django_db
@pytest.mark.parametrize("fmt", FORMATS)
def test_form_values_for_active_are_still_applied(acme, admin, fmt):
    created = _send(
        admin.user,
        "post",
        "/api/orgs/acme/webhook-endpoints/",
        {"url": "https://example.com/off", "event_types": ["invoice.paid"], "active": "false"},
        fmt,
    )
    assert created.status_code == 201, created.content
    assert _endpoint_model().objects.get(pk=created.json()["id"]).active is False

    endpoint = _endpoint(acme, active=True)
    response = _send(
        admin.user,
        "put",
        f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/",
        {"url": "https://example.com/hook", "event_types": ["invoice.paid"], "active": "false"},
        fmt,
    )

    assert response.status_code == 200, response.content
    endpoint.refresh_from_db()
    assert endpoint.active is False
    updated = _rows("webhook_endpoint.updated", endpoint.pk).get()
    assert (updated.from_state, updated.to_state) == ("active", "inactive")
