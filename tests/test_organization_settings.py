import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from rest_framework.test import APIClient

from tests.api import client_for
from tests.concurrency import run_scenario
from tests.factories import make_membership, make_org, make_user
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
LOCKED = {"detail": "The organization is being changed by another request. Try again."}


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


def _audit_log():
    return require("audit.models").AuditLog


def _settings_rows():
    return _audit_log().objects.filter(action="organization.updated")


def _acme(**kw):
    return make_org(name="Acme", slug="acme", **kw)


def _state(org):
    org.refresh_from_db()
    return (org.name, org.slug, org.payment_terms_days)


def test_owner_changes_settings():
    org = _acme()
    client = client_for(make_membership(organization=org, role="owner").user)

    response = client.patch(
        "/api/orgs/acme/", {"name": "Acme Ltd", "payment_terms_days": 14}, format="json"
    )

    expected = {"name": "Acme Ltd", "slug": "acme", "payment_terms_days": 14}
    assert response.status_code == 200
    assert response.json() == expected
    assert client.get("/api/orgs/acme/").json() == expected
    assert _state(org) == ("Acme Ltd", "acme", 14)


@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
def test_non_owner_patch_is_refused_and_changes_nothing(role):
    org = _acme()
    caller = make_membership(organization=org, role=role).user
    rows_before = _audit_log().objects.count()

    response = client_for(caller).patch(
        "/api/orgs/acme/", {"name": "Hijacked", "payment_terms_days": 14}, format="json"
    )

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _state(org) == ("Acme", "acme", 30)
    assert _audit_log().objects.count() == rows_before


def test_negative_payment_terms_are_refused():
    org = _acme()
    owner = make_membership(organization=org, role="owner").user

    response = client_for(owner).patch("/api/orgs/acme/", {"payment_terms_days": -1}, format="json")

    assert response.status_code == 400
    assert response.json() == {
        "payment_terms_days": ["Ensure this value is greater than or equal to 0."]
    }
    assert _state(org) == ("Acme", "acme", 30)
    assert not _settings_rows().exists()


def test_zero_payment_terms_are_allowed():
    org = _acme()
    owner = make_membership(organization=org, role="owner").user

    response = client_for(owner).patch("/api/orgs/acme/", {"payment_terms_days": 0}, format="json")

    assert response.status_code == 200
    assert response.json()["payment_terms_days"] == 0
    assert _state(org) == ("Acme", "acme", 0)


