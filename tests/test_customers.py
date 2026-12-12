import pytest
from django.conf import settings
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIClient

from tests.api import client_for
from tests.factories import make_customer, make_membership, make_org, make_user
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
INVALID_PAGE = {"detail": "Invalid page."}
LOCKED = {"detail": "The organization is being changed by another request. Try again."}
CLASH = {"email": ["A customer with this email already exists in this organization."]}
BLANK = ["This field may not be blank."]
URL = "/api/orgs/acme/customers/"


def _customer_model():
    return require("customers.models").Customer


def _audit_count():
    return require("audit.models").AuditLog.objects.count()


def _url(customer, slug="acme"):
    return f"/api/orgs/{slug}/customers/{customer.pk}/"


def _acme():
    return make_org(name="Acme", slug="acme")


def _member_client(org, role="member"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _fields(customer):
    customer = _customer_model().objects.get(pk=customer.pk)
    return (customer.organization_id, customer.name, customer.email, customer.archived_at)


# --- wiring -----------------------------------------------------------------------------------


def test_customers_app_sits_between_tenancy_and_audit():
    apps = list(settings.INSTALLED_APPS)

    assert "customers" in apps
    assert apps.index("tenancy") < apps.index("customers") < apps.index("audit")
    assert apps.index("customers") == apps.index("tenancy") + 1


def test_customer_routes_resolve_with_the_slug():
    for path in (URL, "/api/orgs/acme/customers/7/"):
        match = resolve(path)
        assert match.kwargs["org_slug"] == "acme"
    assert resolve("/api/orgs/acme/customers/7/").kwargs["pk"] == "7"


def test_customer_model_stores_required_non_blank_fields():
    model = _customer_model()
    name = model._meta.get_field("name")
    email = model._meta.get_field("email")

    assert (name.null, name.blank, name.max_length) == (False, False, 200)
    assert (email.null, email.blank, email.max_length) == (False, False, 254)
    assert model._meta.get_field("archived_at").null is True
    customer = make_customer(name="Acme Buyer", email="buyer@example.com")
    assert str(customer)


# --- create and edit --------------------------------------------------------------------------


def test_member_creates_a_customer():
    org = _acme()
    _, client = _member_client(org)

    response = client.post(URL, {"name": "Acme Buyer", "email": "buyer@example.com"})

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "id": body["id"],
        "name": "Acme Buyer",
        "email": "buyer@example.com",
        "archived_at": None,
    }
    created = _customer_model().objects.get(pk=body["id"])
    assert (created.organization_id, created.name, created.email) == (
        org.pk,
        "Acme Buyer",
        "buyer@example.com",
    )
    assert created.archived_at is None


@pytest.mark.parametrize("role", ["admin", "owner"])
def test_admin_and_owner_create_too(role):
    org = _acme()
    _, client = _member_client(org, role=role)

    response = client.post(URL, {"name": "C", "email": "c@example.com"})

    assert response.status_code == 201
    assert _customer_model().objects.filter(organization=org, email="c@example.com").exists()


def test_member_edits_a_customer():
    org = _acme()
    customer = make_customer(organization=org, name="Old Name", email="buyer@example.com")
    _, client = _member_client(org)

    response = client.patch(_url(customer), {"name": "New Name"})

    assert response.status_code == 200
    assert response.json() == {
        "id": customer.pk,
        "name": "New Name",
        "email": "buyer@example.com",
        "archived_at": None,
    }
    assert _fields(customer) == (org.pk, "New Name", "buyer@example.com", None)


def test_invalid_email_is_refused():
    org = _acme()
    _, client = _member_client(org)

    response = client.post(URL, {"name": "X", "email": "not-an-email"})

    assert response.status_code == 400
    assert response.json() == {"email": ["Enter a valid email address."]}
    assert not _customer_model().objects.exists()


def test_name_and_email_are_required():
    org = _acme()
    _, client = _member_client(org)

    response = client.post(URL, {})

    assert response.status_code == 400
    assert response.json() == {
        "name": ["This field is required."],
        "email": ["This field is required."],
    }
    assert not _customer_model().objects.exists()


