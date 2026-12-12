import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.concurrency import run_scenario
from tests.factories import make_membership, make_org, make_user
from tests.sql import block_statements
from tests.support import require

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
LAST_OWNER = {"detail": "The organization must keep at least one owner."}
LOCKED = {"detail": "The organization is being changed by another request. Try again."}
PUT_NOT_ALLOWED = {"detail": 'Method "PUT" not allowed.'}
URL = "/api/orgs/acme/memberships/"


def _membership_model():
    return require("tenancy.models").Membership


def _audit_model():
    return require("audit.models").AuditLog


def _audit_count():
    return _audit_model().objects.count()


def _acme_with(*roles):
    org = make_org(name="Acme", slug="acme")
    return org, [make_membership(organization=org, role=role) for role in roles]


def _url(membership):
    return f"{URL}{membership.pk}/"


def _role(membership):
    return _membership_model().objects.get(pk=membership.pk).role


def _roles(org):
    return dict(_membership_model().objects.filter(organization=org).values_list("pk", "role"))


def _listed(client):
    response = client.get(URL)
    assert response.status_code == 200
    return {r["id"]: r["role"] for r in response.json()["results"]}


def _body(membership, role=None):
    return {"id": membership.pk, "username": membership.user.username, "role": role}


# --- admin scope ----------------------------------------------------------------------------


@pytest.mark.django_db
def test_admin_changes_a_viewer_to_member():
    org, (admin, viewer) = _acme_with("admin", "viewer")

    response = client_for(admin.user).patch(_url(viewer), {"role": "member"}, format="json")

    assert response.status_code == 200
    assert response.json() == _body(viewer, "member")
    assert _role(viewer) == "member"


@pytest.mark.django_db
def test_admin_removes_a_viewer():
    org, (admin, viewer) = _acme_with("admin", "viewer")
    client = client_for(admin.user)

    response = client.delete(_url(viewer))

    assert response.status_code == 204
    assert not _membership_model().objects.filter(pk=viewer.pk).exists()
    assert viewer.pk not in _listed(client)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "target", "payload"),
    [
        ("patch", "member", {"role": "admin"}),
        ("patch", "other_admin", {"role": "member"}),
        ("delete", "other_admin", None),
        ("patch", "self", {"role": "owner"}),
        ("patch", "self", {"role": "admin"}),
        ("patch", "other_admin", {}),
        ("patch", "owner", {"role": "owner"}),
        ("delete", "owner", None),
    ],
)
def test_admin_is_refused_outside_members_and_viewers(method, target, payload):
    org, (admin, other_admin, owner, member) = _acme_with("admin", "admin", "owner", "member")
    targets = {"self": admin, "other_admin": other_admin, "owner": owner, "member": member}
    roles_before = _roles(org)
    rows_before = _audit_count()
    client = client_for(admin.user)

    if method == "patch":
        response = client.patch(_url(targets[target]), payload, format="json")
    else:
        response = client.delete(_url(targets[target]))

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _roles(org) == roles_before
    assert _audit_count() == rows_before


# --- members and viewers --------------------------------------------------------------------


@pytest.mark.django_db
def test_member_cannot_remove_a_viewer():
    org, (owner, member, viewer) = _acme_with("owner", "member", "viewer")
    rows_before = _audit_count()

    response = client_for(member.user).delete(_url(viewer))

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _listed(client_for(owner.user))[viewer.pk] == "viewer"
    assert _audit_count() == rows_before


@pytest.mark.django_db
@pytest.mark.parametrize("caller_role", ["viewer", "member"])
def test_viewer_and_member_cannot_change_their_own_role(caller_role):
    org, (owner, caller) = _acme_with("owner", caller_role)
    rows_before = _audit_count()

    response = client_for(caller.user).patch(_url(caller), {"role": "owner"}, format="json")

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _role(caller) == caller_role
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_viewer_leaves_and_then_cannot_read_the_organization():
    org, (owner, viewer) = _acme_with("owner", "viewer")
    client = client_for(viewer.user)

    response = client.delete(_url(viewer))

    assert response.status_code == 204
    assert not _membership_model().objects.filter(pk=viewer.pk).exists()
    after = client.get("/api/orgs/acme/")
    assert after.status_code == 404
    assert after.json() == NOT_FOUND


# --- owners and the last-owner rule ---------------------------------------------------------