def test_payment_terms_above_100_years_are_refused():
    # A larger value can push `due_at` past the last date Python can hold, so finalizing
    # an invoice, creating a subscription and run_billing would fail with an overflow.
    org = _acme()
    owner = make_membership(organization=org, role="owner").user

    response = client_for(owner).patch(
        "/api/orgs/acme/", {"payment_terms_days": 36501}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == {
        "payment_terms_days": ["Ensure this value is less than or equal to 36500."]
    }
    assert _state(org) == ("Acme", "acme", 30)
    assert not _settings_rows().exists()


def test_payment_terms_of_100_years_are_allowed():
    org = _acme()
    owner = make_membership(organization=org, role="owner").user

    response = client_for(owner).patch(
        "/api/orgs/acme/", {"payment_terms_days": 36500}, format="json"
    )

    assert response.status_code == 200
    assert _state(org) == ("Acme", "acme", 36500)


def test_model_validation_refuses_payment_terms_above_100_years():
    # Django admin validates through the model field, so the same limit applies there.
    org = _acme()
    org.payment_terms_days = 36501

    with pytest.raises(ValidationError) as excinfo:
        org.full_clean()

    assert list(excinfo.value.message_dict) == ["payment_terms_days"]


def test_slug_in_body_is_ignored():
    org = _acme()
    client = client_for(make_membership(organization=org, role="owner").user)

    response = client.patch("/api/orgs/acme/", {"slug": "other", "name": "Acme 2"}, format="json")

    assert response.status_code == 200
    assert response.json()["slug"] == "acme"
    assert response.json()["name"] == "Acme 2"
    assert _state(org) == ("Acme 2", "acme", 30)
    other = client.get("/api/orgs/other/")
    assert other.status_code == 404
    assert other.json() == NOT_FOUND


def test_owner_delete_and_put_are_not_offered():
    org = _acme()
    client = client_for(make_membership(organization=org, role="owner").user)

    deleted = client.delete("/api/orgs/acme/")
    replaced = client.put(
        "/api/orgs/acme/",
        {"name": "Replaced", "slug": "acme", "payment_terms_days": 7},
        format="json",
    )

    assert deleted.status_code == 405
    assert deleted.json() == {"detail": 'Method "DELETE" not allowed.'}
    assert replaced.status_code == 405
    assert replaced.json() == {"detail": 'Method "PUT" not allowed.'}
    assert _state(org) == ("Acme", "acme", 30)


def test_non_owner_delete_and_put_get_403():
    org = _acme()
    admin = make_membership(organization=org, role="admin").user
    viewer = make_membership(organization=org, role="viewer").user

    deleted = client_for(admin).delete("/api/orgs/acme/")
    replaced = client_for(viewer).put(
        "/api/orgs/acme/",
        {"name": "Replaced", "slug": "acme", "payment_terms_days": 7},
        format="json",
    )

    assert deleted.status_code == 403
    assert deleted.json() == FORBIDDEN
    assert replaced.status_code == 403
    assert replaced.json() == FORBIDDEN
    assert type(org).objects.filter(pk=org.pk).exists()
    assert _state(org) == ("Acme", "acme", 30)


def test_settings_change_writes_one_audit_row():
    org = _acme()
    owner = make_membership(organization=org, role="owner").user

    response = client_for(owner).patch("/api/orgs/acme/", {"payment_terms_days": 14}, format="json")

    assert response.status_code == 200
    rows = list(_settings_rows())
    assert len(rows) == 1
    row = rows[0]
    assert row.organization_id == org.pk
    assert row.actor_id == owner.pk
    assert row.object_type == "organization"
    assert row.object_id == org.pk
    assert row.from_state is None
    assert row.to_state is None
    assert row.data["payment_terms_days"] == 14
    assert row.data == response.json()


def test_patch_with_the_stored_values_writes_no_row():
    org = _acme(payment_terms_days=30)
    client = client_for(make_membership(organization=org, role="owner").user)
    rows_before = _audit_log().objects.count()

    response = client.patch(
        "/api/orgs/acme/", {"name": "Acme", "payment_terms_days": 30}, format="json"
    )
    empty = client.patch("/api/orgs/acme/", {}, format="json")

    assert response.status_code == 200
    assert response.json() == {"name": "Acme", "slug": "acme", "payment_terms_days": 30}
    assert empty.status_code == 200
    assert _audit_log().objects.count() == rows_before


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == "tenancy.update_settings":
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def test_callers_role_is_rechecked_on_the_fresh_read(monkeypatch):
    org = _acme()
    owner = make_membership(organization=org, role="owner")
    rows_before = _audit_log().objects.count()
    calls = _install_hook(
        monkeypatch,
        lambda: type(owner).objects.filter(pk=owner.pk).update(role="admin"),
    )

    response = client_for(owner.user).patch(
        "/api/orgs/acme/", {"name": "Acme Ltd", "payment_terms_days": 14}, format="json"
    )

    assert [point for point, _ in calls] == ["tenancy.update_settings"]
    assert calls[0][1].get("organization_id") == org.pk
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _state(org) == ("Acme", "acme", 30)
    assert _audit_log().objects.count() == rows_before


def test_caller_removed_before_the_transaction_gets_404(monkeypatch):
    org = _acme()
    owner = make_membership(organization=org, role="owner")
    make_membership(organization=org, role="owner")
    rows_before = _audit_log().objects.count()
    _install_hook(monkeypatch, lambda: type(owner).objects.filter(pk=owner.pk).delete())

    response = client_for(owner.user).patch(
        "/api/orgs/acme/", {"payment_terms_days": 14}, format="json"
    )

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert _state(org) == ("Acme", "acme", 30)
    assert _audit_log().objects.count() == rows_before


def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org = _acme()
    owner = make_membership(organization=org, role="owner").user
    rows_before = _audit_log().objects.count()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    response = client_for(owner).patch(
        "/api/orgs/acme/", {"name": "Acme Ltd", "payment_terms_days": 14}, format="json"
    )

    assert response.status_code == 409
    assert response.json() == LOCKED
    assert _state(org) == ("Acme", "acme", 30)
    assert _audit_log().objects.count() == rows_before


def test_write_lock_is_taken_before_the_re_read():
    org = _acme()
    owner = make_membership(organization=org, role="owner").user
    client = client_for(owner)

    with CaptureQueriesContext(connection) as ctx:
        response = client.patch("/api/orgs/acme/", {"payment_terms_days": 14}, format="json")

    assert response.status_code == 200
    sqls = [q["sql"] for q in ctx.captured_queries]
    start = next(i for i, sql in enumerate(sqls) if sql.startswith("SAVEPOINT"))
    block = [
        sql for sql in sqls[start + 1 :] if not sql.startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
    ]
    assert block[0].startswith('UPDATE "tenancy_organization"'), block[:3]
    membership_reads = [
        i for i, sql in enumerate(block) if sql.startswith("SELECT") and "tenancy_membership" in sql
    ]
    assert membership_reads, "the caller's membership is re-read inside the transaction"


def test_two_identical_settings_changes_at_the_same_time(tmp_path):
    result = run_scenario("tenancy.identical_settings_patch", tmp_path)

    assert result["db_name"] == str(tmp_path / "db.sqlite3")
    statuses = [r["status"] for r in result["responses"]]
    assert 500 not in statuses, result["responses"]
    assert statuses == [200, 200], result["responses"]
    assert [r["body"]["payment_terms_days"] for r in result["responses"]] == [14, 14]
    assert result["new_audit_rows"] == 1
    assert result["payment_terms_days"] == 14
