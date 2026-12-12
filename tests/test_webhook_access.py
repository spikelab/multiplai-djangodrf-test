"""Who may use the webhook endpoint API: admins and owners of the organization only."""

import pytest

from tests.api import client_for
from tests.factories import make_membership, make_org, make_webhook_endpoint
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
STORED = ("organization_id", "url", "event_types", "active", "signing_secret")
NEW = {"url": "https://example.com/hook", "event_types": ["invoice.paid"]}


def _endpoint_model():
    return require("webhooks.models").WebhookEndpoint


def _acme():
    return make_org(name="Acme", slug="acme")


def _beta():
    return make_org(name="Beta", slug="beta")


def _client(org, role):
    return client_for(make_membership(organization=org, role=role).user)


def _list_url(slug="acme"):
    return f"/api/orgs/{slug}/webhook-endpoints/"


def _detail_url(endpoint_id, slug="acme"):
    return f"/api/orgs/{slug}/webhook-endpoints/{endpoint_id}/"


def _stored(endpoint):
    return _endpoint_model().objects.filter(pk=endpoint.pk).values(*STORED).get()


def test_admin_manages_an_endpoint():
    admin = _client(_acme(), "admin")

    create = admin.post(_list_url(), NEW, format="json")
    assert create.status_code == 201, create.content
    endpoint_id = create.json()["id"]
    retrieve = admin.get(_detail_url(endpoint_id))
    patch = admin.patch(_detail_url(endpoint_id), {"active": False}, format="json")

    assert retrieve.status_code == 200, retrieve.content
    assert retrieve.json()["id"] == endpoint_id
    assert patch.status_code == 200, patch.content
    assert patch.json()["active"] is False
    assert _endpoint_model().objects.get(pk=endpoint_id).active is False


def test_member_is_refused():
    org = _acme()
    endpoint = make_webhook_endpoint(organization=org)
    before = _stored(endpoint)
    member = _client(org, "member")

    listing = member.get(_list_url())
    create = member.post(_list_url(), NEW, format="json")
    patch = member.patch(_detail_url(endpoint.pk), {"active": False}, format="json")
    delete = member.delete(_detail_url(endpoint.pk))

    for response in (listing, create, patch, delete):
        assert (response.status_code, response.json()) == (403, FORBIDDEN)
    assert _endpoint_model().objects.count() == 1
    assert _stored(endpoint) == before


def test_viewer_is_refused():
    org = _acme()
    make_webhook_endpoint(organization=org)

    response = _client(org, "viewer").get(_list_url())

    assert (response.status_code, response.json()) == (403, FORBIDDEN)


def test_non_member_gets_the_same_404_as_an_unknown_slug():
    make_webhook_endpoint(organization=_acme())
    beta_admin = _client(_beta(), "admin")

    foreign = beta_admin.get(_list_url("acme"))
    unknown = beta_admin.get(_list_url("no-such-org"))

    assert (foreign.status_code, foreign.json()) == (404, NOT_FOUND)
    assert (unknown.status_code, unknown.json()) == (404, NOT_FOUND)


def test_foreign_id_under_own_slug_gets_404():
    acme_endpoint = make_webhook_endpoint(organization=_acme())
    before = _stored(acme_endpoint)
    beta_admin = _client(_beta(), "admin")
    url = _detail_url(acme_endpoint.pk, slug="beta")

    retrieve = beta_admin.get(url)
    patch = beta_admin.patch(url, {"active": False, "url": "https://evil.example/"}, format="json")

    assert (retrieve.status_code, retrieve.json()) == (404, NOT_FOUND)
    assert (patch.status_code, patch.json()) == (404, NOT_FOUND)
    assert _stored(acme_endpoint) == before


def test_lists_are_scoped():
    acme = _acme()
    beta = _beta()
    acme_ids = {make_webhook_endpoint(organization=acme).pk for _ in range(2)}
    make_webhook_endpoint(organization=beta)

    response = _client(acme, "admin").get(_list_url())

    assert response.status_code == 200, response.content
    items = response.json()["results"]
    assert {item["id"] for item in items} == acme_ids
    assert all(item["organization"] == acme.pk for item in items)
