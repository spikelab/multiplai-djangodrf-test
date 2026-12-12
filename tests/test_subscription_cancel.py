"""Cancel of a subscription, at period end or at once: fresh-read checks, audit and races."""

from datetime import UTC, datetime, timedelta

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import (
    make_customer,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
)
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)
# The clock moves here before each request, so any write would change `updated_at`.
LATER = datetime(2027, 1, 20, 12, 0, tzinfo=UTC)
LIST = "/api/orgs/acme/subscriptions/"
HOOK_POINT = "subscriptions.cancel_subscription"
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
NOT_FOUND = {"detail": "Not found."}
LOCKED = {"detail": "The subscription is being changed by another request. Try again."}
ALREADY_CANCELED = {"detail": "Subscription is already canceled."}
ALREADY_SCHEDULED = {"detail": "Subscription is already scheduled to cancel at period end."}
READ_FIELDS = (
    "id", "organization", "customer", "price", "status", "current_period_start",
    "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at",
    "updated_at",
)  # fmt: skip
STATE_FIELDS = (
    "price_id", "status", "cancel_at_period_end", "current_period_start", "current_period_end",
    "customer_id", "billing_anchor_day", "updated_at",
)  # fmt: skip
INVOICE_FIELDS = (
    "pk", "status", "number", "subtotal", "discount", "tax", "total", "amount_paid",
    "amount_credited", "amount_refunded", "issued_at", "due_at", "period_start", "period_end",
)  # fmt: skip


def _subscription_model():
    return require("subscriptions.models").Subscription


def _audit():
    return require("audit.models").AuditLog


def _invoice_model():
    return require("invoicing.models").Invoice


def _cancel_url(pk):
    return f"{LIST}{pk}/cancel/"


def _cancel(client, sub, body=None):
    if body is None:
        return client.post(_cancel_url(sub.pk))
    return client.post(_cancel_url(sub.pk), body, format="json")


def _state(sub):
    return _subscription_model().objects.filter(pk=sub.pk).values(*STATE_FIELDS).get()


def _rows(sub, action):
    return _audit().objects.filter(action=action, object_type="subscription", object_id=sub.pk)


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == HOOK_POINT:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def _later(monkeypatch):
    freeze(monkeypatch, LATER)


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, NOW)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def customer(acme):
    return make_customer(organization=acme)


@pytest.fixture
def price(acme):
    return make_price(
        make_product(organization=acme, name="Pro plan"),
        type="recurring",
        interval="month",
        interval_count=1,
        currency="USD",
        unit_amount=1000,
    )


@pytest.fixture
def sub(acme, customer, price):
    return make_subscription(acme, customer, price)


@pytest.fixture
def owner(acme):
    return make_membership(organization=acme, role="owner").user


@pytest.fixture
def owner_client(owner):
    return client_for(owner)


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin").user


@pytest.fixture
def admin_client(admin):
    return client_for(admin)


# --- messages ----------------------------------------------------------------------------------


def test_already_scheduled_message():
    messages = require("subscriptions.messages")

    assert messages.ALREADY_SCHEDULED == (
        "Subscription is already scheduled to cancel at period end."
    )


# --- successful cancels ------------------------------------------------------------------------


def test_empty_body_schedules_the_cancel_at_period_end_and_is_audited(
    monkeypatch, acme, sub, owner, owner_client
):
    before = _state(sub)
    _later(monkeypatch)

    response = _cancel(owner_client, sub)

    assert response.status_code == 200, response.content
    body = response.json()
    assert tuple(body) == READ_FIELDS
    assert body["id"] == sub.pk
    assert body["status"] == "active"
    assert body["cancel_at_period_end"] is True
    after = _state(sub)
    assert (after["status"], after["cancel_at_period_end"]) == ("active", True)
    assert after["updated_at"] == LATER
    for field in ("price_id", "current_period_start", "current_period_end", "billing_anchor_day"):
        assert after[field] == before[field], field
    rows = list(_rows(sub, "subscription.cancel_scheduled"))
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == owner.pk
    assert row.organization_id == acme.pk
    assert (row.from_state, row.to_state) == ("active", "active")
    assert row.data["cancel_at_period_end"] is True
    assert row.data["id"] == sub.pk
    assert not _rows(sub, "subscription.canceled").exists()


