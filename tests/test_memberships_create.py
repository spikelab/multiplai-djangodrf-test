import itertools

import pytest
from django.contrib.auth import get_user_model
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve

from tests.api import client_for
from tests.factories import make_membership, make_org, make_user
from tests.support import require

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
LOCKED = {"detail": "The organization is being changed by another request. Try again."}
NO_USER = {"username": ["No user with this username."]}
ALREADY = {"username": ["This user is already a member of this organization."]}
URL = "/api/orgs/acme/memberships/"


def _membership_model():
    return require("tenancy.models").Membership


def _audit_count():
    return require("audit.models").AuditLog.objects.count()


def _acme_with(*roles):
    org = make_org(name="Acme", slug="acme")
    return org, [make_membership(organization=org, role=role) for role in roles]


def _role(membership):
    return _membership_model().objects.get(pk=membership.pk).role


# --- scope helper ---------------------------------------------------------------------------


def _may_manage():
    roles = require("tenancy.roles")
    fn = getattr(roles, "may_manage_membership", None)
    assert callable(fn), "Implement tenancy.roles.may_manage_membership"
    return roles, fn


def test_may_manage_membership_named_cases():
    roles, may = _may_manage()
    Role = roles.Role

    assert may(Role.OWNER, Role.OWNER, Role.ADMIN) is True
    assert may(Role.ADMIN, Role.MEMBER, Role.VIEWER) is True
    assert may(Role.ADMIN, Role.MEMBER, None) is True
    assert may(Role.ADMIN, Role.ADMIN) is False
    assert may(Role.ADMIN, Role.MEMBER, Role.OWNER) is False
    assert may(Role.MEMBER, Role.VIEWER) is False


def test_may_manage_membership_over_every_role_combination():
    roles, may = _may_manage()
    order = ["viewer", "member", "admin", "owner"]
    targets = order + [None]

    for caller in order:
        for combo in itertools.product(targets, repeat=2):
            if caller == "owner":
                expected = True
            elif caller == "admin":
                expected = all(r in (None, "viewer", "member") for r in combo)
            else:
                expected = False
            assert may(caller, *combo) is expected, (caller, combo)
        # With no target roles, only the caller's own rank decides.
        assert may(caller) is (caller in ("admin", "owner")), caller


# --- routes and listing ---------------------------------------------------------------------


def test_membership_routes_resolve_with_the_slug():
    for path in (URL, "/api/orgs/acme/memberships/7/"):
        match = resolve(path)
        assert match.kwargs.get("org_slug") == "acme", path


@pytest.mark.django_db
def test_viewer_lists_every_membership():
    org, (owner, admin, viewer) = _acme_with("owner", "admin", "viewer")
    other = make_membership(organization=make_org(slug="beta"), role="owner")

    response = client_for(viewer.user).get(URL)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 3
    assert body["next"] is None and body["previous"] is None
    assert body["results"] == [
        {"id": m.pk, "username": m.user.username, "role": m.role}
        for m in (owner, admin, viewer)
    ]
    assert other.pk not in {r["id"] for r in body["results"]}


@pytest.mark.django_db
def test_member_retrieves_a_membership():
    org, (owner, member) = _acme_with("owner", "member")

    response = client_for(member.user).get(f"{URL}{owner.pk}/")

    assert response.status_code == 200
    assert response.json() == {"id": owner.pk, "username": owner.user.username, "role": "owner"}


@pytest.mark.django_db
def test_unknown_or_foreign_membership_id_gets_404():
    org, (member,) = _acme_with("member")
    beta_membership = make_membership(organization=make_org(slug="beta"), role="owner")
    unknown_id = _membership_model().objects.order_by("-pk").first().pk + 100
    client = client_for(member.user)

    unknown = client.get(f"{URL}{unknown_id}/")
    foreign = client.get(f"{URL}{beta_membership.pk}/")

    assert unknown.status_code == 404
    assert unknown.json() == NOT_FOUND
    assert foreign.status_code == 404
    assert unknown.content == foreign.content


@pytest.mark.django_db
def test_non_member_gets_404_on_list_and_create():
    _acme_with("owner")
    outsider = make_membership(organization=make_org(slug="beta"), role="owner").user
    target = make_user(username="newbie")
    before = _membership_model().objects.count()
    client = client_for(outsider)

    listed = client.get(URL)
    created = client.post(URL, {"username": "newbie", "role": "member"}, format="json")

    assert listed.status_code == 404
    assert listed.json() == NOT_FOUND
    assert created.status_code == 404
    assert created.json() == NOT_FOUND
    assert _membership_model().objects.count() == before
    assert not _membership_model().objects.filter(user=target).exists()


