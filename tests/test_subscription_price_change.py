"""PATCH of a subscription's price: fresh-read checks under the write lock, audit and races."""

from datetime import UTC, datetime, timedelta

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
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
HOOK_POINT = "subscriptions.change_price"
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
LOCKED = {"detail": "The subscription is being changed by another request. Try again."}
ALREADY_CANCELED = {"detail": "Subscription is already canceled."}
MISMATCH = {
    "price": [
        "New price must have the same currency, interval and interval_count as the current price."
    ]
}
READ_FIELDS = (
    "id", "organization", "customer", "price", "status", "current_period_start",
    "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at",
    "updated_at",
)  # fmt: skip
MISSING_ID = 999_999
STATE_FIELDS = (
    "price_id", "status", "cancel_at_period_end", "current_period_start", "current_period_end",
    "customer_id", "billing_anchor_day", "updated_at",
)  # fmt: skip


def _subscription_model():
    return require("subscriptions.models").Subscription


def _audit():
    return require("audit.models").AuditLog


def _invoice_model():
    return require("invoicing.models").Invoice


def _detail(pk):
    return f"{LIST}{pk}/"


def _patch(client, sub, body):
    return client.patch(_detail(sub.pk), body, format="json")


def _invalid_pk(pk):
    return {"price": [f'Invalid pk "{pk}" - object does not exist.']}


def _state(sub):
    return _subscription_model().objects.filter(pk=sub.pk).values(*STATE_FIELDS).get()


def _price_changed_rows(sub):
    return _audit().objects.filter(
        action="subscription.price_changed", object_type="subscription", object_id=sub.pk
    )


def _recurring_price(org, *, product=None, **kw):
    kw.setdefault("type", "recurring")
    kw.setdefault("interval", "month")
    kw.setdefault("interval_count", 1)
    kw.setdefault("currency", "USD")
    return make_price(product=product or make_product(organization=org), **kw)


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == HOOK_POINT:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, NOW)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def beta():
    return make_org(name="Beta", slug="beta")


@pytest.fixture
def customer(acme):
    return make_customer(organization=acme)


@pytest.fixture
def product(acme):
    return make_product(organization=acme, name="Pro plan")


@pytest.fixture
def price_a(acme, product):
    return _recurring_price(acme, product=product, unit_amount=1000)


@pytest.fixture
def price_b(acme, product):
    """Compatible with `price_a`: same currency, interval and interval_count."""
    return _recurring_price(acme, product=product, unit_amount=1500)


@pytest.fixture
def sub(acme, customer, price_a):
    return make_subscription(acme, customer, price_a)


@pytest.fixture
def canceled_sub(acme, customer, price_a):
    return make_subscription(acme, customer, price_a, status="canceled")


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin").user


@pytest.fixture
def admin_client(admin):
    return client_for(admin)


def _later(monkeypatch):
    freeze(monkeypatch, LATER)


# --- messages ----------------------------------------------------------------------------------


def test_messages():
    messages = require("subscriptions.messages")

    assert messages.PRICE_MISMATCH == (
        "New price must have the same currency, interval and interval_count as the current price."
    )
    assert messages.ALREADY_CANCELED == "Subscription is already canceled."


# --- valid changes and no-ops ------------------------------------------------------------------


def test_valid_price_change_leaves_invoices_alone_and_is_audited(
    monkeypatch, acme, customer, price_a, price_b, admin, admin_client
):
    created = admin_client.post(LIST, {"customer": customer.pk, "price": price_a.pk}, format="json")
    assert created.status_code == 201, created.content
    sub = _subscription_model().objects.get(pk=created.json()["id"])
    invoices_before = list(
        _invoice_model().objects.order_by("pk").values_list("pk", "status", "number", "total")
    )
    lines_before = list(
        _invoice_model()
        .objects.order_by("pk")
        .values_list("lines__price_id", "lines__unit_amount", "lines__total")
    )
    assert len(invoices_before) == 1
    before = _state(sub)
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert response.status_code == 200, response.content
    body = response.json()
    assert tuple(body) == READ_FIELDS
    assert body["price"] == price_b.pk
    after = _state(sub)
    assert after["price_id"] == price_b.pk
    assert after["updated_at"] == LATER
    for field in ("status", "cancel_at_period_end", "current_period_start", "current_period_end"):
        assert after[field] == before[field], field
    assert (
        list(_invoice_model().objects.order_by("pk").values_list("pk", "status", "number", "total"))
        == invoices_before
    )
    assert (
        list(
            _invoice_model()
            .objects.order_by("pk")
            .values_list("lines__price_id", "lines__unit_amount", "lines__total")
        )
        == lines_before
    )
    rows = list(_price_changed_rows(sub))
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == admin.pk
    assert row.organization_id == acme.pk
    assert (row.from_state, row.to_state) == (str(price_a.pk), str(price_b.pk))
    assert row.data["price"] == price_b.pk
    assert row.data["id"] == sub.pk