@pytest.mark.django_db
def test_owner_promotes_an_admin_to_owner():
    org, (owner, admin) = _acme_with("owner", "admin")
    client = client_for(owner.user)

    response = client.patch(_url(admin), {"role": "owner"}, format="json")

    assert response.status_code == 200
    assert response.json() == _body(admin, "owner")
    assert sorted(_listed(client).values()) == ["owner", "owner"]


@pytest.mark.django_db
def test_owner_demotes_themselves_when_another_owner_exists():
    org, (owner, _other) = _acme_with("owner", "owner")

    response = client_for(owner.user).patch(_url(owner), {"role": "admin"}, format="json")

    assert response.status_code == 200
    assert response.json() == _body(owner, "admin")
    assert _role(owner) == "admin"


@pytest.mark.django_db
def test_owner_removes_the_other_owner():
    org, (owner, other) = _acme_with("owner", "owner")
    client = client_for(owner.user)

    response = client.delete(_url(other))

    assert response.status_code == 204
    assert _listed(client) == {owner.pk: "owner"}


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "payload"), [("delete", None), ("patch", {"role": "admin"})])
def test_last_owner_cannot_leave_or_demote_themselves(method, payload):
    org, (owner, member) = _acme_with("owner", "member")
    rows_before = _audit_count()
    client = client_for(owner.user)

    if method == "patch":
        response = client.patch(_url(owner), payload, format="json")
    else:
        response = client.delete(_url(owner))

    assert response.status_code == 400
    assert response.json() == LAST_OWNER
    assert _listed(client)[owner.pk] == "owner"
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_last_owners_patch_without_a_role_change_is_not_a_last_owner_refusal():
    org, (owner,) = _acme_with("owner")
    rows_before = _audit_count()

    response = client_for(owner.user).patch(_url(owner), {"role": "owner"}, format="json")

    assert response.status_code == 200
    assert response.json() == _body(owner, "owner")
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_organization_without_an_owner_allows_changes_that_keep_the_owner_count():
    org, (admin,) = _acme_with("admin")
    make_user(username="helper")
    client = client_for(admin.user)

    added = client.post(URL, {"username": "helper", "role": "viewer"}, format="json")
    assert added.status_code == 201
    removed = client.delete(f"{URL}{added.json()['id']}/")
    left = client.delete(_url(admin))

    assert (removed.status_code, left.status_code) == (204, 204)
    assert not _membership_model().objects.filter(organization=org).exists()


# --- username, PUT, validation, unknown ids -------------------------------------------------


@pytest.mark.django_db
def test_username_in_patch_is_ignored():
    org, (owner, member) = _acme_with("owner", "member")
    make_user(username="someone-else")

    response = client_for(owner.user).patch(
        _url(member), {"username": "someone-else", "role": "viewer"}, format="json"
    )

    assert response.status_code == 200
    assert response.json() == _body(member, "viewer")
    stored = _membership_model().objects.get(pk=member.pk)
    assert (stored.user_id, stored.role) == (member.user_id, "viewer")


@pytest.mark.django_db
def test_put_on_a_membership_is_not_offered():
    org, (owner, member, viewer) = _acme_with("owner", "member", "viewer")
    rows_before = _audit_count()

    owner_put = client_for(owner.user).put(
        _url(member), {"username": member.user.username, "role": "viewer"}, format="json"
    )
    viewer_put = client_for(viewer.user).put(
        _url(viewer), {"username": viewer.user.username, "role": "owner"}, format="json"
    )

    for response in (owner_put, viewer_put):
        assert response.status_code == 405
        assert response.json() == PUT_NOT_ALLOWED
    assert _role(member) == "member"
    assert _role(viewer) == "viewer"
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_invalid_role_in_patch():
    org, (owner, member) = _acme_with("owner", "member")

    response = client_for(owner.user).patch(_url(member), {"role": "boss"}, format="json")

    assert response.status_code == 400
    assert response.json() == {"role": ['"boss" is not a valid choice.']}
    assert _role(member) == "member"