# --- adding ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_admin_adds_a_member_who_can_then_read_the_organization():
    org, (admin,) = _acme_with("admin")
    added = make_user(username="newbie")
    assert client_for(added).get("/api/orgs/acme/").status_code == 404

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "member"}, format="json"
    )

    assert response.status_code == 201
    created = _membership_model().objects.get(organization=org, user=added)
    assert created.role == "member"
    assert response.json() == {"id": created.pk, "username": "newbie", "role": "member"}
    assert client_for(added).get("/api/orgs/acme/").status_code == 200


@pytest.mark.django_db
def test_owner_adds_an_admin():
    org, (owner,) = _acme_with("owner")
    make_user(username="deputy")

    response = client_for(owner.user).post(
        URL, {"username": "deputy", "role": "admin"}, format="json"
    )

    assert response.status_code == 201
    assert response.json()["username"] == "deputy"
    assert response.json()["role"] == "admin"
    assert _membership_model().objects.get(pk=response.json()["id"]).role == "admin"


@pytest.mark.django_db
def test_add_writes_exactly_one_audit_row():
    audit_log = require("audit.models").AuditLog
    org, (admin,) = _acme_with("admin")
    make_user(username="newbie")
    rows_before = audit_log.objects.count()

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "member"}, format="json"
    )

    assert response.status_code == 201
    new_id = response.json()["id"]
    assert audit_log.objects.count() == rows_before + 1
    row = audit_log.objects.get(action="membership.created")
    assert row.organization_id == org.pk
    assert row.actor_id == admin.user.pk
    assert row.object_type == "membership"
    assert row.object_id == new_id
    assert row.from_state is None
    assert row.to_state == "member"
    assert row.data == {"id": new_id, "username": "newbie", "role": "member"}


@pytest.mark.django_db
def test_audit_membership_created_writes_the_row_from_the_read_serializer():
    services = require("tenancy.services")
    recorder = getattr(services, "audit_membership_created", None)
    assert callable(recorder), "Implement tenancy.services.audit_membership_created"
    org, (owner,) = _acme_with("owner")
    membership = make_membership(organization=org, role="viewer")

    row = recorder(membership, owner.user)

    assert row.action == "membership.created"
    assert row.actor_id == owner.user.pk
    assert row.object_id == membership.pk
    assert (row.from_state, row.to_state) == (None, "viewer")
    assert row.data == {
        "id": membership.pk,
        "username": membership.user.username,
        "role": "viewer",
    }


@pytest.mark.django_db
def test_write_lock_is_taken_before_the_create_re_reads():
    _acme_with("admin")
    admin = _membership_model().objects.get(role="admin").user
    make_user(username="newbie")
    client = client_for(admin)

    with CaptureQueriesContext(connection) as ctx:
        response = client.post(URL, {"username": "newbie", "role": "member"}, format="json")

    assert response.status_code == 201
    sqls = [q["sql"] for q in ctx.captured_queries]
    start = next(i for i, sql in enumerate(sqls) if sql.startswith("SAVEPOINT"))
    block = [
        sql for sql in sqls[start + 1 :] if not sql.startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
    ]
    assert block[0].startswith('UPDATE "tenancy_organization"'), block[:3]
    assert any(s.startswith("SELECT") and '"auth_user"' in s for s in block[1:]), block
    assert any(s.startswith("SELECT") and "tenancy_membership" in s for s in block[1:]), block


# --- refusals -------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["member", "admin"])
def test_unknown_username_gets_400_before_the_scope_check(role):
    org, (admin,) = _acme_with("admin")
    before = _membership_model().objects.count()
    rows_before = _audit_count()

    response = client_for(admin.user).post(URL, {"username": "nobody", "role": role}, format="json")

    assert response.status_code == 400
    assert response.json() == NO_USER
    assert _membership_model().objects.count() == before
    assert _audit_count() == rows_before


@pytest.mark.django_db
@pytest.mark.parametrize("existing_role", ["member", "viewer"])
def test_existing_members_username_gets_already_a_member(existing_role):
    org, (admin, existing) = _acme_with("admin", existing_role)
    rows_before = _audit_count()
    requested = "viewer" if existing_role == "member" else "member"

    response = client_for(admin.user).post(
        URL, {"username": existing.user.username, "role": requested}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == ALREADY
    assert _role(existing) == existing_role
    assert _membership_model().objects.filter(organization=org).count() == 2
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_invalid_role_choice():
    org, (admin,) = _acme_with("admin")
    make_user(username="newbie")
    before = _membership_model().objects.count()

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "boss"}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == {"role": ['"boss" is not a valid choice.']}
    assert _membership_model().objects.count() == before


