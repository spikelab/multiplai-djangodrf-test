"""Operators create organizations and manage memberships in Django admin."""

import pytest
from django.test import Client

from tests.api import client_for
from tests.factories import make_customer, make_membership, make_org, make_user
from tests.support import require

pytestmark = pytest.mark.django_db

ORG_ADD = "/admin/tenancy/organization/add/"
ORG_CHANGELIST = "/admin/tenancy/organization/"
MEMBERSHIP_ADD = "/admin/tenancy/membership/add/"
MEMBERSHIP_CHANGELIST = "/admin/tenancy/membership/"


def _org_change(org):
    return f"/admin/tenancy/organization/{org.pk}/change/"


def _membership_change(membership_pk):
    return f"/admin/tenancy/membership/{membership_pk}/change/"


def _membership_delete(membership_pk):
    return f"/admin/tenancy/membership/{membership_pk}/delete/"


def _models():
    return require("tenancy.models")


def _audit_rows():
    return require("audit.models").AuditLog.objects.all()


@pytest.fixture
def root():
    return make_user(username="root", is_staff=True, is_superuser=True)


@pytest.fixture
def admin_client(root):
    client = Client()
    client.force_login(root)
    return client


def _put(data, bound_field):
    value = bound_field.value()
    if value is None or value is False:
        return
    data[bound_field.html_name] = "on" if value is True else value


def _page(client, url):
    """GET an admin form page and return it with the POST data a browser would submit."""
    page = client.get(url)
    assert page.status_code == 200, f"GET {url} -> {page.status_code}"
    data = {}
    for bound_field in page.context["adminform"].form:
        _put(data, bound_field)
    for inline in page.context["inline_admin_formsets"]:
        formset = inline.formset
        for bound_field in formset.management_form:
            _put(data, bound_field)
        for form in formset.forms:
            for bound_field in form:
                _put(data, bound_field)
    return page, data


def _membership_formset(page):
    formsets = [inline.formset for inline in page.context["inline_admin_formsets"]]
    matches = [fs for fs in formsets if fs.model is _models().Membership]
    assert matches, "The Organization admin must carry a Membership inline"
    return matches[0]


def _add_org_with_owner(client, owner):
    page, data = _page(client, ORG_ADD)
    formset = _membership_formset(page)
    row = formset.forms[formset.initial_form_count()]
    data.update({"name": "Acme", "slug": "acme"})
    data[row.add_prefix("user")] = owner.pk
    data[row.add_prefix("role")] = "owner"
    response = client.post(ORG_ADD, data)
    assert response.status_code == 302, response.content.decode()[:2000]
    return _models().Organization.objects.get(slug="acme")


# --- Organizations ------------------------------------------------------------------------


def test_organization_add_form_creates_organization_with_default_terms(admin_client):
    _, data = _page(admin_client, ORG_ADD)
    data.update({"name": "Acme", "slug": "acme"})

    response = admin_client.post(ORG_ADD, data)

    assert response.status_code == 302
    org = _models().Organization.objects.get(slug="acme")
    assert org.name == "Acme"
    assert org.payment_terms_days == 30
    assert not org.memberships.exists()
    assert _audit_rows().count() == 0


def test_first_owner_added_through_the_inline_can_use_the_api(admin_client):
    owner = make_user(username="uma")

    org = _add_org_with_owner(admin_client, owner)

    api = client_for(owner)
    read = api.get("/api/orgs/acme/")
    assert read.status_code == 200
    assert read.json() == {"name": "Acme", "slug": "acme", "payment_terms_days": 30}
    patch = api.patch("/api/orgs/acme/", {"payment_terms_days": 14}, format="json")
    assert patch.status_code == 200
    assert patch.json()["payment_terms_days"] == 14
    listing = api.get("/api/orgs/acme/memberships/").json()
    assert listing["count"] == 1
    assert [(m["username"], m["role"]) for m in listing["results"]] == [("uma", "owner")]
    assert org.memberships.get().user == owner


def test_organization_and_membership_changelists_load(admin_client):
    make_membership(organization=make_org(slug="acme"), role="owner")
    make_membership(organization=make_org(slug="beta"), role="viewer")

    assert admin_client.get(ORG_CHANGELIST).status_code == 200
    assert admin_client.get(MEMBERSHIP_CHANGELIST).status_code == 200


def test_non_staff_user_is_kept_out_of_admin():
    make_user(username="plain", password="pw")  # gitleaks:allow
    browser = Client()

    credentials = {"username": "plain", "password": "pw"}  # gitleaks:allow
    login = browser.post("/admin/login/", {**credentials, "next": "/admin/"})
    home = browser.get("/admin/")

    assert login.status_code == 200
    assert "_auth_user_id" not in browser.session
    assert home.status_code == 302
    assert home["Location"].startswith("/admin/login/")