def test_blank_or_null_email_or_name_is_refused():
    org = _acme()
    _, client = _member_client(org)

    blank_email = client.post(URL, {"name": "X", "email": ""})
    blank_name = client.post(URL, {"name": "", "email": "x@example.com"})
    null_name = client.post(URL, {"name": None, "email": "x@example.com"})

    assert blank_email.status_code == 400
    assert blank_email.json() == {"email": BLANK}
    assert blank_name.status_code == 400
    assert blank_name.json() == {"name": BLANK}
    assert null_name.status_code == 400
    assert null_name.json() == {"name": ["This field may not be null."]}
    assert not _customer_model().objects.exists()


def test_patch_cannot_clear_email_or_name():
    org = _acme()
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    _, client = _member_client(org)

    cleared_email = client.patch(_url(customer), {"email": ""})
    cleared_name = client.patch(_url(customer), {"name": ""})

    assert cleared_email.status_code == 400
    assert cleared_email.json() == {"email": BLANK}
    assert cleared_name.status_code == 400
    assert cleared_name.json() == {"name": BLANK}
    assert _fields(customer) == (org.pk, "Buyer", "buyer@example.com", None)


def test_archived_at_in_patch_is_ignored():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _member_client(org)

    response = client.patch(_url(customer), {"archived_at": "2026-01-01T00:00:00Z"})

    assert response.status_code == 200
    assert response.json()["archived_at"] is None
    assert _fields(customer)[3] is None


def test_organization_in_a_create_body_is_ignored():
    org = _acme()
    beta = make_org(slug="beta")
    membership, client = _member_client(org)
    make_membership(user=membership.user, organization=beta, role="member")

    response = client.post(
        URL, {"name": "C", "email": "c@example.com", "organization": beta.pk, "archived_at": None}
    )

    assert response.status_code == 201
    created = _customer_model().objects.get(pk=response.json()["id"])
    assert created.organization_id == org.pk
    assert not _customer_model().objects.filter(organization=beta).exists()


def test_creates_and_edits_write_no_audit_row():
    org = _acme()
    _, client = _member_client(org)
    before = _audit_count()

    created = client.post(URL, {"name": "C", "email": "c@example.com"})
    renamed = client.patch(f"{URL}{created.json()['id']}/", {"name": "Renamed"})

    assert created.status_code == 201
    assert renamed.status_code == 200
    assert _audit_count() == before


# --- email uniqueness -------------------------------------------------------------------------


def test_same_email_in_different_case_is_a_clash():
    org = _acme()
    make_customer(organization=org, email="buyer@example.com")
    _, client = _member_client(org)

    response = client.post(URL, {"name": "Other", "email": "Buyer@Example.COM"})

    assert response.status_code == 400
    assert response.json() == CLASH
    assert _customer_model().objects.filter(organization=org).count() == 1


def test_archived_customer_email_still_clashes():
    org = _acme()
    make_customer(organization=org, email="buyer@example.com", archived_at=timezone.now())
    _, client = _member_client(org)

    response = client.post(URL, {"name": "Other", "email": "buyer@example.com"})

    assert response.status_code == 400
    assert response.json() == CLASH
    assert _customer_model().objects.filter(organization=org).count() == 1


def test_edit_into_a_clash_is_refused():
    org = _acme()
    make_customer(organization=org, email="buyer@example.com")
    second = make_customer(organization=org, name="Second", email="second@example.com")
    _, client = _member_client(org)

    response = client.patch(_url(second), {"name": "Renamed", "email": "BUYER@example.com"})

    assert response.status_code == 400
    assert response.json() == CLASH
    assert _fields(second) == (org.pk, "Second", "second@example.com", None)


def test_changing_the_case_of_its_own_email_is_not_a_clash():
    org = _acme()
    customer = make_customer(organization=org, email="buyer@example.com")
    _, client = _member_client(org)

    response = client.patch(_url(customer), {"email": "BUYER@example.com"})

    assert response.status_code == 200
    assert response.json()["email"] == "BUYER@example.com"
    assert _fields(customer)[2] == "BUYER@example.com"


def test_same_email_in_another_organization_is_allowed():
    make_customer(organization=_acme(), email="buyer@example.com")
    beta = make_org(slug="beta")
    _, client = _member_client(beta)

    response = client.post(
        "/api/orgs/beta/customers/", {"name": "Beta Buyer", "email": "buyer@example.com"}
    )

    assert response.status_code == 201
    assert _customer_model().objects.filter(email="buyer@example.com").count() == 2


