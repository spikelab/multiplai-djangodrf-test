import pytest
from django.conf import settings
from django.db import OperationalError, connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from rest_framework.test import APIClient

from tests.api import client_for
from tests.concurrency import run_scenario
from tests.factories import make_membership, make_org, make_product, make_user
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
ORG_LOCKED = {"detail": "The organization is being changed by another request. Try again."}
PRODUCT_LOCKED = {"detail": "The product is being changed by another request. Try again."}
URL = "/api/orgs/acme/products/"


def _product_model():
    return require("catalog.models").Product


def _make_product(organization, **kw):
    return make_product(organization=organization, **kw)


def _audit_log():
    return require("audit.models").AuditLog


def _audit_count():
    return _audit_log().objects.count()


def _url(product, slug="acme"):
    return f"/api/orgs/{slug}/products/{product.pk}/"


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _fields(product):
    product = _product_model().objects.get(pk=product.pk)
    return (product.organization_id, product.name, product.active)


def _product_rows():
    return sorted(_product_model().objects.values_list("id", "organization_id", "name", "active"))


# --- wiring and model -------------------------------------------------------------------------


def test_catalog_app_sits_between_customers_and_audit():
    apps = list(settings.INSTALLED_APPS)

    assert apps.index("customers") + 1 == apps.index("catalog")
    assert apps.index("catalog") + 1 == apps.index("audit")


def test_product_routes_resolve_with_the_slug():
    for path in (URL, "/api/orgs/acme/products/7/"):
        assert resolve(path).kwargs["org_slug"] == "acme"
    assert resolve("/api/orgs/acme/products/7/").kwargs["pk"] == "7"


def test_product_defaults_to_active_and_protects_its_organization():
    org = _acme()
    product = _make_product(org, name="Hosting")

    fresh = _product_model().objects.get(pk=product.pk)
    assert (fresh.organization_id, fresh.name, fresh.active) == (org.pk, "Hosting", True)
    assert "Hosting" in str(fresh)
    with pytest.raises(ProtectedError), transaction.atomic():
        org.delete()
    assert type(org).objects.filter(pk=org.pk).exists()


def test_product_serializer_lists_exactly_id_name_active():
    serializers = require("catalog.serializers")

    assert tuple(serializers.ProductSerializer.Meta.fields) == ("id", "name", "active")


# --- create and edit --------------------------------------------------------------------------


def test_admin_creates_a_product():
    org = _acme()
    _, client = _client(org)

    response = client.post(URL, {"name": "Hosting"})

    assert response.status_code == 201
    product = _product_model().objects.get()
    assert response.json() == {"id": product.pk, "name": "Hosting", "active": True}
    assert _fields(product) == (org.pk, "Hosting", True)


def test_owner_creates_an_inactive_product_and_organization_in_body_is_ignored():
    org = _acme()
    beta = make_org(slug="beta")
    _, client = _client(org, role="owner")

    response = client.post(URL, {"name": "Legacy", "active": False, "organization": beta.pk})

    assert response.status_code == 201
    product = _product_model().objects.get()
    assert response.json() == {"id": product.pk, "name": "Legacy", "active": False}
    assert _fields(product) == (org.pk, "Legacy", False)


def test_admin_deactivates_a_product():
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org)

    response = client.patch(_url(product), {"active": False})

    assert response.status_code == 200
    assert response.json() == {"id": product.pk, "name": "Hosting", "active": False}
    assert _fields(product) == (org.pk, "Hosting", False)
    assert client.get(_url(product)).json() == response.json()


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_writes_are_refused(role):
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org, role=role)
    audit_before = _audit_count()

    created = client.post(URL, {"name": "Hosting"})
    edited = client.patch(_url(product), {"active": False})

    for response in (created, edited):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert _product_rows() == [(product.pk, org.pk, "Hosting", True)]
    assert _audit_count() == audit_before


@pytest.mark.parametrize("role", ["viewer", "member"])
def test_every_member_lists_and_retrieves(role):
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org, role=role)

    listed = client.get(URL)
    retrieved = client.get(_url(product))

    assert listed.status_code == 200
    assert listed.json() == {
        "count": 1,
        "next": None,
        "previous": None,
        "results": [{"id": product.pk, "name": "Hosting", "active": True}],
    }
    assert retrieved.status_code == 200
    assert retrieved.json() == {"id": product.pk, "name": "Hosting", "active": True}


# --- methods not offered ----------------------------------------------------------------------


@pytest.mark.parametrize(("role", "status"), [("admin", 405), ("owner", 405), ("member", 403)])
def test_delete_is_not_offered(role, status):
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org, role=role)

    response = client.delete(_url(product))

    assert response.status_code == status
    expected = {"detail": 'Method "DELETE" not allowed.'} if status == 405 else FORBIDDEN
    assert response.json() == expected
    assert _fields(product) == (org.pk, "Hosting", True)


