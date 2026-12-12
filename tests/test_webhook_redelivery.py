"""Redeliver: a failed delivery goes back to pending, checked on a fresh read taken after
SQLite's write lock, with its audit row in the same transaction."""

from datetime import UTC, datetime, timedelta

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import make_membership, make_org, make_webhook_delivery, make_webhook_endpoint
from tests.sql import block_statements
from tests.support import require

T = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 3, 2, 9, 30, tzinfo=UTC)
EARLIER = datetime(2026, 2, 27, 8, 0, tzinfo=UTC)
HOOK_POINT = "webhooks.redeliver"
FIELDS = ("status", "attempts", "next_attempt_at", "last_error")
READ_FIELDS = {
    "id",
    "endpoint",
    "event_type",
    "payload",
    "status",
    "attempts",
    "next_attempt_at",
    "last_error",
}
NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
ONLY_FAILED = {"detail": "Only failed deliveries can be redelivered."}
LOCKED = {"detail": "The delivery is being changed by another request. Try again."}


def _delivery_model():
    return require("webhooks.models").WebhookDelivery


def _audit_model():
    return require("audit.models").AuditLog


def _url(delivery, slug="acme"):
    return f"/api/orgs/{slug}/webhook-deliveries/{delivery.pk}/redeliver/"


def _fields(delivery):
    return _delivery_model().objects.filter(pk=delivery.pk).values(*FIELDS).get()


def _redelivered_rows(delivery):
    return _audit_model().objects.filter(
        action="webhook_delivery.redelivered", object_type="webhookdelivery", object_id=delivery.pk
    )


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def endpoint(acme):
    return make_webhook_endpoint(organization=acme)


def _delivery(endpoint, status="failed", **kw):
    defaults = {
        "failed": {"attempts": 5, "last_error": "timeout 5", "next_attempt_at": EARLIER},
        "pending": {"attempts": 2, "last_error": "timeout 2", "next_attempt_at": EARLIER},
        "succeeded": {"attempts": 3, "last_error": "timeout 2", "next_attempt_at": None},
    }[status]
    return make_webhook_delivery(endpoint=endpoint, status=status, **{**defaults, **kw})


@pytest.fixture
def failed(endpoint):
    return _delivery(endpoint, "failed")


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin")


@pytest.fixture
def owner(acme):
    return make_membership(organization=acme, role="owner")


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    seen = []

    def hook(point, **context):
        seen.append(point)
        if point == HOOK_POINT:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return seen


# --- messages and service ------------------------------------------------------------------


def test_messages_are_defined():
    messages = require("webhooks.messages")

    assert getattr(messages, "ONLY_FAILED_REDELIVER", None) == (
        "Only failed deliveries can be redelivered."
    )
    assert getattr(messages, "DELIVERY_LOCKED", None) == (
        "The delivery is being changed by another request. Try again."
    )


@pytest.mark.django_db
def test_service_checks_the_fresh_row_not_the_stale_instance(endpoint, admin):
    services = require("webhooks.services")
    assert callable(getattr(services, "redeliver", None)), "Implement webhooks.services.redeliver"
    conflict = require("tenancy.exceptions").Conflict
    stale = _delivery(endpoint, "failed")
    _delivery_model().objects.filter(pk=stale.pk).update(status="pending", attempts=0)
    before = _fields(stale)
    audit_before = _audit_model().objects.count()

    with pytest.raises(conflict) as raised:
        services.redeliver(delivery=stale, actor=admin.user)

    assert str(raised.value.detail) == ONLY_FAILED["detail"]
    assert _fields(stale) == before
    assert _audit_model().objects.count() == audit_before


# --- success ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_failed_delivery_becomes_pending_again(monkeypatch, failed, admin):
    freeze(monkeypatch, T)

    response = client_for(admin.user).post(_url(failed))

    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == READ_FIELDS
    assert body["id"] == failed.pk
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["last_error"] == ""
    assert _fields(failed) == {
        "status": "pending",
        "attempts": 0,
        "last_error": "",
        "next_attempt_at": T,
    }


@pytest.mark.django_db
def test_redelivered_delivery_accepts_attempts_again(monkeypatch, failed, admin):
    services = require("webhooks.services")
    freeze(monkeypatch, T)
    assert client_for(admin.user).post(_url(failed)).status_code == 200
    freeze(monkeypatch, T2)

    services.record_attempt(_delivery_model().objects.get(pk=failed.pk), ok=False, error="x")

    assert _fields(failed) == {
        "status": "pending",
        "attempts": 1,
        "last_error": "x",
        "next_attempt_at": T2 + timedelta(minutes=1),
    }


@pytest.mark.django_db
def test_redelivery_is_audited(failed, owner):
    deliveries_before = _delivery_model().objects.count()

    response = client_for(owner.user).post(_url(failed))

    assert response.status_code == 200, response.content
    (row,) = _redelivered_rows(failed)
    assert row.actor_id == owner.user.pk
    assert row.organization_id == failed.endpoint.organization_id
    assert row.from_state == "failed"
    assert row.to_state == "pending"
    assert row.data["id"] == failed.pk
    assert row.data["status"] == "pending"
    assert _delivery_model().objects.count() == deliveries_before