# --- Audit rows from admin ------------------------------------------------------------------


def test_membership_changes_in_admin_write_one_audit_row_each(admin_client, root):
    owner = make_user(username="uma")
    viewer = make_user(username="vic")
    org = _add_org_with_owner(admin_client, owner)
    owner_pk = org.memberships.get(user=owner).pk

    added = admin_client.post(
        MEMBERSHIP_ADD, {"organization": org.pk, "user": viewer.pk, "role": "viewer"}
    )
    assert added.status_code == 302
    v_membership = org.memberships.get(user=viewer)
    v_pk = v_membership.pk

    assert admin_client.post(_membership_change(v_pk), {"role": "member"}).status_code == 302
    assert _audit_rows().filter(action="membership.updated").count() == 1
    assert admin_client.post(_membership_change(v_pk), {"role": "member"}).status_code == 302
    assert _audit_rows().filter(action="membership.updated").count() == 1

    v_membership.refresh_from_db()
    before_delete = dict(require("tenancy.serializers").MembershipSerializer(v_membership).data)
    deleted = admin_client.post(_membership_delete(v_pk), {"post": "yes"})
    assert deleted.status_code == 302
    assert not _models().Membership.objects.filter(pk=v_pk).exists()

    rows = _audit_rows()
    assert rows.count() == 4
    assert all(r.organization_id == org.pk for r in rows)
    assert all(r.actor_id == root.pk for r in rows)
    assert all(r.object_type == "membership" for r in rows)

    created = rows.filter(action="membership.created")
    assert sorted((r.object_id, r.from_state, r.to_state) for r in created) == sorted(
        [(owner_pk, None, "owner"), (v_pk, None, "viewer")]
    )
    updated = rows.get(action="membership.updated")
    assert (updated.object_id, updated.from_state, updated.to_state) == (v_pk, "viewer", "member")
    removed = rows.get(action="membership.deleted")
    assert (removed.object_id, removed.from_state, removed.to_state) == (v_pk, "member", None)
    assert removed.data == before_delete


def test_inline_role_change_and_new_row_are_audited_and_user_stays_fixed(admin_client, root):
    org = make_org(name="Acme", slug="acme")
    owner = make_user(username="uma")
    intruder = make_user(username="ian")
    newcomer = make_user(username="wes")
    only_owner = make_membership(user=owner, organization=org, role="owner")

    page, data = _page(admin_client, _org_change(org))
    formset = _membership_formset(page)
    existing = formset.forms[0]
    extra = formset.forms[formset.initial_form_count()]
    # Demoting the only owner is allowed: admin is not held to the last-owner rule.
    data[existing.add_prefix("user")] = intruder.pk
    data[existing.add_prefix("role")] = "admin"
    data[extra.add_prefix("user")] = newcomer.pk
    data[extra.add_prefix("role")] = "member"

    response = admin_client.post(_org_change(org), data)

    assert response.status_code == 302, response.content.decode()[:2000]
    only_owner.refresh_from_db()
    assert only_owner.user_id == owner.pk
    assert only_owner.role == "admin"
    assert not org.memberships.filter(user=intruder).exists()
    new_membership = org.memberships.get(user=newcomer)
    assert new_membership.role == "member"

    rows = _audit_rows()
    assert rows.count() == 2
    updated = rows.get(action="membership.updated")
    assert (updated.object_id, updated.from_state, updated.to_state, updated.actor_id) == (
        only_owner.pk, "owner", "admin", root.pk,
    )
    created = rows.get(action="membership.created")
    assert (created.object_id, created.from_state, created.to_state, created.actor_id) == (
        new_membership.pk, None, "member", root.pk,
    )


def test_inline_save_with_unchanged_rows_writes_no_audit_row(admin_client):
    org = make_org(name="Acme", slug="acme")
    make_membership(organization=org, role="owner")
    make_membership(organization=org, role="viewer")

    _, data = _page(admin_client, _org_change(org))
    response = admin_client.post(_org_change(org), data)

    assert response.status_code == 302, response.content.decode()[:2000]
    assert sorted(org.memberships.values_list("role", flat=True)) == ["owner", "viewer"]
    assert _audit_rows().count() == 0