def test_database_refuses_a_clash():
    org = _acme()
    make_customer(organization=org, email="buyer@example.com")

    with pytest.raises(IntegrityError), transaction.atomic():
        _customer_model().objects.create(organization=org, name="Dup", email="BUYER@EXAMPLE.COM")

    assert _customer_model().objects.filter(organization=org).count() == 1


def test_clash_caught_only_by_the_database_is_still_a_400(monkeypatch):
    services = require("customers.services")
    org = _acme()
    make_customer(organization=org, email="buyer@example.com")
    second = make_customer(organization=org, name="Second", email="second@example.com")
    _, client = _member_client(org)
    assert services.email_taken(organization_id=org.pk, email="Buyer@Example.com", exclude_pk=None)
    monkeypatch.setattr(services, "email_taken", lambda **kwargs: False)

    created = client.post(URL, {"name": "Other", "email": "Buyer@Example.com"})
    edited = client.patch(_url(second), {"email": "Buyer@Example.com"})

    assert created.status_code == 400
    assert created.json() == CLASH
    assert edited.status_code == 400
    assert edited.json() == CLASH
    assert _customer_model().objects.filter(email__iexact="buyer@example.com").count() == 1
    assert _fields(second) == (org.pk, "Second", "second@example.com", None)


def test_email_taken_checks_case_insensitively_within_one_organization():
    services = require("customers.services")
    org = _acme()
    customer = make_customer(organization=org, email="buyer@example.com")
    other_org = make_org(slug="beta")

    assert services.email_taken(organization_id=org.pk, email="BUYER@example.com", exclude_pk=None)
    assert not services.email_taken(
        organization_id=org.pk, email="BUYER@example.com", exclude_pk=customer.pk
    )
    assert not services.email_taken(
        organization_id=other_org.pk, email="buyer@example.com", exclude_pk=None
    )


# --- pagination -------------------------------------------------------------------------------


def test_list_pages_at_50():
    org = _acme()
    for _ in range(51):
        make_customer(organization=org)
    _, client = _member_client(org, role="viewer")

    first = client.get(URL)

    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 51
    assert len(body["results"]) == 50
    assert body["next"] is not None
    assert body["previous"] is None

    second = client.get(body["next"])

    assert second.status_code == 200
    page2 = second.json()
    assert len(page2["results"]) == 1
    assert page2["next"] is None
    assert page2["previous"] is not None
    ids = [c["id"] for c in body["results"]] + [c["id"] for c in page2["results"]]
    assert ids == sorted(
        _customer_model().objects.filter(organization=org).values_list("pk", flat=True)
    )

    third = client.get(URL, {"page": 3})

    assert third.status_code == 404
    assert third.json() == INVALID_PAGE


def test_page_past_the_end_is_not_rewritten():
    org = _acme()
    make_customer(organization=org)
    _, client = _member_client(org)

    response = client.get(URL, {"page": 99})

    assert response.status_code == 404
    assert response.json() == INVALID_PAGE


# --- list filters -----------------------------------------------------------------------------


def _active_and_archived():
    org = _acme()
    active = make_customer(organization=org, name="Active", email="buyer@example.com")
    archived = make_customer(
        organization=org, name="Archived", email="old@example.com", archived_at=timezone.now()
    )
    _, client = _member_client(org, role="viewer")
    return client, active, archived


def _ids(response):
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["count"] == len(body["results"])
    return [c["id"] for c in body["results"]]


def test_default_list_hides_archived():
    client, active, _ = _active_and_archived()

    assert _ids(client.get(URL)) == [active.pk]


def test_include_archived_shows_both():
    client, active, archived = _active_and_archived()

    assert _ids(client.get(URL, {"include_archived": "true"})) == [active.pk, archived.pk]


def test_archived_filter_alone_decides():
    client, active, archived = _active_and_archived()

    assert _ids(client.get(URL, {"archived": "true"})) == [archived.pk]
    assert _ids(client.get(URL, {"archived": "false"})) == [active.pk]
    assert _ids(client.get(URL, {"archived": "false", "include_archived": "true"})) == [active.pk]


def test_email_filter_ignores_case():
    client, active, _ = _active_and_archived()

    assert _ids(client.get(URL, {"email": "BUYER@EXAMPLE.COM"})) == [active.pk]
    assert _ids(client.get(URL, {"email": "buyer@example"})) == []