def test_same_price_is_a_no_op_with_no_audit_row(monkeypatch, sub, price_a, admin_client):
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_a.pk})

    assert response.status_code == 200, response.content
    assert response.json()["price"] == price_a.pk
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before
    assert not _price_changed_rows(sub).exists()


def test_same_price_since_deactivated_is_still_a_no_op(
    monkeypatch, sub, price_a, product, admin_client
):
    type(price_a).objects.filter(pk=price_a.pk).update(active=False)
    type(product).objects.filter(pk=product.pk).update(active=False)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_a.pk})

    assert response.status_code == 200, response.content
    assert response.json()["price"] == price_a.pk
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


@pytest.mark.parametrize("send_price", [False, True], ids=["empty-body", "current-price"])
def test_canceled_subscription_without_a_price_change_gets_200(
    monkeypatch, canceled_sub, price_a, admin_client, send_price
):
    before = _state(canceled_sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, canceled_sub, {"price": price_a.pk} if send_price else {})

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "canceled"
    assert body["price"] == price_a.pk
    assert _state(canceled_sub) == before
    assert _audit().objects.count() == audit_before


def test_other_fields_sent_are_not_applied(monkeypatch, acme, sub, admin_client):
    other_customer = make_customer(organization=acme)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(
        admin_client,
        sub,
        {
            "status": "canceled",
            "current_period_end": "2030-01-01T00:00:00Z",
            "cancel_at_period_end": True,
            "customer": other_customer.pk,
        },
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "active"
    assert body["cancel_at_period_end"] is False
    assert body["customer"] == sub.customer_id
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


def test_price_change_allowed_on_a_subscription_scheduled_to_cancel(
    monkeypatch, acme, customer, price_a, price_b, admin, admin_client
):
    sub = make_subscription(acme, customer, price_a, cancel_at_period_end=True)
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert response.status_code == 200, response.content
    assert response.json()["price"] == price_b.pk
    after = _state(sub)
    assert (after["price_id"], after["status"], after["cancel_at_period_end"]) == (
        price_b.pk,
        "active",
        True,
    )
    rows = list(_price_changed_rows(sub))
    assert len(rows) == 1
    assert rows[0].actor_id == admin.pk


# --- refusals ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [{"currency": "EUR"}, {"interval": "year"}, {"interval_count": 3}],
    ids=["currency", "interval", "interval_count"],
)
def test_incompatible_price_is_refused_with_the_mismatch_message(
    monkeypatch, acme, sub, admin_client, fields
):
    new = _recurring_price(acme, **fields)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": new.pk})

    assert response.status_code == 400, response.content
    assert response.json() == MISMATCH
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


@pytest.mark.parametrize(
    ("make_new", "message"),
    [
        (
            lambda org: _recurring_price(org, product=make_product(organization=org, active=False)),
            "Product is not active.",
        ),
        # Different currency too: the subscribable rules come before the mismatch check.
        (lambda org: _recurring_price(org, active=False, currency="EUR"), "Price is not active."),
        (lambda org: make_price(product=make_product(organization=org)), "Price is not recurring."),
    ],
    ids=["inactive-product", "inactive-price", "one-off"],
)
def test_unsubscribable_price_gets_the_create_messages(
    monkeypatch, acme, sub, admin_client, make_new, message
):
    new = make_new(acme)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": new.pk})

    assert response.status_code == 400, response.content
    assert response.json() == {"price": [message]}
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


def test_foreign_or_unknown_price_gets_invalid_pk_never_409(
    monkeypatch, beta, sub, canceled_sub, admin_client
):
    beta_price = _recurring_price(beta)
    states = {s.pk: _state(s) for s in (sub, canceled_sub)}
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    for target in (sub, canceled_sub):
        for price_id in (beta_price.pk, MISSING_ID):
            response = _patch(admin_client, target, {"price": price_id})

            assert response.status_code == 400, (target.status, price_id, response.content)
            assert response.json() == _invalid_pk(price_id)

    for target in (sub, canceled_sub):
        assert _state(target) == states[target.pk]
    assert _audit().objects.count() == audit_before


def test_price_change_on_a_canceled_subscription_gets_409(
    monkeypatch, canceled_sub, price_b, admin_client
):
    before = _state(canceled_sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, canceled_sub, {"price": price_b.pk})

    assert response.status_code == 409, response.content
    assert response.json() == ALREADY_CANCELED
    assert _state(canceled_sub) == before
    assert _audit().objects.count() == audit_before