def test_inline_delete_of_the_only_owner_is_allowed_and_audited(admin_client, root):
    org = make_org(name="Acme", slug="acme")
    only_owner = make_membership(organization=org, role="owner")
    owner_pk = only_owner.pk

    page, data = _page(admin_client, _org_change(org))
    row = _membership_formset(page).forms[0]
    data[row.add_prefix("DELETE")] = "on"
    response = admin_client.post(_org_change(org), data)

    assert response.status_code == 302, response.content.decode()[:2000]
    assert not org.memberships.exists()
    row = _audit_rows().get()
    assert (row.action, row.object_id, row.from_state, row.to_state, row.actor_id) == (
        "membership.deleted", owner_pk, "owner", None, root.pk,
    )


def test_inline_delete_audits_the_stored_role_not_the_submitted_one(admin_client, root):
    org = make_org(name="Acme", slug="acme")
    only_owner = make_membership(organization=org, role="owner")
    owner_pk = only_owner.pk

    page, data = _page(admin_client, _org_change(org))
    row = _membership_formset(page).forms[0]
    data[row.add_prefix("DELETE")] = "on"
    # The same row also submits a different role; the deletion must not record it.
    data[row.add_prefix("role")] = "admin"
    response = admin_client.post(_org_change(org), data)

    assert response.status_code == 302, response.content.decode()[:2000]
    assert not org.memberships.exists()
    audit = _audit_rows().get()
    assert (audit.action, audit.object_id, audit.from_state, audit.to_state) == (
        "membership.deleted", owner_pk, "owner", None,
    )  # fmt: skip
    assert audit.data["role"] == "owner"


def _bulk_delete(client, *memberships):
    return client.post(
        MEMBERSHIP_CHANGELIST,
        {
            "action": "delete_selected",
            "_selected_action": [m.pk for m in memberships],
            "post": "yes",
        },
    )


def test_bulk_delete_writes_one_deleted_row_per_membership(admin_client, root):
    org = make_org(slug="acme")
    first = make_membership(organization=org, role="viewer")
    second = make_membership(organization=org, role="admin")
    ids = {first.pk: "viewer", second.pk: "admin"}
    assert _audit_rows().count() == 0

    response = _bulk_delete(admin_client, first, second)

    assert response.status_code == 302
    assert not _models().Membership.objects.filter(pk__in=ids).exists()
    rows = _audit_rows()
    assert rows.count() == 2
    assert {r.object_id: r.from_state for r in rows} == ids
    assert all(r.action == "membership.deleted" for r in rows)
    assert all(r.actor_id == root.pk and r.to_state is None for r in rows)


class AuditDown(Exception):
    pass


def test_bulk_delete_is_all_or_nothing_when_auditing_fails(admin_client, monkeypatch):
    audit_services = require("audit.services")
    real_record_event = audit_services.record_event
    calls = []

    def record_event_failing_second(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise AuditDown("audit store unavailable")
        return real_record_event(*args, **kwargs)

    monkeypatch.setattr(audit_services, "record_event", record_event_failing_second)
    org = make_org(slug="acme")
    first = make_membership(organization=org, role="viewer")
    second = make_membership(organization=org, role="member")

    with pytest.raises(AuditDown):
        _bulk_delete(admin_client, first, second)

    assert len(calls) == 2
    assert _models().Membership.objects.filter(pk__in=[first.pk, second.pk]).count() == 2
    assert _audit_rows().count() == 0


# --- Read-only fields -----------------------------------------------------------------------


def test_membership_change_form_keeps_organization_and_user(admin_client):
    acme = make_org(slug="acme")
    beta = make_org(slug="beta")
    original_user = make_user()
    other_user = make_user()
    membership = make_membership(user=original_user, organization=acme, role="member")

    response = admin_client.post(
        _membership_change(membership.pk),
        {"organization": beta.pk, "user": other_user.pk, "role": "member"},
    )

    assert response.status_code == 302, response.content.decode()[:2000]
    membership.refresh_from_db()
    assert membership.organization_id == acme.pk
    assert membership.user_id == original_user.pk
    assert membership.role == "member"
    assert _audit_rows().count() == 0


# --- Protected deletes ----------------------------------------------------------------------


def test_admin_delete_of_a_referenced_organization_is_refused(admin_client):
    acme = make_org(name="Acme", slug="acme")
    customers = [make_customer(organization=acme) for _ in range(2)]
    memberships = [make_membership(organization=acme, role=r) for r in ("owner", "viewer")]

    response = admin_client.post(f"/admin/tenancy/organization/{acme.pk}/delete/", {"post": "yes"})

    assert response.status_code == 200
    assert response.context["protected"]
    assert _models().Organization.objects.filter(pk=acme.pk).exists()
    customer_model = type(customers[0])
    assert customer_model.objects.filter(pk__in=[c.pk for c in customers]).count() == 2
    assert _models().Membership.objects.filter(pk__in=[m.pk for m in memberships]).count() == 2
    assert _audit_rows().count() == 0
