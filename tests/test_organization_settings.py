import pytest
from django.contrib.auth import get_user_model
from django.urls import resolve
from rest_framework.test import APIClient

from tests.api import client_for
from tests.factories import make_membership, make_org, make_user
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}


def test_token_login_reaches_organization_settings():
    user = make_user(username="alice", password="pw")
    make_membership(
        user=user,
        organization=make_org(name="Acme", slug="acme", payment_terms_days=14),
        role="member",
    )
    token = APIClient().post(
        "/api/auth/token/", {"username": "alice", "password": "pw"}, format="json"
    ).json()["token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {token}")

    response = client.get("/api/orgs/acme/")

    assert response.status_code == 200
    assert response.json() == {"name": "Acme", "slug": "acme", "payment_terms_days": 14}


def test_settings_route_resolves_the_slug():
    match = resolve("/api/orgs/acme/")

    assert match.url_name == "org-settings"
    assert match.kwargs == {"org_slug": "acme"}


def test_viewer_reads_settings():
    org = make_org(name="Acme Co", slug="acme", payment_terms_days=45)
    viewer = make_membership(organization=org, role="viewer")

    response = client_for(viewer.user).get("/api/orgs/acme/")

    assert response.status_code == 200
    assert response.json() == {"name": "Acme Co", "slug": "acme", "payment_terms_days": 45}


def test_default_payment_terms_are_30():
    org = make_org(slug="acme")
    member = make_membership(organization=org, role="member")

    response = client_for(member.user).get("/api/orgs/acme/")

    assert response.status_code == 200
    assert response.json()["payment_terms_days"] == 30


def test_non_member_and_unknown_slug_get_the_same_404():
    acme = make_org(slug="acme")
    make_membership(organization=acme, role="owner")
    beta_only = make_membership(organization=make_org(slug="beta"), role="owner").user
    acme_member = make_membership(organization=acme, role="owner").user

    non_member = client_for(beta_only).get("/api/orgs/acme/")
    unknown = client_for(acme_member).get("/api/orgs/no-such-org/")

    assert non_member.status_code == 404
    assert non_member.json() == NOT_FOUND
    assert unknown.status_code == 404
    assert unknown.content == non_member.content


def test_organization_without_membership_is_unreachable():
    make_org(slug="lonely")
    regular = make_membership(organization=make_org(slug="other"), role="owner").user
    superuser = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")

    for user in (regular, superuser):
        response = client_for(user).get("/api/orgs/lonely/")
        assert response.status_code == 404
        assert response.json() == NOT_FOUND


def test_anonymous_gets_401_before_the_slug_is_looked_up():
    response = APIClient().get("/api/orgs/no-such-org/")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication credentials were not provided."}


def test_no_create_route():
    organization_model = require("tenancy.models").Organization
    user = make_membership(organization=make_org(slug="acme"), role="owner").user
    before = organization_model.objects.count()

    response = client_for(user).post("/api/orgs/", {"name": "New"}, format="json")

    assert response.status_code == 404
    assert organization_model.objects.count() == before
