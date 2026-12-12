"""Role defaults for a tenant viewset that declares no minimums (tests.urls_role_defaults)."""

import pytest

from tests.api import client_for
from tests.factories import make_membership, make_org

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tests.urls_role_defaults")]

URL = "/api/orgs/acme/role-defaults/"
FORBIDDEN = {"detail": "You do not have permission to perform this action."}


def test_undeclared_unsafe_action_falls_back_to_owner():
    org = make_org(slug="acme")
    admin = make_membership(organization=org, role="admin").user
    owner = make_membership(organization=org, role="owner").user

    refused = client_for(admin).post(URL, {}, format="json")
    allowed = client_for(owner).post(URL, {}, format="json")

    assert refused.status_code == 403
    assert refused.json() == FORBIDDEN
    assert allowed.status_code == 201


def test_undeclared_read_falls_back_to_viewer():
    viewer = make_membership(organization=make_org(slug="acme"), role="viewer").user

    response = client_for(viewer).get(URL)

    assert response.status_code == 200
    assert response.json() == {"ok": True}
