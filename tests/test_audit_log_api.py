"""The read-only audit log API, plus the route and cross-organization sweep over all six
tenant endpoints of tenancy-core."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from tests.api import client_for
from tests.factories import make_customer, make_membership, make_org, make_price, make_user
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
EMPTY_PAGE = {"count": 0, "next": None, "previous": None, "results": []}
FIELDS = {
    "id",
    "actor",
    "action",
    "object_type",
    "object_id",
    "from_state",
    "to_state",
    "data",
    "created_at",
}
URL = "/api/orgs/acme/audit-log/"


def _audit_log():
    return require("audit.models").AuditLog


def _rows_snapshot():
    return list(_audit_log().objects.order_by("id").values())


def _acme():
    return make_org(name="Acme", slug="acme")


def _member_of(org, role):
    return make_membership(organization=org, role=role).user


def _add(client, username, role, slug="acme"):
    response = client.post(
        f"/api/orgs/{slug}/memberships/", {"username": username, "role": role}, format="json"
    )
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _list(client, query=""):
    return client.get(URL + query)


# --- access ---------------------------------------------------------------------------------


def test_admin_lists_three_membership_changes_newest_first():
    org = _acme()
    admin = _member_of(org, "admin")
    client = client_for(admin)
    first_user = make_user()
    third_user = make_user()

    first_id = _add(client, first_user.username, "viewer")
    second = client.patch(f"/api/orgs/acme/memberships/{first_id}/", {"role": "member"})
    assert second.status_code == 200
    third_id = _add(client, third_user.username, "viewer")

    response = _list(client)

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    actions = [(r["action"], r["object_id"]) for r in body["results"]]
    assert actions == [
        ("membership.created", third_id),
        ("membership.updated", first_id),
        ("membership.created", first_id),
    ]
    newest = body["results"][0]
    assert set(newest) == FIELDS
    assert newest["actor"] == admin.username
    assert newest["object_type"] == "membership"
    assert newest["from_state"] is None
    assert newest["to_state"] == "viewer"
    assert newest["data"] == {"id": third_id, "username": third_user.username, "role": "viewer"}
    middle = body["results"][1]
    assert (middle["from_state"], middle["to_state"]) == ("viewer", "member")


def test_rows_with_the_same_created_at_order_by_id_descending():
    org = _acme()
    owner = _member_of(org, "owner")
    audit_log = _audit_log()
    rows = [
        audit_log.objects.create(
            organization=org,
            actor=None,
            action="x",
            object_type="membership",
            object_id=n,
            data={},
        )
        for n in range(1, 4)
    ]
    same_time = rows[0].created_at
    audit_log.objects.filter(pk__in=[r.pk for r in rows]).update(created_at=same_time)

    body = client_for(owner).get(URL).json()

    assert [r["id"] for r in body["results"]] == sorted((r.pk for r in rows), reverse=True)


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_are_refused_the_list_and_the_detail(role):
    org = _acme()
    owner = _member_of(org, "owner")
    _add(client_for(owner), make_user().username, "viewer")
    row_id = _audit_log().objects.get().pk
    client = client_for(_member_of(org, role))

    for url in (URL, f"{URL}{row_id}/"):
        response = client.get(url)
        assert response.status_code == 403, url
        assert response.json() == FORBIDDEN


def test_anonymous_caller_gets_401():
    _acme()

    response = APIClient().get(URL)

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication credentials were not provided."}


def test_owner_of_acme_never_sees_beta_rows():
    acme = _acme()
    beta = make_org(name="Beta", slug="beta")
    acme_owner = _member_of(acme, "owner")
    beta_owner = _member_of(beta, "owner")
    _add(client_for(acme_owner), make_user().username, "member")
    _add(client_for(beta_owner), make_user().username, "viewer", slug="beta")
    _add(client_for(beta_owner), make_user().username, "member", slug="beta")
    audit_log = _audit_log()
    acme_ids = set(audit_log.objects.filter(organization=acme).values_list("id", flat=True))
    beta_ids = set(audit_log.objects.filter(organization=beta).values_list("id", flat=True))
    assert len(beta_ids) == 2

    client = client_for(acme_owner)
    body = client.get(URL).json()

    assert {r["id"] for r in body["results"]} == acme_ids
    assert body["count"] == 1
    for beta_id in beta_ids:
        detail = client.get(f"{URL}{beta_id}/")
        assert detail.status_code == 404
        assert detail.json() == NOT_FOUND


def test_admin_retrieves_one_row_with_a_null_actor():
    org = _acme()
    admin = _member_of(org, "admin")
    row = _audit_log().objects.create(
        organization=org,
        actor=None,
        action="subscription.renewed",
        object_type="subscription",
        object_id=7,
        from_state="a",
        to_state="b",
        data={"k": [1, "two"]},
    )

    response = client_for(admin).get(f"{URL}{row.pk}/")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == FIELDS
    assert body["id"] == row.pk
    assert body["actor"] is None
    assert body["action"] == "subscription.renewed"
    assert body["object_type"] == "subscription"
    assert body["object_id"] == 7
    assert (body["from_state"], body["to_state"]) == ("a", "b")
    assert body["data"] == {"k": [1, "two"]}
    assert body["created_at"]


def test_list_query_count_does_not_grow_with_distinct_actors():
    org = _acme()
    owner = _member_of(org, "owner")
    client = client_for(owner)
    audit_log = _audit_log()

    def add_rows(n):
        for _ in range(n):
            audit_log.objects.create(
                organization=org,
                actor=make_user(),
                action="x",
                object_type="customer",
                object_id=1,
                data={},
            )

    add_rows(2)
    client.get(URL)  # warm the token and membership lookups
    with CaptureQueriesContext(connection) as small:
        assert client.get(URL).status_code == 200
    add_rows(6)
    with CaptureQueriesContext(connection) as large:
        assert client.get(URL).status_code == 200

    assert len(large.captured_queries) == len(small.captured_queries)


# --- filters --------------------------------------------------------------------------------


def test_filter_to_one_membership():
    org = _acme()
    admin = _member_of(org, "admin")
    client = client_for(admin)
    first_id = _add(client, make_user().username, "viewer")
    second_id = _add(client, make_user().username, "viewer")
    client.patch(f"/api/orgs/acme/memberships/{first_id}/", {"role": "member"})
    client.patch(f"/api/orgs/acme/memberships/{second_id}/", {"role": "member"})
    expected = _audit_log().objects.filter(
        organization=org, object_type="membership", object_id=first_id
    )
    assert expected.count() == 2

    response = _list(client, f"?object_type=membership&object_id={first_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == expected.count()
    assert {r["id"] for r in body["results"]} == set(expected.values_list("id", flat=True))
    for result in body["results"]:
        assert result["object_type"] == "membership"
        assert result["object_id"] == first_id


def test_filter_by_the_id_of_a_deleted_membership():
    org = _acme()
    client = client_for(_member_of(org, "admin"))
    deleted_id = _add(client, make_user().username, "viewer")
    assert client.delete(f"/api/orgs/acme/memberships/{deleted_id}/").status_code == 204

    response = _list(client, f"?object_type=membership&object_id={deleted_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert [r["action"] for r in body["results"]] == ["membership.deleted", "membership.created"]
    assert all(r["object_id"] == deleted_id for r in body["results"])


def test_filter_naming_a_beta_membership_or_an_unused_id_gives_an_empty_page():
    acme = _acme()
    beta = make_org(name="Beta", slug="beta")
    acme_owner = _member_of(acme, "owner")
    beta_owner = _member_of(beta, "owner")
    acme_member_id = _add(client_for(acme_owner), make_user().username, "member")
    beta_member_id = _add(client_for(beta_owner), make_user().username, "viewer", slug="beta")
    assert _audit_log().objects.filter(organization=beta, object_id=beta_member_id).exists()
    unused_id = max(acme_member_id, beta_member_id) + 1000
    client = client_for(acme_owner)

    for object_id in (beta_member_id, unused_id):
        response = _list(client, f"?object_type=membership&object_id={object_id}")
        assert response.status_code == 200, object_id
        assert response.json() == EMPTY_PAGE, object_id


def test_filter_by_customer_type_and_an_unused_id_gives_an_empty_page():
    org = _acme()
    owner = _member_of(org, "owner")
    member_id = _add(client_for(owner), make_user().username, "member")
    unused_id = member_id + 1000

    response = _list(client_for(owner), f"?object_type=customer&object_id={unused_id}")

    assert response.status_code == 200
    assert response.json() == EMPTY_PAGE


def test_object_type_alone_and_object_id_alone():
    org = _acme()
    owner = _member_of(org, "owner")
    audit_log = _audit_log()
    shared_id = 4242
    customer_row = audit_log.objects.create(
        organization=org,
        actor=None,
        action="customer.archived",
        object_type="customer",
        object_id=shared_id,
        data={},
    )
    membership_row = audit_log.objects.create(
        organization=org,
        actor=None,
        action="membership.created",
        object_type="membership",
        object_id=shared_id,
        data={},
    )
    audit_log.objects.create(
        organization=org,
        actor=None,
        action="customer.archived",
        object_type="customer",
        object_id=shared_id + 1,
        data={},
    )
    client = client_for(owner)

    by_id = _list(client, f"?object_id={shared_id}").json()
    by_type = _list(client, "?object_type=membership").json()

    assert by_id["count"] == 2
    assert {r["id"] for r in by_id["results"]} == {customer_row.pk, membership_row.pk}
    assert by_type["count"] == 1
    assert by_type["results"][0]["id"] == membership_row.pk


@pytest.mark.parametrize(
    "value",
    ["abc", "-1", "1.5", "99999999999999999999", "9223372036854775808", "1e3"],
)
def test_object_id_that_is_not_a_stored_integer_gives_an_empty_page(value):
    org = _acme()
    owner = _member_of(org, "owner")
    audit_log = _audit_log()
    for object_id in (1, 1000):
        audit_log.objects.create(
            organization=org,
            actor=None,
            action="customer.archived",
            object_type="customer",
            object_id=object_id,
            data={},
        )
    client = client_for(owner)

    response = _list(client, f"?object_id={value}")

    assert response.status_code == 200
    assert response.json() == EMPTY_PAGE


def test_object_id_at_the_largest_stored_integer_is_applied():
    org = _acme()
    owner = _member_of(org, "owner")
    biggest = 2**63 - 1
    row = _audit_log().objects.create(
        organization=org,
        actor=None,
        action="x",
        object_type="customer",
        object_id=biggest,
        data={},
    )
    _audit_log().objects.create(
        organization=org, actor=None, action="x", object_type="customer", object_id=1, data={}
    )

    body = _list(client_for(owner), f"?object_id={biggest}").json()

    assert body["count"] == 1
    assert body["results"][0]["id"] == row.pk


def test_object_id_longer_than_int_accepts_gives_an_empty_page():
    org = _acme()
    owner = _member_of(org, "owner")
    _audit_log().objects.create(
        organization=org, actor=None, action="x", object_type="customer", object_id=1, data={}
    )

    response = _list(client_for(owner), f"?object_id={'9' * 5000}")

    assert response.status_code == 200
    assert response.json() == EMPTY_PAGE


def test_object_id_with_many_leading_zeros_is_applied():
    org = _acme()
    owner = _member_of(org, "owner")
    row = _audit_log().objects.create(
        organization=org, actor=None, action="x", object_type="customer", object_id=1, data={}
    )

    body = _list(client_for(owner), f"?object_id={'0' * 5000}1").json()

    assert body["count"] == 1
    assert body["results"][0]["id"] == row.pk


# --- delete snapshot through the API --------------------------------------------------------


def test_delete_row_keeps_the_deleted_id_and_the_state_before_the_delete():
    org = _acme()
    admin = _member_of(org, "admin")
    viewer_membership = make_membership(organization=org, role="viewer")
    client = client_for(admin)
    detail_url = f"/api/orgs/acme/memberships/{viewer_membership.pk}/"
    captured = client_for(viewer_membership.user).get(detail_url).json()
    assert captured["id"] == viewer_membership.pk

    assert client.delete(detail_url).status_code == 204
    response = _list(client, f"?object_type=membership&object_id={viewer_membership.pk}")

    assert response.status_code == 200
    deleted = [r for r in response.json()["results"] if r["action"] == "membership.deleted"]
    assert len(deleted) == 1
    assert deleted[0]["object_id"] == viewer_membership.pk
    assert deleted[0]["data"] == captured
    assert (deleted[0]["from_state"], deleted[0]["to_state"]) == ("viewer", None)


# --- methods not offered --------------------------------------------------------------------


def _org_with_one_row():
    org = _acme()
    owner = _member_of(org, "owner")
    _add(client_for(owner), make_user().username, "viewer")
    return org, owner, _audit_log().objects.get().pk


def test_owner_writes_get_405_and_change_nothing():
    org, owner, row_id = _org_with_one_row()
    before = _rows_snapshot()
    client = client_for(owner)
    detail = f"{URL}{row_id}/"
    payload = {"action": "forged", "object_type": "membership", "object_id": 1, "data": {}}

    requests = [
        ("POST", client.post(URL, payload, format="json")),
        ("PUT", client.put(detail, payload, format="json")),
        ("PATCH", client.patch(detail, {"action": "forged"}, format="json")),
        ("DELETE", client.delete(detail)),
    ]

    for method, response in requests:
        assert response.status_code == 405, method
        assert response.json() == {"detail": f'Method "{method}" not allowed.'}, method
    assert _rows_snapshot() == before


def test_admin_delete_gets_405_and_member_writes_get_403():
    org, owner, row_id = _org_with_one_row()
    admin = _member_of(org, "admin")
    member = _member_of(org, "member")
    viewer = _member_of(org, "viewer")
    before = _rows_snapshot()
    detail = f"{URL}{row_id}/"

    admin_delete = client_for(admin).delete(detail)
    member_delete = client_for(member).delete(detail)
    member_post = client_for(member).post(URL, {"action": "forged"}, format="json")
    viewer_patch = client_for(viewer).patch(detail, {"action": "forged"}, format="json")

    assert admin_delete.status_code == 405
    assert admin_delete.json() == {"detail": 'Method "DELETE" not allowed.'}
    for response in (member_delete, member_post, viewer_patch):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert _rows_snapshot() == before


# --- pagination and routing -----------------------------------------------------------------


def test_every_list_endpoint_of_the_component_is_paginated():
    org = _acme()
    admin = _member_of(org, "admin")
    make_customer(organization=org)
    make_price(product=require("catalog.models").Product.objects.create(organization=org, name="P"))
    _add(client_for(admin), make_user().username, "viewer")
    client = client_for(admin)

    for name in ("memberships", "customers", "products", "prices", "audit-log"):
        response = client.get(f"/api/orgs/acme/{name}/")
        assert response.status_code == 200, name
        body = response.json()
        assert set(body) == {"count", "next", "previous", "results"}, name
        assert body["count"] >= 1, name
        assert body["next"] is None and body["previous"] is None, name


def test_audit_log_pages_at_fifty():
    org = _acme()
    owner = _member_of(org, "owner")
    _audit_log().objects.bulk_create(
        [
            _audit_log()(
                organization=org,
                actor=None,
                action="x",
                object_type="customer",
                object_id=n,
                data={},
            )
            for n in range(1, 52)
        ]
    )
    client = client_for(owner)

    first = client.get(URL).json()
    second = client.get(URL + "?page=2").json()
    past_end = client.get(URL + "?page=3")

    assert first["count"] == 51 and len(first["results"]) == 50 and first["next"]
    assert len(second["results"]) == 1 and second["next"] is None and second["previous"]
    assert past_end.status_code == 404
    assert past_end.json() == {"detail": "Invalid page."}


@pytest.mark.parametrize(
    "path",
    [
        "/api/orgs/acme/",
        "/api/orgs/acme/memberships/",
        "/api/orgs/acme/customers/",
        "/api/orgs/acme/products/",
        "/api/orgs/acme/prices/",
        "/api/orgs/acme/audit-log/",
    ],
)
def test_component_routes_resolve_with_the_org_slug(path):
    try:
        match = resolve(path)
    except Resolver404:
        raise AssertionError(f"{path} does not resolve") from None

    assert callable(match.func)
    assert match.kwargs["org_slug"] == "acme"


def test_audit_log_detail_route_resolves():
    try:
        match = resolve("/api/orgs/acme/audit-log/5/")
    except Resolver404:
        raise AssertionError("audit-log detail does not resolve") from None

    assert match.kwargs == {"org_slug": "acme", "pk": "5"}


# --- cross-organization sweep ---------------------------------------------------------------

SIX_ENDPOINTS = ["", "memberships/", "customers/", "products/", "prices/", "audit-log/"]


def test_non_member_and_unknown_slug_get_the_same_404_from_all_six_endpoints():
    acme = _acme()
    beta = make_org(name="Beta", slug="beta")
    acme_owner = _member_of(acme, "owner")
    outsider = _member_of(beta, "owner")
    _add(client_for(acme_owner), make_user().username, "viewer")
    reference = client_for(outsider).get("/api/orgs/acme/").content

    for client, slug in ((client_for(outsider), "acme"), (client_for(acme_owner), "no-such-org")):
        for suffix in SIX_ENDPOINTS:
            url = f"/api/orgs/{slug}/{suffix}"
            response = client.get(url)
            assert response.status_code == 404, url
            assert response.json() == NOT_FOUND, url
            assert response.content == reference, url


def test_non_member_gets_404_not_405_on_an_audit_log_write():
    acme = _acme()
    _member_of(acme, "owner")
    outsider = _member_of(make_org(name="Beta", slug="beta"), "owner")

    response = client_for(outsider).delete(f"{URL}1/")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