# --- refusals --------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(("status", "role"), [("pending", "admin"), ("succeeded", "owner")])
def test_only_failed_deliveries_can_be_redelivered(acme, endpoint, status, role):
    delivery = _delivery(endpoint, status)
    before = _fields(delivery)
    audit_before = _audit_model().objects.count()

    response = client_for(make_membership(organization=acme, role=role).user).post(_url(delivery))

    assert response.status_code == 409, response.content
    assert response.json() == ONLY_FAILED
    assert _fields(delivery) == before
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_refused_changes_write_no_audit_row(endpoint, admin):
    services = require("webhooks.services")
    pending = _delivery(endpoint, "pending")
    succeeded = _delivery(endpoint, "succeeded")
    audit_before = _audit_model().objects.count()

    response = client_for(admin.user).post(_url(pending))
    with pytest.raises(services.DeliveryNotPending):
        services.record_attempt(succeeded, ok=True)

    assert response.status_code == 409, response.content
    assert response.json() == ONLY_FAILED
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["member", "viewer"])
def test_members_and_viewers_are_refused(acme, failed, role):
    before = _fields(failed)

    response = client_for(make_membership(organization=acme, role=role).user).post(_url(failed))

    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _fields(failed) == before


@pytest.mark.django_db
def test_foreign_delivery_id_gets_404(failed):
    beta = make_org(name="Beta", slug="beta")
    before = _fields(failed)

    response = client_for(make_membership(organization=beta, role="admin").user).post(
        _url(failed, slug="beta")
    )

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _fields(failed) == before
    assert not _redelivered_rows(failed).exists()


# --- lock order and races --------------------------------------------------------------------


@pytest.mark.django_db
def test_write_lock_is_taken_before_the_checks(failed, admin):
    client = client_for(admin.user)

    with CaptureQueriesContext(connection) as ctx:
        response = client.post(_url(failed))

    assert response.status_code == 200, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "webhooks_webhookdelivery"'), block[:3]
    for table in ("tenancy_membership", "webhooks_webhookdelivery"):
        selects = [
            i for i, sql in enumerate(block) if sql.startswith("SELECT") and f'"{table}"' in sql
        ]
        assert selects, (table, block)
        assert min(selects) > 0, (table, block)


@pytest.mark.django_db
def test_caller_demoted_before_the_transaction_gets_403(monkeypatch, failed, admin):
    membership_model = require("tenancy.models").Membership
    before = _fields(failed)
    audit_before = _audit_model().objects.count()
    seen = _install_hook(
        monkeypatch,
        lambda: membership_model.objects.filter(pk=admin.pk).update(role="member"),
    )

    response = client_for(admin.user).post(_url(failed))

    assert HOOK_POINT in seen
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _fields(failed) == before
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_caller_removed_before_the_transaction_gets_404(monkeypatch, failed, admin):
    membership_model = require("tenancy.models").Membership
    before = _fields(failed)
    audit_before = _audit_model().objects.count()
    seen = _install_hook(monkeypatch, lambda: membership_model.objects.filter(pk=admin.pk).delete())

    response = client_for(admin.user).post(_url(failed))

    assert HOOK_POINT in seen
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _fields(failed) == before
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_delivery_removed_before_the_transaction_gets_404(monkeypatch, failed, admin):
    audit_before = _audit_model().objects.count()
    seen = _install_hook(
        monkeypatch, lambda: _delivery_model().objects.filter(pk=failed.pk).delete()
    )

    response = client_for(admin.user).post(_url(failed))

    assert HOOK_POINT in seen
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_write_lock_not_taken_in_time_gets_409(monkeypatch, failed, admin):
    locking = require("tenancy.locking")
    delivery_model = _delivery_model()
    real_lock_row = locking.lock_row

    def lock_row(model, pk):
        if model is delivery_model:
            raise OperationalError("database is locked")
        return real_lock_row(model, pk)

    monkeypatch.setattr(locking, "lock_row", lock_row)
    before = _fields(failed)
    audit_before = _audit_model().objects.count()

    response = client_for(admin.user).post(_url(failed))

    assert response.status_code == 409, response.content
    assert response.json() == LOCKED
    assert _fields(failed) == before
    assert _audit_model().objects.count() == audit_before


def test_two_redelivers_at_the_same_time(tmp_path):
    result = run_scenario("webhooks.concurrent_redelivers", tmp_path)

    assert sorted(result["statuses"]) == [200, 409], result
    assert 500 not in result["statuses"]
    loser = result["bodies"][result["statuses"].index(409)]
    assert loser == ONLY_FAILED
    winner = result["bodies"][result["statuses"].index(200)]
    assert winner["status"] == "pending" and winner["attempts"] == 0
    assert result["status"] == "pending"
    assert result["attempts"] == 0
    assert result["redelivered_rows"] == 1