def test_canceled_check_comes_before_the_price_rules(monkeypatch, acme, canceled_sub, admin_client):
    incompatible = _recurring_price(acme, currency="EUR", active=False)
    _later(monkeypatch)

    response = _patch(admin_client, canceled_sub, {"price": incompatible.pk})

    assert response.status_code == 409, response.content
    assert response.json() == ALREADY_CANCELED


def test_member_and_viewer_are_refused_and_admin_is_allowed(
    monkeypatch, acme, sub, price_b, admin_client
):
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    for role in ("member", "viewer"):
        client = client_for(make_membership(organization=acme, role=role).user)
        response = _patch(client, sub, {"price": price_b.pk})

        assert response.status_code == 403, (role, response.content)
        assert response.json() == FORBIDDEN
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert response.status_code == 200, response.content
    assert _state(sub)["price_id"] == price_b.pk


# --- lock order and races ----------------------------------------------------------------------


def test_price_change_takes_the_subscription_write_lock_before_its_re_reads(
    sub, price_b, admin_client
):
    with CaptureQueriesContext(connection) as ctx:
        response = _patch(admin_client, sub, {"price": price_b.pk})

    assert response.status_code == 200, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "subscriptions_subscription"'), block[:3]
    for table in ("tenancy_membership", "subscriptions_subscription", "catalog_price"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )


def test_locked_database_on_the_write_gets_409_and_changes_nothing(
    monkeypatch, sub, price_b, admin_client
):
    services = require("subscriptions.services")
    assert callable(getattr(services, "save_fields", None)), "Implement save_fields"

    def locked(subscription, fields):
        raise OperationalError("database is locked")

    monkeypatch.setattr(services, "save_fields", locked)
    before = _state(sub)
    audit_before = _audit().objects.count()
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert response.status_code == 409, response.content
    assert response.json() == LOCKED
    assert _state(sub) == before
    assert not _price_changed_rows(sub).exists()
    assert _audit().objects.count() == audit_before


def test_admin_demoted_before_the_transaction_gets_403(
    monkeypatch, acme, sub, price_b, admin, admin_client
):
    membership_model = require("tenancy.models").Membership
    before = _state(sub)
    audit_before = _audit().objects.count()

    def demote():
        membership_model.objects.filter(organization=acme, user=admin).update(role="viewer")

    calls = _install_hook(monkeypatch, demote)
    _later(monkeypatch)

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert (HOOK_POINT, {"subscription_id": sub.pk}) in calls
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _state(sub) == before
    assert _audit().objects.count() == audit_before


def _deactivate(price):
    type(price).objects.filter(pk=price.pk).update(active=False)


def _move_to_beta(price, beta):
    type(price).objects.filter(pk=price.pk).update(organization=beta)


def _cancel(sub):
    type(sub).objects.filter(pk=sub.pk).update(status="canceled")


@pytest.mark.parametrize(
    ("change", "status", "body"),
    [
        (lambda c: _deactivate(c["price"]), 400, lambda c: {"price": ["Price is not active."]}),
        (
            lambda c: _move_to_beta(c["price"], c["beta"]),
            400,
            lambda c: _invalid_pk(c["price"].pk),
        ),
        (lambda c: _cancel(c["sub"]), 409, lambda c: ALREADY_CANCELED),
    ],
    ids=["price-deactivated", "price-left-the-org", "subscription-canceled"],
)
def test_checks_run_on_the_fresh_read_after_a_concurrent_change(
    monkeypatch, beta, sub, price_b, admin_client, change, status, body
):
    context = {"price": price_b, "beta": beta, "sub": sub}
    audit_before = _audit().objects.count()
    calls = _install_hook(monkeypatch, lambda: change(context))

    response = _patch(admin_client, sub, {"price": price_b.pk})

    assert [point for point, _ in calls].count(HOOK_POINT) == 1
    assert response.status_code == status, response.content
    assert response.json() == body(context)
    assert _state(sub)["price_id"] == sub.price_id
    assert _audit().objects.count() == audit_before


# --- service ------------------------------------------------------------------------------------


def test_change_price_with_a_stale_instance_writes_only_the_price(sub, price_b, admin):
    services = require("subscriptions.services")
    assert callable(getattr(services, "change_price", None)), "Implement change_price"
    stale = _subscription_model().objects.get(pk=sub.pk)
    advanced_start = sub.current_period_end
    advanced_end = advanced_start + timedelta(days=28)
    _subscription_model().objects.filter(pk=sub.pk).update(
        current_period_start=advanced_start, current_period_end=advanced_end
    )

    result = services.change_price(subscription=stale, price_id=price_b.pk, actor=admin)

    assert isinstance(result, _subscription_model())
    assert result.price_id == price_b.pk
    after = _state(sub)
    assert after["price_id"] == price_b.pk
    assert (after["current_period_start"], after["current_period_end"]) == (
        advanced_start,
        advanced_end,
    )
    assert _price_changed_rows(sub).count() == 1