def test_archived_customer_is_still_retrievable():
    client, _, archived = _active_and_archived()

    response = client.get(_url(archived))

    assert response.status_code == 200
    assert response.json()["id"] == archived.pk
    assert response.json()["archived_at"] is not None


# --- tenant access ----------------------------------------------------------------------------


def test_anonymous_list_gets_401():
    _acme()

    response = APIClient().get(URL)

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication credentials were not provided."}


def test_non_member_and_unknown_slug_get_the_same_404():
    org = _acme()
    make_customer(organization=org)
    outsider = make_membership(organization=make_org(slug="beta"), role="owner").user
    _, member_client = _member_client(org)
    before = _customer_model().objects.count()

    listed = client_for(outsider).get(URL)
    posted = client_for(outsider).post(URL, {"name": "C", "email": "c@example.com"})
    unknown = member_client.get("/api/orgs/no-such-org/customers/")

    for response in (listed, posted, unknown):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
    assert posted.content == listed.content == unknown.content
    assert _customer_model().objects.count() == before


def test_user_with_no_membership_at_all_gets_404():
    _acme()

    response = client_for(make_user()).get(URL)

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_other_organizations_customer_is_not_found_through_own_slug():
    org = _acme()
    beta = make_org(slug="beta")
    membership, client = _member_client(org)
    make_membership(user=membership.user, organization=beta, role="owner")
    beta_customer = make_customer(organization=beta, name="Beta", email="b@example.com")

    foreign = client.get(_url(beta_customer))
    unknown = client.get(f"{URL}999999/")
    foreign_patch = client.patch(_url(beta_customer), {"name": "Hijacked"})

    assert foreign.status_code == 404
    assert foreign.json() == NOT_FOUND
    assert unknown.status_code == 404
    assert unknown.content == foreign.content
    assert foreign_patch.status_code == 404
    assert foreign_patch.json() == NOT_FOUND
    assert _fields(beta_customer) == (beta.pk, "Beta", "b@example.com", None)


def test_list_never_mixes_organizations():
    org = _acme()
    beta = make_org(slug="beta")
    acme_customer = make_customer(organization=org)
    make_customer(organization=beta)
    membership, client = _member_client(org)
    make_membership(user=membership.user, organization=beta, role="member")

    response = client.get(URL)

    assert response.json()["count"] == 1
    assert _ids(response) == [acme_customer.pk]


def test_viewer_reads_but_cannot_create_or_edit():
    org = _acme()
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    _, client = _member_client(org, role="viewer")

    listed = client.get(URL)
    retrieved = client.get(_url(customer))
    created = client.post(URL, {"name": "C", "email": "c@example.com"})
    edited = client.patch(_url(customer), {"name": "Renamed"})

    assert listed.status_code == 200
    assert retrieved.status_code == 200
    assert retrieved.json() == {
        "id": customer.pk,
        "name": "Buyer",
        "email": "buyer@example.com",
        "archived_at": None,
    }
    for response in (created, edited):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert _customer_model().objects.count() == 1
    assert _fields(customer) == (org.pk, "Buyer", "buyer@example.com", None)


# --- methods not offered ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["member", "admin", "owner"])
def test_delete_is_not_offered(role):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _member_client(org, role=role)

    response = client.delete(_url(customer))

    assert response.status_code == 405
    assert response.json() == {"detail": 'Method "DELETE" not allowed.'}
    assert _customer_model().objects.filter(pk=customer.pk).exists()


def test_viewer_delete_is_refused_with_403():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _member_client(org, role="viewer")

    response = client.delete(_url(customer))

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _customer_model().objects.filter(pk=customer.pk).exists()


def test_put_is_not_offered():
    org = _acme()
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    _, member_client = _member_client(org)
    _, viewer_client = _member_client(org, role="viewer")
    body = {"name": "Replaced", "email": "replaced@example.com"}

    member_put = member_client.put(_url(customer), body)
    viewer_put = viewer_client.put(_url(customer), body)

    assert member_put.status_code == 405
    assert member_put.json() == {"detail": 'Method "PUT" not allowed.'}
    assert viewer_put.status_code == 403
    assert viewer_put.json() == FORBIDDEN
    assert _fields(customer) == (org.pk, "Buyer", "buyer@example.com", None)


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