@pytest.mark.django_db
@pytest.mark.parametrize("caller_role", ["member", "viewer"])
def test_member_and_viewer_cannot_add(caller_role):
    org, (caller,) = _acme_with(caller_role)
    target = make_user(username="newbie")
    rows_before = _audit_count()

    response = client_for(caller.user).post(
        URL, {"username": "newbie", "role": "viewer"}, format="json"
    )

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert not _membership_model().objects.filter(user=target).exists()
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_admin_cannot_add_an_admin():
    org, (admin,) = _acme_with("admin")
    target = make_user(username="newbie")
    rows_before = _audit_count()

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "admin"}, format="json"
    )

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert not _membership_model().objects.filter(user=target).exists()
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_admin_posting_an_existing_member_as_admin_gets_403_not_already_a_member():
    org, (admin, member) = _acme_with("admin", "member")
    rows_before = _audit_count()

    response = client_for(admin.user).post(
        URL, {"username": member.user.username, "role": "admin"}, format="json"
    )

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _role(member) == "member"
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_admin_posting_an_existing_admin_or_owner_gets_403_whatever_the_role():
    org, (admin, other_admin, owner) = _acme_with("admin", "admin", "owner")
    rows_before = _audit_count()
    client = client_for(admin.user)

    first = client.post(
        URL, {"username": other_admin.user.username, "role": "member"}, format="json"
    )
    second = client.post(URL, {"username": owner.user.username, "role": "viewer"}, format="json")

    for response in (first, second):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert _role(other_admin) == "admin"
    assert _role(owner) == "owner"
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_owner_posting_an_existing_admin_gets_already_a_member():
    org, (owner, admin) = _acme_with("owner", "admin")
    rows_before = _audit_count()

    response = client_for(owner.user).post(
        URL, {"username": admin.user.username, "role": "member"}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == ALREADY
    assert _role(admin) == "admin"
    assert _audit_count() == rows_before


# --- fresh read, lock conflict, rollback ----------------------------------------------------


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == "tenancy.create_membership":
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


@pytest.mark.django_db
def test_user_deleted_before_the_transaction_gets_no_user(monkeypatch):
    org, (admin,) = _acme_with("admin")
    target = make_user(username="newbie")
    before = _membership_model().objects.count()
    rows_before = _audit_count()
    calls = _install_hook(
        monkeypatch, lambda: get_user_model().objects.filter(pk=target.pk).delete()
    )

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "member"}, format="json"
    )

    assert calls == [
        ("tenancy.create_membership", {"organization_id": org.pk, "username": "newbie"})
    ]
    assert response.status_code == 400
    assert response.json() == NO_USER
    assert _membership_model().objects.count() == before
    assert _audit_count() == rows_before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change", "status", "body"),
    [
        ("demote", 403, FORBIDDEN),
        ("remove", 404, NOT_FOUND),
    ],
)
def test_callers_membership_is_rechecked_on_the_fresh_read(monkeypatch, change, status, body):
    org, (admin, _owner) = _acme_with("admin", "owner")
    target = make_user(username="newbie")
    rows_before = _audit_count()
    caller_rows = _membership_model().objects.filter(pk=admin.pk)
    if change == "demote":
        _install_hook(monkeypatch, lambda: caller_rows.update(role="member"))
    else:
        _install_hook(monkeypatch, lambda: caller_rows.delete())

    response = client_for(admin.user).post(
        URL, {"username": "newbie", "role": "member"}, format="json"
    )

    assert response.status_code == status
    assert response.json() == body
    assert not _membership_model().objects.filter(user=target).exists()
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org, (owner,) = _acme_with("owner")
    target = make_user(username="newbie")
    before = _membership_model().objects.count()
    rows_before = _audit_count()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    response = client_for(owner.user).post(
        URL, {"username": "newbie", "role": "member"}, format="json"
    )

    assert response.status_code == 409
    assert response.json() == LOCKED
    assert _membership_model().objects.count() == before
    assert not _membership_model().objects.filter(user=target).exists()
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_audit_failure_rolls_back_the_membership(monkeypatch):
    audit_services = require("audit.services")
    org, (admin,) = _acme_with("admin")
    target = make_user(username="newbie")
    before = _membership_model().objects.count()
    rows_before = _audit_count()
    # Fails only for this row so an unrelated record_event call would still be noticed.
    real = audit_services.record_event

    def failing(organization, actor, action, *args, **kwargs):
        if action == "membership.created":
            raise RuntimeError("audit store down")
        return real(organization, actor, action, *args, **kwargs)

    monkeypatch.setattr(audit_services, "record_event", failing)

    with pytest.raises(RuntimeError, match="audit store down"):
        client_for(admin.user).post(URL, {"username": "newbie", "role": "member"}, format="json")

    assert _membership_model().objects.count() == before
    assert not _membership_model().objects.filter(user=target).exists()
    assert _audit_count() == rows_before