@pytest.mark.django_db
def test_unknown_or_foreign_membership_id_gets_404_on_patch_and_delete():
    org, (owner,) = _acme_with("owner")
    foreign = make_membership(organization=make_org(slug="beta"), role="viewer")
    unknown_id = _membership_model().objects.order_by("-pk").first().pk + 100
    client = client_for(owner.user)

    responses = [
        client.patch(f"{URL}{unknown_id}/", {"role": "member"}, format="json"),
        client.delete(f"{URL}{unknown_id}/"),
        client.patch(_url(foreign), {"role": "member"}, format="json"),
        client.delete(_url(foreign)),
    ]

    for response in responses:
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
    assert _role(foreign) == "viewer"


# --- audit rows -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_role_change_writes_one_row():
    org, (owner, viewer) = _acme_with("owner", "viewer")
    rows_before = _audit_count()

    response = client_for(owner.user).patch(_url(viewer), {"role": "member"}, format="json")

    assert response.status_code == 200
    assert _audit_count() == rows_before + 1
    row = _audit_model().objects.get(action="membership.updated")
    assert row.organization_id == org.pk
    assert row.actor_id == owner.user.pk
    assert (row.object_type, row.object_id) == ("membership", viewer.pk)
    assert (row.from_state, row.to_state) == ("viewer", "member")
    assert row.data == response.json()


@pytest.mark.django_db
def test_removal_writes_one_row_with_the_state_before_the_delete():
    org, (admin, viewer) = _acme_with("admin", "viewer")
    client = client_for(admin.user)
    captured = client.get(_url(viewer)).json()
    rows_before = _audit_count()

    response = client.delete(_url(viewer))

    assert response.status_code == 204
    assert _audit_count() == rows_before + 1
    row = _audit_model().objects.get(action="membership.deleted")
    assert row.organization_id == org.pk
    assert row.actor_id == admin.user.pk
    assert (row.object_type, row.object_id) == ("membership", viewer.pk)
    assert (row.from_state, row.to_state) == ("viewer", None)
    assert row.data == captured
    assert captured["id"] == viewer.pk


@pytest.mark.django_db
def test_patch_that_leaves_the_role_unchanged_writes_no_row():
    org, (owner, viewer) = _acme_with("owner", "viewer")
    make_user(username="someone-else")
    rows_before = _audit_count()
    client = client_for(owner.user)

    same_role = client.patch(_url(viewer), {"role": "viewer"}, format="json")
    username_only = client.patch(_url(viewer), {"username": "someone-else"}, format="json")

    for response in (same_role, username_only):
        assert response.status_code == 200
        assert response.json() == _body(viewer, "viewer")
    assert _audit_count() == rows_before


def _recorder(name):
    services = require("tenancy.services")
    fn = getattr(services, name, None)
    assert callable(fn), f"Implement tenancy.services.{name}"
    return fn


@pytest.mark.django_db
def test_audit_membership_updated_records_old_and_new_role():
    recorder = _recorder("audit_membership_updated")
    org, (owner, viewer) = _acme_with("owner", "viewer")
    viewer.role = "member"
    viewer.save(update_fields=["role"])

    row = recorder(viewer, owner.user, old_role="viewer")

    assert row.action == "membership.updated"
    assert row.actor_id == owner.user.pk
    assert row.object_id == viewer.pk
    assert (row.from_state, row.to_state) == ("viewer", "member")
    assert row.data == _body(viewer, "member")


@pytest.mark.django_db
def test_audit_membership_deleted_deletes_and_keeps_the_pre_delete_snapshot():
    recorder = _recorder("audit_membership_deleted")
    org, (owner, viewer) = _acme_with("owner", "viewer")
    pk, expected = viewer.pk, _body(viewer, "viewer")

    row = recorder(viewer, owner.user)

    assert not _membership_model().objects.filter(pk=pk).exists()
    assert row.action == "membership.deleted"
    assert row.organization_id == org.pk
    assert (row.object_type, row.object_id) == ("membership", pk)
    assert (row.from_state, row.to_state) == ("viewer", None)
    assert row.data == expected


# --- lock order -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_write_lock_is_taken_before_the_patch_re_reads():
    org, (owner, member) = _acme_with("owner", "member")
    client = client_for(owner.user)

    with CaptureQueriesContext(connection) as ctx:
        response = client.patch(_url(member), {"role": "viewer"}, format="json")

    assert response.status_code == 200
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "tenancy_organization"'), block[:3]
    # block[0] is the lock, so every membership read below comes after it.
    assert any(sql.startswith("SELECT") and '"tenancy_membership"' in sql for sql in block[1:]), (
        block
    )
    assert any(sql.startswith('UPDATE "tenancy_membership"') for sql in block), block