def test_put_is_not_offered():
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, admin_client = _client(org)
    _, member_client = _client(org, role="member")
    body = {"name": "Replaced", "active": False}

    admin_put = admin_client.put(_url(product), body)
    member_put = member_client.put(_url(product), body)

    assert admin_put.status_code == 405
    assert admin_put.json() == {"detail": 'Method "PUT" not allowed.'}
    assert member_put.status_code == 403
    assert member_put.json() == FORBIDDEN
    assert _fields(product) == (org.pk, "Hosting", True)


# --- tenant scoping ---------------------------------------------------------------------------


def test_non_member_and_unknown_slug_get_the_same_404():
    org = _acme()
    _make_product(org, name="Hosting")
    outsider = make_membership(organization=make_org(slug="beta"), role="owner").user
    _, member_client = _client(org, role="member")
    rows_before = _product_rows()

    listed = client_for(outsider).get(URL)
    posted = client_for(outsider).post(URL, {"name": "Sneaky"})
    stranger = client_for(make_user()).get(URL)
    unknown = member_client.get("/api/orgs/no-such-org/products/")

    for response in (listed, posted, stranger, unknown):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
    assert listed.content == posted.content == stranger.content == unknown.content
    assert _product_rows() == rows_before


def test_anonymous_list_gets_401():
    response = APIClient().get(URL)

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication credentials were not provided."}


def test_unknown_product_id_gets_404():
    org = _acme()
    _, client = _client(org, role="member")

    response = client.get(f"{URL}999999/")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_other_organizations_product_is_not_found_through_own_slug():
    org = _acme()
    beta = make_org(slug="beta")
    beta_product = _make_product(beta, name="Beta Hosting")
    membership, member_client = _client(org, role="member")
    make_membership(user=membership.user, organization=beta, role="member")
    admin, admin_client = _client(org, role="admin")
    make_membership(user=admin.user, organization=beta, role="admin")
    audit_before = _audit_count()

    foreign = member_client.get(_url(beta_product))
    unknown = member_client.get(f"{URL}999999/")
    foreign_patch = admin_client.patch(_url(beta_product), {"active": False})

    assert foreign.status_code == 404
    assert foreign.json() == NOT_FOUND
    assert foreign.content == unknown.content
    assert foreign_patch.status_code == 404
    assert foreign_patch.content == unknown.content
    assert _fields(beta_product) == (beta.pk, "Beta Hosting", True)
    assert _audit_count() == audit_before


def test_list_never_mixes_organizations():
    org = _acme()
    beta = make_org(slug="beta")
    acme_product = _make_product(org, name="Acme Hosting")
    _make_product(beta, name="Beta Hosting")
    membership, client = _client(org, role="member")
    make_membership(user=membership.user, organization=beta, role="member")

    body = client.get(URL).json()

    assert body["count"] == 1
    assert [row["id"] for row in body["results"]] == [acme_product.pk]


# --- audit rows -------------------------------------------------------------------------------


def _rows(action):
    return list(
        _audit_log()
        .objects.filter(action=action)
        .values(
            "organization_id",
            "actor_id",
            "object_type",
            "object_id",
            "from_state",
            "to_state",
            "data",
        )
    )


def test_deactivating_writes_one_product_deactivated_row():
    org = _acme()
    product = _make_product(org, name="Hosting")
    admin, client = _client(org)
    audit_before = _audit_count()

    response = client.patch(_url(product), {"active": False})

    assert response.status_code == 200
    assert _audit_count() == audit_before + 1
    assert _rows("product.deactivated") == [
        {
            "organization_id": org.pk,
            "actor_id": admin.user.pk,
            "object_type": "product",
            "object_id": product.pk,
            "from_state": "active",
            "to_state": "inactive",
            "data": response.json(),
        }
    ]


def test_reactivating_writes_one_product_activated_row():
    org = _acme()
    product = _make_product(org, name="Hosting", active=False)
    owner, client = _client(org, role="owner")
    audit_before = _audit_count()

    response = client.patch(_url(product), {"active": True})

    assert response.status_code == 200
    assert response.json() == {"id": product.pk, "name": "Hosting", "active": True}
    assert _audit_count() == audit_before + 1
    assert _rows("product.activated") == [
        {
            "organization_id": org.pk,
            "actor_id": owner.user.pk,
            "object_type": "product",
            "object_id": product.pk,
            "from_state": "inactive",
            "to_state": "active",
            "data": {"id": product.pk, "name": "Hosting", "active": True},
        }
    ]