def test_role_lowered_before_create_is_rechecked(monkeypatch):
    org = _acme()
    membership, client = _member_client(org)
    audit_before = _audit_count()
    calls = _install_hook(
        monkeypatch,
        "customers.create_customer",
        lambda: type(membership).objects.filter(pk=membership.pk).update(role="viewer"),
    )

    response = client.post(URL, {"name": "C", "email": "c@example.com"})

    assert calls == ["customers.create_customer"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert not _customer_model().objects.exists()
    assert _audit_count() == audit_before


def test_role_lowered_before_patch_is_rechecked(monkeypatch):
    org = _acme()
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    membership, client = _member_client(org)
    audit_before = _audit_count()
    calls = _install_hook(
        monkeypatch,
        "customers.update_customer",
        lambda: type(membership).objects.filter(pk=membership.pk).update(role="viewer"),
    )

    response = client.patch(_url(customer), {"name": "New Name"})

    assert calls == ["customers.update_customer"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _fields(customer) == (org.pk, "Buyer", "buyer@example.com", None)
    assert _audit_count() == audit_before


def test_caller_removed_before_create_gets_404(monkeypatch):
    org = _acme()
    make_customer(organization=org)
    membership, client = _member_client(org)
    customers_before = _customer_model().objects.count()
    audit_before = _audit_count()
    _install_hook(
        monkeypatch,
        "customers.create_customer",
        lambda: type(membership).objects.filter(pk=membership.pk).delete(),
    )

    response = client.post(URL, {"name": "C", "email": "c@example.com"})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert _customer_model().objects.count() == customers_before
    assert _audit_count() == audit_before


def test_clash_created_before_the_transaction_is_caught_on_the_fresh_read(monkeypatch):
    org = _acme()
    _, client = _member_client(org)
    _install_hook(
        monkeypatch,
        "customers.create_customer",
        lambda: make_customer(organization=org, email="buyer@example.com"),
    )

    response = client.post(URL, {"name": "C", "email": "BUYER@example.com"})

    assert response.status_code == 400
    assert response.json() == CLASH
    assert _customer_model().objects.filter(organization=org).count() == 1


def test_customer_deleted_before_patch_gets_404(monkeypatch):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _member_client(org)
    _install_hook(
        monkeypatch,
        "customers.update_customer",
        lambda: _customer_model().objects.filter(pk=customer.pk).delete(),
    )

    response = client.patch(_url(customer), {"name": "New Name"})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert not _customer_model().objects.filter(pk=customer.pk).exists()


def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org = _acme()
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    _, client = _member_client(org)
    customers_before = _customer_model().objects.count()
    audit_before = _audit_count()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    created = client.post(URL, {"name": "C", "email": "c@example.com"})
    edited = client.patch(_url(customer), {"name": "New Name"})

    for response in (created, edited):
        assert response.status_code == 409
        assert response.json() == LOCKED
    assert _customer_model().objects.count() == customers_before
    assert _fields(customer) == (org.pk, "Buyer", "buyer@example.com", None)
    assert _audit_count() == audit_before


def test_write_lock_on_the_organization_comes_before_the_re_reads():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _member_client(org)

    with CaptureQueriesContext(connection) as create_ctx:
        created = client.post(URL, {"name": "C", "email": "c@example.com"})
    with CaptureQueriesContext(connection) as patch_ctx:
        edited = client.patch(_url(customer), {"name": "New Name"})

    assert created.status_code == 201
    assert edited.status_code == 200
    for ctx, table_write in ((create_ctx, "INSERT"), (patch_ctx, "UPDATE")):
        block = block_statements(ctx)
        assert block, [q["sql"] for q in ctx.captured_queries]
        assert block[0].startswith('UPDATE "tenancy_organization"'), block[:3]
        assert any(
            sql.startswith("SELECT") and '"tenancy_membership"' in sql for sql in block[1:]
        ), block
        assert any(
            sql.startswith(f'{table_write} INTO "customers_customer"')
            or sql.startswith(f'{table_write} "customers_customer"')
            for sql in block
        ), block


# --- referenced organization ------------------------------------------------------------------


def test_organization_with_a_customer_cannot_be_deleted():
    org = _acme()
    customer = make_customer(organization=org)

    with pytest.raises(ProtectedError), transaction.atomic():
        org.delete()

    assert type(org).objects.filter(pk=org.pk).exists()
    assert _customer_model().objects.filter(pk=customer.pk).exists()