# --- fresh read through the hook seam -------------------------------------------------------


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append((name, context))
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


@pytest.mark.django_db
def test_callers_role_is_rechecked_on_the_fresh_read(monkeypatch):
    org, (owner, member) = _acme_with("owner", "member")
    rows_before = _audit_count()
    calls = _install_hook(
        monkeypatch,
        "tenancy.update_membership",
        lambda: _membership_model().objects.filter(pk=owner.pk).update(role="viewer"),
    )

    response = client_for(owner.user).patch(_url(member), {"role": "admin"}, format="json")

    assert calls == [
        ("tenancy.update_membership", {"organization_id": org.pk, "membership_id": member.pk})
    ]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _role(member) == "member"
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_target_removed_before_the_patch_gets_404(monkeypatch):
    org, (admin, viewer) = _acme_with("admin", "viewer")
    rows_before = _audit_count()
    _install_hook(
        monkeypatch,
        "tenancy.update_membership",
        lambda: _membership_model().objects.filter(pk=viewer.pk).delete(),
    )

    response = client_for(admin.user).patch(_url(viewer), {"role": "member"}, format="json")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert not _membership_model().objects.filter(user=viewer.user).exists()
    assert _audit_count() == rows_before


@pytest.mark.django_db
def test_target_promoted_before_the_delete_gets_403(monkeypatch):
    org, (admin, member) = _acme_with("admin", "member")
    rows_before = _audit_count()
    calls = _install_hook(
        monkeypatch,
        "tenancy.delete_membership",
        lambda: _membership_model().objects.filter(pk=member.pk).update(role="admin"),
    )

    response = client_for(admin.user).delete(_url(member))

    assert calls == [
        ("tenancy.delete_membership", {"organization_id": org.pk, "membership_id": member.pk})
    ]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _role(member) == "admin"
    assert _audit_count() == rows_before


# --- lock conflict --------------------------------------------------------------------------


@pytest.mark.django_db
def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org, (owner, member) = _acme_with("owner", "member")
    roles_before = _roles(org)
    rows_before = _audit_count()
    client = client_for(owner.user)

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    patched = client.patch(_url(member), {"role": "viewer"}, format="json")
    deleted = client.delete(_url(member))

    for response in (patched, deleted):
        assert response.status_code == 409
        assert response.json() == LOCKED
    assert _roles(org) == roles_before
    assert _audit_count() == rows_before


# --- concurrency (file database) ------------------------------------------------------------


def _race(name, tmp_path):
    result = run_scenario(f"tenancy.{name}", tmp_path)
    assert result["db_name"] == str(tmp_path / "db.sqlite3")
    statuses = [r["status"] for r in result["responses"]]
    assert 500 not in statuses, result["responses"]
    return result, sorted(result["responses"], key=lambda r: r["status"])


@pytest.mark.parametrize(
    ("scenario", "winner", "loser", "loser_body", "action"),
    [
        ("owners_demote_themselves", 200, 400, LAST_OWNER, "membership.updated"),
        ("owners_remove_each_other", 204, 404, NOT_FOUND, "membership.deleted"),
        ("owners_demote_each_other", 200, 403, FORBIDDEN, "membership.updated"),
    ],
)
def test_two_owners_reducing_the_owner_count_at_once(
    tmp_path, scenario, winner, loser, loser_body, action
):
    result, (first, second) = _race(scenario, tmp_path)

    assert (first["status"], second["status"]) == (winner, loser), result["responses"]
    assert second["body"] == loser_body
    assert result["owner_count"] == 1
    new_rows = result["new_rows"]
    assert len(new_rows[action]) == 1, new_rows
    assert sum(len(rows) for rows in new_rows.values()) == 1, new_rows


def test_two_identical_role_changes_at_once(tmp_path):
    result, responses = _race("identical_role_change", tmp_path)

    assert [r["status"] for r in responses] == [200, 200], result["responses"]
    assert [r["body"]["role"] for r in responses] == ["member", "member"]
    assert result["role"] == "member"
    assert result["new_rows"]["membership.updated"] == [
        {"object_id": result["viewer_id"], "from_state": "viewer", "to_state": "member"}
    ]
    assert result["new_rows"]["membership.deleted"] == []