def test_create_rename_and_unchanged_active_write_no_row():
    org = _acme()
    _, client = _client(org)
    audit_before = _audit_count()

    created = client.post(URL, {"name": "Hosting"})
    product = _product_model().objects.get(pk=created.json()["id"])
    renamed = client.patch(_url(product), {"name": "Managed Hosting"})
    same_active = client.patch(_url(product), {"active": True})
    inactive_created = client.post(URL, {"name": "Legacy", "active": False})

    assert created.status_code == 201
    assert renamed.status_code == 200
    assert renamed.json() == {"id": product.pk, "name": "Managed Hosting", "active": True}
    assert same_active.status_code == 200
    assert inactive_created.status_code == 201
    assert _audit_count() == audit_before


def test_deactivating_an_inactive_product_writes_no_row():
    org = _acme()
    product = _make_product(org, name="Hosting", active=False)
    _, client = _client(org)
    audit_before = _audit_count()

    response = client.patch(_url(product), {"active": False, "name": "Old Hosting"})

    assert response.status_code == 200
    assert response.json() == {"id": product.pk, "name": "Old Hosting", "active": False}
    assert _audit_count() == audit_before


# --- fresh read and lock conflict -------------------------------------------------------------


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def _demote(membership):
    return lambda: type(membership).objects.filter(pk=membership.pk).update(role="member")


def test_admin_lowered_to_member_before_create_is_rechecked(monkeypatch):
    org = _acme()
    _make_product(org, name="Hosting")
    admin, client = _client(org)
    rows_before = _product_rows()
    audit_before = _audit_count()
    calls = _install_hook(monkeypatch, "catalog.create_product", _demote(admin))

    response = client.post(URL, {"name": "Storage"})

    assert calls == ["catalog.create_product"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _product_rows() == rows_before
    assert _audit_count() == audit_before


def test_admin_lowered_to_member_before_patch_is_rechecked(monkeypatch):
    org = _acme()
    product = _make_product(org, name="Hosting")
    admin, client = _client(org)
    rows_before = _product_rows()
    audit_before = _audit_count()
    calls = _install_hook(monkeypatch, "catalog.update_product", _demote(admin))

    response = client.patch(_url(product), {"active": False})

    assert calls == ["catalog.update_product"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _product_rows() == rows_before
    assert _audit_count() == audit_before


def test_product_deleted_before_patch_gets_404(monkeypatch):
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org)
    audit_before = _audit_count()
    _install_hook(
        monkeypatch,
        "catalog.update_product",
        lambda: _product_model().objects.filter(pk=product.pk).delete(),
    )

    response = client.patch(_url(product), {"active": False})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert not _product_model().objects.filter(pk=product.pk).exists()
    assert _audit_count() == audit_before


def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org)
    count_before = _product_model().objects.count()
    audit_before = _audit_count()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    created = client.post(URL, {"name": "Hosting"})
    edited = client.patch(_url(product), {"active": False})

    assert created.status_code == 409
    assert created.json() == ORG_LOCKED
    assert edited.status_code == 409
    assert edited.json() == PRODUCT_LOCKED
    assert _product_model().objects.count() == count_before
    assert _fields(product) == (org.pk, "Hosting", True)
    assert _audit_count() == audit_before


def test_create_locks_the_organization_and_patch_locks_the_product_before_re_reads():
    org = _acme()
    product = _make_product(org, name="Hosting")
    _, client = _client(org)

    with CaptureQueriesContext(connection) as create_ctx:
        created = client.post(URL, {"name": "Storage"})
    with CaptureQueriesContext(connection) as patch_ctx:
        edited = client.patch(_url(product), {"active": False})

    assert created.status_code == 201
    assert edited.status_code == 200
    create_block = block_statements(create_ctx)
    patch_block = block_statements(patch_ctx)
    assert create_block[0].startswith('UPDATE "tenancy_organization"'), create_block[:3]
    assert patch_block[0].startswith('UPDATE "catalog_product"'), patch_block[:3]
    for block in (create_block, patch_block):
        assert any(
            sql.startswith("SELECT") and '"tenancy_membership"' in sql for sql in block[1:]
        ), block
    assert any(sql.startswith('INSERT INTO "catalog_product"') for sql in create_block[1:])
    assert any(
        sql.startswith("SELECT") and '"catalog_product"' in sql for sql in patch_block[1:]
    ), patch_block


# --- concurrency ------------------------------------------------------------------------------


def test_two_deactivations_at_the_same_time(tmp_path):
    result = run_scenario("catalog.concurrent_product_deactivate", tmp_path)

    assert result["db_name"] == str(tmp_path / "db.sqlite3")
    assert [r["status"] for r in result["responses"]] == [200, 200], result["responses"]
    for response in result["responses"]:
        assert response["body"]["active"] is False
    assert result["deactivated_rows"] == [{"from_state": "active", "to_state": "inactive"}]
    assert result["activated_rows"] == 0
    assert result["active"] is False
