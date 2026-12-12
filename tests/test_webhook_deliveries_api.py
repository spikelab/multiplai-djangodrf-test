"""The read-only webhook delivery API: admins and owners read, everyone else is refused."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from tests.api import client_for
from tests.factories import (
    make_membership,
    make_org,
    make_webhook_delivery,
    make_webhook_endpoint,
)
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
FIELDS = {
    "id",
    "endpoint",
    "event_type",
    "payload",
    "status",
    "attempts",
    "next_attempt_at",
    "last_error",
}
STORED = ("endpoint_id", "event_type", "payload", "status", "attempts", "next_attempt_at",
          "last_error")  # fmt: skip


def _delivery_model():
    return require("webhooks.models").WebhookDelivery


def _acme():
    return make_org(name="Acme", slug="acme")


def _beta():
    return make_org(name="Beta", slug="beta")


def _client(org, role):
    return client_for(make_membership(organization=org, role=role).user)


def _list_url(slug="acme"):
    return f"/api/orgs/{slug}/webhook-deliveries/"


def _detail_url(delivery, slug="acme"):
    return f"/api/orgs/{slug}/webhook-deliveries/{delivery.pk}/"


def _stored(delivery):
    return _delivery_model().objects.filter(pk=delivery.pk).values(*STORED).get()


# --- reads ----------------------------------------------------------------------------------


def test_owner_lists_deliveries_with_payload_and_last_error():
    org = _acme()
    payload = {
        "type": "invoice.paid",
        "created_at": "2026-03-04T05:06:07Z",
        "organization": "acme",
        "data": {"id": 7, "status": "paid", "total": 1500},
    }
    delivery = make_webhook_delivery(
        endpoint=make_webhook_endpoint(organization=org),
        payload=payload,
        status="failed",
        attempts=5,
        last_error="timeout",
    )

    response = _client(org, "owner").get(_list_url())

    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 1
    (item,) = body["results"]
    assert set(item) == FIELDS
    assert item["id"] == delivery.pk
    assert item["endpoint"] == delivery.endpoint_id
    assert item["payload"] == payload
    assert item["status"] == "failed"
    assert item["attempts"] == 5
    assert item["last_error"] == "timeout"


def test_admin_retrieves_a_delivery_in_the_read_form():
    org = _acme()
    delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=org))

    response = _client(org, "admin").get(_detail_url(delivery))

    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == FIELDS
    assert body["id"] == delivery.pk
    assert body["event_type"] == "invoice.paid"
    assert body["status"] == "pending"


def test_list_is_scoped_to_the_organization_and_newest_first():
    acme, beta = _acme(), _beta()
    acme_endpoint = make_webhook_endpoint(organization=acme)
    beta_endpoint = make_webhook_endpoint(organization=beta)
    first = make_webhook_delivery(endpoint=acme_endpoint)
    make_webhook_delivery(endpoint=beta_endpoint)
    second = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=acme))
    make_webhook_delivery(endpoint=beta_endpoint)

    response = _client(acme, "admin").get(_list_url())

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["count"] == 2
    assert [item["id"] for item in body["results"]] == [second.pk, first.pk]
    acme_endpoints = {acme_endpoint.pk, second.endpoint_id}
    assert {item["endpoint"] for item in body["results"]} <= acme_endpoints


def test_list_query_count_is_the_same_for_one_and_ten_deliveries(django_assert_num_queries):
    org = _acme()
    client = _client(org, "admin")
    assert client.get(_list_url()).status_code == 200  # warm any one-off lookups

    make_webhook_delivery(endpoint=make_webhook_endpoint(organization=org))
    with CaptureQueriesContext(connection) as one:
        response = client.get(_list_url())
    assert response.status_code == 200, response.content
    assert response.json()["count"] == 1

    for _ in range(9):
        make_webhook_delivery(endpoint=make_webhook_endpoint(organization=org))
    with django_assert_num_queries(len(one.captured_queries)):
        response = client.get(_list_url())

    assert response.status_code == 200, response.content
    assert len(response.json()["results"]) == 10


# --- refusals -------------------------------------------------------------------------------


def test_member_list_and_viewer_detail_are_forbidden():
    org = _acme()
    delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=org))

    member = _client(org, "member").get(_list_url())
    viewer = _client(org, "viewer").get(_detail_url(delivery))

    assert (member.status_code, member.json()) == (403, FORBIDDEN)
    assert (viewer.status_code, viewer.json()) == (403, FORBIDDEN)


def test_non_member_gets_the_same_404_as_an_unknown_slug():
    _acme()
    beta_admin = _client(_beta(), "admin")

    foreign = beta_admin.get(_list_url("acme"))
    unknown = beta_admin.get(_list_url("no-such-org"))

    assert (foreign.status_code, foreign.json()) == (404, NOT_FOUND)
    assert (unknown.status_code, unknown.json()) == (404, NOT_FOUND)


def test_delivery_of_another_organization_is_not_found_under_own_slug():
    acme_delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=_acme()))
    beta_admin = _client(_beta(), "admin")

    response = beta_admin.get(_detail_url(acme_delivery, slug="beta"))

    assert (response.status_code, response.json()) == (404, NOT_FOUND)


def test_unauthenticated_get_is_401():
    _acme()

    response = APIClient().get(_list_url())

    assert response.status_code == 401


def test_owner_cannot_patch_put_or_delete_a_delivery():
    org = _acme()
    delivery = make_webhook_delivery(endpoint=make_webhook_endpoint(organization=org))
    before = _stored(delivery)
    owner = _client(org, "owner")
    url = _detail_url(delivery)

    patch = owner.patch(url, {"status": "succeeded"}, format="json")
    put = owner.put(url, {"status": "succeeded", "attempts": 3}, format="json")
    delete = owner.delete(url)

    assert (patch.status_code, patch.json()) == (405, {"detail": 'Method "PATCH" not allowed.'})
    assert (put.status_code, put.json()) == (405, {"detail": 'Method "PUT" not allowed.'})
    assert (delete.status_code, delete.json()) == (405, {"detail": 'Method "DELETE" not allowed.'})
    assert _stored(delivery) == before


def test_owner_cannot_create_a_delivery():
    org = _acme()
    endpoint = make_webhook_endpoint(organization=org)
    make_webhook_delivery(endpoint=endpoint)
    count = _delivery_model().objects.count()

    response = _client(org, "owner").post(
        _list_url(),
        {"endpoint": endpoint.pk, "event_type": "invoice.paid", "payload": {}},
        format="json",
    )

    assert (response.status_code, response.json()) == (
        405,
        {"detail": 'Method "POST" not allowed.'},
    )
    assert _delivery_model().objects.count() == count


def test_member_post_is_refused_by_role_before_the_405():
    org = _acme()
    endpoint = make_webhook_endpoint(organization=org)
    count = _delivery_model().objects.count()

    response = _client(org, "member").post(
        _list_url(), {"endpoint": endpoint.pk, "event_type": "invoice.paid"}, format="json"
    )

    assert (response.status_code, response.json()) == (403, FORBIDDEN)
    assert _delivery_model().objects.count() == count
