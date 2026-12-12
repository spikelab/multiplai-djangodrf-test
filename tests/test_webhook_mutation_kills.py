"""Edge cases of the webhook rules: the 200-character URL limit in the API and the admin, URL
edits that only reorder characters, attempts on a pending delivery already past the limit, and
redelivery of a delivery whose stored status is outside the known three."""

import json

import pytest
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

PREFIX = "https://example.com/"
URL_200 = PREFIX + "a" * (200 - len(PREFIX))
URL_201 = PREFIX + "a" * (201 - len(PREFIX))
TOO_LONG = ["Ensure this field has no more than 200 characters."]
ENDPOINT_ADD = "/admin/webhooks/webhookendpoint/add/"
ONLY_FAILED = {"detail": "Only failed deliveries can be redelivered."}


def _models():
    return require("webhooks.models")


def _audit_model():
    return require("audit.models").AuditLog


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin")


@pytest.fixture
def admin_client():
    client = Client()
    client.force_login(make_user(username="root", is_staff=True, is_superuser=True))
    return client


def _create(user, url):
    return client_for(user).post(
        "/api/orgs/acme/webhook-endpoints/",
        {"url": url, "event_types": ["invoice.paid"]},
        format="json",
    )


# --- URL length in the API --------------------------------------------------------------------


def test_url_lengths_used_here():
    assert (len(URL_200), len(URL_201)) == (200, 201)


def test_api_accepts_a_url_of_exactly_200_characters(admin):
    response = _create(admin.user, URL_200)

    assert response.status_code == 201, response.content
    assert response.json()["url"] == URL_200
    assert _models().WebhookEndpoint.objects.get().url == URL_200


def test_api_refuses_a_url_of_201_characters(admin):
    response = _create(admin.user, URL_201)

    assert response.status_code == 400, response.content
    assert response.json() == {"url": TOO_LONG}
    assert _models().WebhookEndpoint.objects.count() == 0


def test_api_patch_refuses_a_url_of_201_characters(acme, admin):
    endpoint = make_webhook_endpoint(organization=acme, url="https://example.com/hook")

    response = client_for(admin.user).patch(
        f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/", {"url": URL_201}, format="json"
    )

    assert response.status_code == 400, response.content
    assert response.json() == {"url": TOO_LONG}
    endpoint.refresh_from_db()
    assert endpoint.url == "https://example.com/hook"


# --- URL length in the admin ------------------------------------------------------------------


def _add_data(org, url):
    return {
        "organization": str(org.pk),
        "url": url,
        "event_types": json.dumps(["invoice.paid"]),
        "active": "on",
    }


def test_admin_accepts_a_url_of_exactly_200_characters(admin_client, acme):
    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, URL_200))

    assert response.status_code == 302, getattr(response, "context_data", None)
    assert _models().WebhookEndpoint.objects.get().url == URL_200


def test_admin_refuses_a_url_of_201_characters(admin_client, acme):
    response = admin_client.post(ENDPOINT_ADD, _add_data(acme, URL_201))

    assert response.status_code == 200
    errors = response.context_data["adminform"].form.errors
    assert "url" in errors
    assert _models().WebhookEndpoint.objects.count() == 0


def test_admin_url_input_is_limited_to_200_characters(admin_client):
    response = admin_client.get(ENDPOINT_ADD)

    assert response.status_code == 200
    widget = str(response.context_data["adminform"].form["url"])
    assert 'maxlength="200"' in widget


# --- a URL edit that only reorders characters is a change ------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("https://example.com/ab", "https://example.com/ba"),
        ("https://example.com/hook-1", "https://example.com/hook1-"),
    ],
)
def test_patch_to_a_url_with_the_same_characters_is_stored_and_audited(acme, admin, old, new):
    endpoint = make_webhook_endpoint(organization=acme, url=old, event_types=["invoice.paid"])

    response = client_for(admin.user).patch(
        f"/api/orgs/acme/webhook-endpoints/{endpoint.pk}/", {"url": new}, format="json"
    )

    assert response.status_code == 200, response.content
    assert response.json()["url"] == new
    endpoint.refresh_from_db()
    assert endpoint.url == new
    rows = _audit_model().objects.filter(
        action="webhook_endpoint.updated", object_type="webhookendpoint", object_id=endpoint.pk
    )
    assert rows.count() == 1
    assert rows.get().data["url"] == new


def test_service_update_to_a_reordered_url_is_applied(acme, admin):
    services = require("webhooks.services")
    endpoint = make_webhook_endpoint(organization=acme, url="https://example.com/xy")

    result = services.update_endpoint(
        endpoint=endpoint, actor=admin.user, data={"url": "https://example.com/yx"}
    )

    assert result.url == "https://example.com/yx"
    endpoint.refresh_from_db()
    assert endpoint.url == "https://example.com/yx"


# --- a pending delivery already at or past the attempt limit ---------------------------------


@pytest.mark.parametrize("attempts", [5, 6, 9])
def test_failure_on_a_pending_delivery_past_the_limit_fails_it(attempts):
    services = require("webhooks.services")
    delivery = make_webhook_delivery(status="pending", attempts=attempts)

    returned = services.record_attempt(delivery, ok=False, error="timeout")

    fresh = _models().WebhookDelivery.objects.get(pk=delivery.pk)
    assert (fresh.status, fresh.attempts) == ("failed", attempts + 1)
    assert returned.status == "failed"
    rows = _audit_model().objects.filter(
        action="webhook_delivery.failed", object_type="webhookdelivery", object_id=delivery.pk
    )
    assert rows.count() == 1


# --- redeliver refuses any status but failed -------------------------------------------------


@pytest.mark.parametrize("status", ["cancelled", "aborted", "", "pending", "succeeded"])
def test_redeliver_refuses_a_delivery_that_is_not_failed(acme, admin, status):
    endpoint = make_webhook_endpoint(organization=acme)
    delivery = make_webhook_delivery(endpoint=endpoint, status=status, attempts=2)

    response = client_for(admin.user).post(
        f"/api/orgs/acme/webhook-deliveries/{delivery.pk}/redeliver/"
    )

    assert response.status_code == 409, response.content
    assert response.json() == ONLY_FAILED
    fresh = _models().WebhookDelivery.objects.get(pk=delivery.pk)
    assert (fresh.status, fresh.attempts) == (status, 2)
    assert not _audit_model().objects.filter(action="webhook_delivery.redelivered").exists()