def test_immediate_cancel_leaves_the_current_invoice_alone_and_is_audited(
    monkeypatch, acme, customer, price, owner, owner_client
):
    created = owner_client.post(LIST, {"customer": customer.pk, "price": price.pk}, format="json")
    assert created.status_code == 201, created.content
    sub = _subscription_model().objects.get(pk=created.json()["id"])
    invoices_before = list(_invoice_model().objects.order_by("pk").values_list(*INVOICE_FIELDS))
    assert len(invoices_before) == 1
    assert invoices_before[0][1] == "open"
    before = _state(sub)
    _later(monkeypatch)

    response = _cancel(owner_client, sub, {"at_period_end": False})

    assert response.status_code == 200, response.content
    body = response.json()
    assert tuple(body) == READ_FIELDS
    assert body["status"] == "canceled"
    assert body["cancel_at_period_end"] is False
    after = _state(sub)
    assert (after["status"], after["cancel_at_period_end"]) == ("canceled", False)
    for field in ("price_id", "current_period_start", "current_period_end", "billing_anchor_day"):
        assert after[field] == before[field], field
    assert (
        list(_invoice_model().objects.order_by("pk").values_list(*INVOICE_FIELDS))
        == invoices_before
    )
    rows = list(_rows(sub, "subscription.canceled"))
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == owner.pk
    assert row.organization_id == acme.pk
    assert (row.from_state, row.to_state) == ("active", "canceled")
    assert row.data["status"] == "canceled"
    assert not _rows(sub, "subscription.cancel_scheduled").exists()


def test_immediate_cancel_of_a_scheduled_subscription_is_allowed(
    monkeypatch, acme, customer, price, admin, admin_client
):
    sub = make_subscription(acme, customer, price, cancel_at_period_end=True)
    _later(monkeypatch)

    response = _cancel(admin_client, sub, {"at_period_end": False})

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "canceled"
    assert _state(sub)["status"] == "canceled"
    rows = list(_rows(sub, "subscription.canceled"))
    assert len(rows) == 1
    assert rows[0].actor_id == admin.pk
    assert (rows[0].from_state, rows[0].to_state) == ("active", "canceled")


# --- refusals ----------------------------------------------------------------------------------


def test_cancel_of_a_canceled_subscription_gets_409_either_way(
    monkeypatch, acme, customer, price, admin_client
):
    canceled = make_subscription(acme, customer, price, status="canceled")
    before = _state(canceled)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    for body in (None, {"at_period_end": False}):
        response = _cancel(admin_client, canceled, body)

        assert response.status_code == 409, (body, response.content)
        assert response.json() == ALREADY_CANCELED

    assert _state(canceled) == before
    assert _audit().objects.count() == audit_before


def test_repeated_scheduled_cancel_gets_409(monkeypatch, sub, admin_client):
    first = _cancel(admin_client, sub)
    assert first.status_code == 200, first.content
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _cancel(admin_client, sub)

    assert response.status_code == 409, response.content
    assert response.json() == ALREADY_SCHEDULED
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before
    assert _rows(sub, "subscription.cancel_scheduled").count() == 1


def test_invalid_at_period_end_gets_400(monkeypatch, sub, admin_client):
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _cancel(admin_client, sub, {"at_period_end": "soon"})

    assert response.status_code == 400, response.content
    assert set(response.json()) == {"at_period_end"}
    assert response.json()["at_period_end"]
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


def test_member_and_viewer_are_refused_and_admin_is_allowed(monkeypatch, acme, sub, admin_client):
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    for role in ("member", "viewer"):
        client = client_for(make_membership(organization=acme, role=role).user)
        for body in (None, {"at_period_end": False}):
            response = _cancel(client, sub, body)

            assert response.status_code == 403, (role, body, response.content)
            assert response.json() == FORBIDDEN
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before

    response = _cancel(admin_client, sub, {"at_period_end": False})

    assert response.status_code == 200, response.content
    assert _state(sub)["status"] == "canceled"


def test_non_member_gets_404(sub):
    outsider = client_for(make_membership(role="admin").user)
    before = _state(sub)

    response = _cancel(outsider, sub, {"at_period_end": False})

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _state(sub) == before


# --- lock order and races ----------------------------------------------------------------------


def test_cancel_takes_the_subscription_write_lock_before_its_re_reads(sub, admin_client):
    with CaptureQueriesContext(connection) as ctx:
        response = _cancel(admin_client, sub, {"at_period_end": False})

    assert response.status_code == 200, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "subscriptions_subscription"'), block[:3]
    for table in ("tenancy_membership", "subscriptions_subscription"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )


@pytest.mark.parametrize(
    "body", [None, {"at_period_end": False}], ids=["at-period-end", "immediate"]
)
def test_locked_database_on_the_write_gets_409_and_changes_nothing(
    monkeypatch, sub, admin_client, body
):
    services = require("subscriptions.services")
    assert callable(getattr(services, "save_fields", None)), "Implement save_fields"

    def locked(subscription, fields):
        raise OperationalError("database is locked")

    monkeypatch.setattr(services, "save_fields", locked)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _cancel(admin_client, sub, body)

    assert response.status_code == 409, response.content
    assert response.json() == LOCKED
    assert _state(sub) == before
    assert not _rows(sub, "subscription.canceled").exists()
    assert not _rows(sub, "subscription.cancel_scheduled").exists()
    assert _audit().objects.count() == audit_before


def test_admin_demoted_before_the_transaction_gets_403(monkeypatch, acme, sub, admin, admin_client):
    membership_model = require("tenancy.models").Membership
    before = _state(sub)
    audit_before = _audit().objects.count()

    def demote():
        membership_model.objects.filter(organization=acme, user=admin).update(role="viewer")

    calls = _install_hook(monkeypatch, demote)
    _later(monkeypatch)

    response = _cancel(admin_client, sub, {"at_period_end": False})

    assert (HOOK_POINT, {"subscription_id": sub.pk}) in calls
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


def test_admin_removed_before_the_transaction_gets_404(monkeypatch, acme, sub, admin, admin_client):
    membership_model = require("tenancy.models").Membership
    before = _state(sub)

    def remove():
        membership_model.objects.filter(organization=acme, user=admin).delete()

    calls = _install_hook(monkeypatch, remove)
    _later(monkeypatch)

    response = _cancel(admin_client, sub)

    assert (HOOK_POINT, {"subscription_id": sub.pk}) in calls
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    after = _state(sub)
    assert after == before
    assert (after["status"], after["cancel_at_period_end"]) == ("active", False)
    assert not _rows(sub, "subscription.cancel_scheduled").exists()


def test_two_immediate_cancels_at_the_same_time(tmp_path):
    result = run_scenario("subscriptions.concurrent_immediate_cancels", tmp_path)

    statuses = result["statuses"]
    assert 500 not in statuses, result
    assert sorted(statuses) == [200, 409], result
    loser = result["bodies"][statuses.index(409)]
    assert loser in (ALREADY_CANCELED, LOCKED), loser
    winner = result["bodies"][statuses.index(200)]
    assert winner["status"] == "canceled"
    assert result["final_status"] == "canceled"
    assert result["canceled_rows"] == 1


# --- service ------------------------------------------------------------------------------------


def test_cancel_with_a_stale_instance_keeps_an_advanced_period(sub):
    services = require("subscriptions.services")
    assert callable(getattr(services, "cancel_subscription", None)), "Implement cancel_subscription"
    stale = _subscription_model().objects.get(pk=sub.pk)
    advanced_start = sub.current_period_end
    advanced_end = advanced_start + timedelta(days=28)
    _subscription_model().objects.filter(pk=sub.pk).update(
        current_period_start=advanced_start, current_period_end=advanced_end
    )

    # A caller with no request user, such as run_billing's hooks, skips the caller re-check.
    result = services.cancel_subscription(
        subscription=stale, at_period_end=False, actor=None, require_role=None
    )

    assert isinstance(result, _subscription_model())
    assert result.status == "canceled"
    after = _state(sub)
    assert after["status"] == "canceled"
    assert (after["current_period_start"], after["current_period_end"]) == (
        advanced_start,
        advanced_end,
    )
    rows = list(_rows(sub, "subscription.canceled"))
    assert len(rows) == 1
    assert rows[0].actor_id is None


def test_scheduled_cancel_with_a_stale_instance_keeps_an_advanced_period(sub):
    services = require("subscriptions.services")
    assert callable(getattr(services, "cancel_subscription", None)), "Implement cancel_subscription"
    stale = _subscription_model().objects.get(pk=sub.pk)
    advanced_start = sub.current_period_end
    advanced_end = advanced_start + timedelta(days=28)
    _subscription_model().objects.filter(pk=sub.pk).update(
        current_period_start=advanced_start, current_period_end=advanced_end
    )

    result = services.cancel_subscription(
        subscription=stale, at_period_end=True, actor=None, require_role=None
    )

    assert isinstance(result, _subscription_model())
    assert (result.status, result.cancel_at_period_end) == ("active", True)
    after = _state(sub)
    assert (after["status"], after["cancel_at_period_end"]) == ("active", True)
    assert (after["current_period_start"], after["current_period_end"]) == (
        advanced_start,
        advanced_end,
    )
    rows = list(_rows(sub, "subscription.cancel_scheduled"))
    assert len(rows) == 1
    assert rows[0].actor_id is None
    assert not _rows(sub, "subscription.canceled").exists()
