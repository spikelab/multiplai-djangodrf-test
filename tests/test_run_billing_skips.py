"""`run_billing` skips: a locked database and an invoice that already exists for the period."""

from datetime import UTC, datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, OperationalError

from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_invoice,
    make_org,
    make_price,
    make_product,
    make_subscription,
)
from tests.support import require

pytestmark = pytest.mark.django_db

CONFLICT_POINT = "subscriptions.billing_conflict"


def at(year, month, day):
    return datetime(year, month, day, tzinfo=UTC)


CREATED = at(2027, 1, 15)
FIRST_DUE = at(2027, 2, 15)
ONE_BEHIND = "2027-02-20T00:00:00Z"


def _line(billed=0, created=0, canceled=0, skipped=0):
    return (
        f"run_billing: subscriptions_billed={billed} invoices_created={created} "
        f"subscriptions_canceled={canceled} periods_skipped={skipped}"
    )


def _billing():
    return require("subscriptions.billing")


def _messages():
    return require("subscriptions.messages")


def _subscription_model():
    return require("subscriptions.models").Subscription


def _invoice_model():
    return require("invoicing.models").Invoice


def _audit_model():
    return require("audit.models").AuditLog


def _run(now):
    """Run the command; returns (stdout, stderr)."""
    out, err = StringIO(), StringIO()
    call_command("run_billing", "--now", now, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def _invoices(sub):
    return list(_invoice_model().objects.filter(subscription_id=sub.pk).order_by("period_start"))


def _rows(sub, action):
    return _audit_model().objects.filter(object_type="subscription", object_id=sub.pk,
                                         action=action)  # fmt: skip


def _period(sub):
    return tuple(
        _subscription_model()
        .objects.filter(pk=sub.pk)
        .values_list("status", "current_period_start", "current_period_end")
        .get()
    )


def _invoice_state(invoice):
    return tuple(
        _invoice_model()
        .objects.filter(pk=invoice.pk)
        .values_list("status", "number", "total")
        .get()
    )


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, CREATED)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def product(acme):
    return make_product(organization=acme, name="Pro plan")


@pytest.fixture
def price(product):
    return make_price(product, type="recurring", interval="month", interval_count=1,
                      currency="USD", unit_amount=1000)  # fmt: skip


def _sub(acme, price, start=CREATED, **kw):
    return make_subscription(
        acme, make_customer(organization=acme), price, current_period_start=start, **kw
    )


def _insert(sub, period_start, period_end, *, customer=None, total=1234, **kw):
    """An invoice for the subscription's period, inserted outside `run_billing`."""
    return make_invoice(
        sub.organization,
        customer or sub.customer,
        subscription=sub,
        period_start=period_start,
        period_end=period_end,
        subtotal=total,
        total=total,
        **kw,
    )


def _patch_once(monkeypatch, module, name, should_raise, error):
    """Make `module.name` raise `error` the first time `should_raise(*args, **kw)` is true."""
    real = getattr(module, name)
    raised = []

    def patched(*args, **kw):
        if not raised and should_raise(*args, **kw):
            raised.append(True)
            raise error
        return real(*args, **kw)

    monkeypatch.setattr(module, name, patched)
    return raised


def _install_conflict_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        if point == CONFLICT_POINT:
            calls.append(context)
            action(**context)

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


# --- Messages, types and helpers ----------------------------------------------------------------


def test_unusable_invoice_message_and_advanced_outcome():
    assert _messages().REASON_INVOICE_UNUSABLE == (
        "invoice {invoice_id} for period {period_start} cannot be used"
    )
    billing = _billing()
    assert billing.OutcomeKind.ADVANCED.name == "ADVANCED"
    assert callable(getattr(billing, "accepted_period_invoice", None))
    assert callable(getattr(billing, "resolve_conflict", None))


def test_accepted_period_invoice_needs_organization_customer_currency_and_status(acme, price):
    billing = _billing()
    sub = _sub(acme, price)
    other_org = make_org()

    def invoice(**kw):
        kw.setdefault("organization", acme)
        kw.setdefault("customer", sub.customer)
        return make_invoice(kw.pop("organization"), kw.pop("customer"), **kw)

    accepted = [invoice(status=s) for s in ("open", "paid", "uncollectible")]
    refused = [
        invoice(status="draft"),
        invoice(status="void"),
        invoice(status="open", customer=make_customer(organization=acme)),
        invoice(status="open", currency="EUR"),
        invoice(status="open", organization=other_org,
                customer=make_customer(organization=other_org)),
    ]  # fmt: skip

    assert [billing.accepted_period_invoice(i, sub) for i in accepted] == [True] * 3
    assert [billing.accepted_period_invoice(i, sub) for i in refused] == [False] * 5


def test_resolve_conflict_applies_the_first_matching_case(acme, product, price):
    billing = _billing()
    kinds = billing.OutcomeKind
    now = at(2027, 2, 20)
    one_off = make_price(product, type="one_off")

    def resolve(sub):
        return billing.resolve_conflict(subscription_id=sub.pk, period_start=FIRST_DUE, now=now)

    canceled = _sub(acme, price, status="canceled")
    assert resolve(canceled).kind == kinds.NOT_ACTIVE

    past = _sub(acme, price, start=FIRST_DUE)
    outcome = resolve(past)
    assert (outcome.kind, outcome.current_period_end) == (kinds.ADVANCED, at(2027, 3, 15))
    assert _period(past) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert not _rows(past, "subscription.renewed").exists()

    # cancel_at_period_end wins over a failing check
    scheduled = _sub(acme, price, cancel_at_period_end=True)
    _subscription_model().objects.filter(pk=scheduled.pk).update(price=one_off)
    assert resolve(scheduled).kind == kinds.CANCELED
    assert _period(scheduled) == ("canceled", CREATED, FIRST_DUE)
    [row] = _rows(scheduled, "subscription.canceled")
    assert (row.actor_id, row.from_state, row.to_state) == (None, "active", "canceled")

    # a failing check wins over an unusable invoice
    refused = _sub(acme, price)
    _insert(refused, FIRST_DUE, at(2027, 3, 15), status="draft")
    _subscription_model().objects.filter(pk=refused.pk).update(price=one_off)
    outcome = resolve(refused)
    assert (outcome.kind, outcome.reason) == (
        kinds.REFUSED, _messages().REASON_BAD_INTERVAL.format(price_id=one_off.pk),
    )  # fmt: skip

    unusable = _sub(acme, price)
    draft = _insert(unusable, FIRST_DUE, at(2027, 3, 15), status="draft")
    outcome = resolve(unusable)
    assert (outcome.kind, outcome.reason) == (
        kinds.REFUSED,
        _messages().REASON_INVOICE_UNUSABLE.format(
            invoice_id=draft.pk, period_start=FIRST_DUE.isoformat()
        ),
    )
    assert _period(unusable) == ("active", CREATED, FIRST_DUE)

    taken = _sub(acme, price)
    paid = _insert(taken, FIRST_DUE, at(2027, 3, 15), status="paid", number="INV-000900")
    outcome = resolve(taken)
    assert (outcome.kind, outcome.current_period_end) == (kinds.ADVANCED, at(2027, 3, 15))
    assert _period(taken) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert _invoices(taken) == [paid]
    assert _invoice_state(paid) == ("paid", "INV-000900", 1234)
    [row] = _rows(taken, "subscription.renewed")
    assert (row.actor_id, row.from_state, row.to_state) == (
        None, CREATED.isoformat(), FIRST_DUE.isoformat(),
    )  # fmt: skip


# --- Locked database ----------------------------------------------------------------------------


def test_locked_database_while_building_the_invoice_skips_the_period(monkeypatch, acme, price):
    first, second = _sub(acme, price), _sub(acme, price)
    raised = _patch_once(
        monkeypatch, require("invoicing.builders"), "build_invoice",
        lambda *a, **kw: getattr(kw.get("subscription"), "pk", None) == first.pk,
        OperationalError("database is locked"),
    )  # fmt: skip

    out, _ = _run(ONE_BEHIND)

    assert raised == [True]
    assert out.splitlines() == [_line(1, 1, 0, 1)]
    assert _invoices(first) == []
    assert _period(first) == ("active", CREATED, FIRST_DUE)
    assert not _rows(first, "subscription.renewed").exists()
    assert [i.period_start for i in _invoices(second)] == [FIRST_DUE]
    assert _period(second) == ("active", FIRST_DUE, at(2027, 3, 15))

    out, _ = _run(ONE_BEHIND)

    assert out.splitlines() == [_line(1, 1, 0, 0)]
    assert [i.period_start for i in _invoices(first)] == [FIRST_DUE]
    assert _period(first) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert len(_invoices(second)) == 1


def test_locked_database_inside_the_finalize_service_skips_the_period(monkeypatch, acme, price):
    first, second = _sub(acme, price), _sub(acme, price)
    # Subscriptions are billed in id order, so the first sequence bump is the first one's.
    raised = _patch_once(
        monkeypatch, require("invoicing.services"), "bump_sequence",
        lambda *a, **kw: True, OperationalError("database is locked"),
    )  # fmt: skip

    out, _ = _run(ONE_BEHIND)

    assert raised == [True]
    assert out.splitlines() == [_line(1, 1, 0, 1)]
    assert _invoices(first) == []
    assert _period(first) == ("active", CREATED, FIRST_DUE)
    assert not _rows(first, "subscription.renewed").exists()
    [billed] = _invoices(second)
    finalized = _audit_model().objects.filter(action="invoice.finalized", organization=acme)
    assert list(finalized.values_list("object_id", flat=True)) == [billed.pk]
    assert _rows(second, "subscription.renewed").count() == 1

    out, _ = _run(ONE_BEHIND)

    assert out.splitlines() == [_line(1, 1, 0, 0)]
    [invoice] = _invoices(first)
    assert (invoice.period_start, invoice.status) == (FIRST_DUE, "open")
    assert _period(first) == ("active", FIRST_DUE, at(2027, 3, 15))


@pytest.mark.parametrize(
    "error", [OperationalError("disk I/O error"), IntegrityError("NOT NULL constraint failed")]
)
def test_other_database_errors_end_the_run(monkeypatch, acme, price, error):
    sub = _sub(acme, price)
    _patch_once(monkeypatch, require("invoicing.builders"), "build_invoice",
                lambda *a, **kw: True, error)  # fmt: skip

    with pytest.raises(type(error)):
        _run(ONE_BEHIND)

    assert _invoices(sub) == []
    assert _period(sub) == ("active", CREATED, FIRST_DUE)


# --- Period already invoiced elsewhere ----------------------------------------------------------


def test_period_already_invoiced_elsewhere_is_skipped_and_later_runs_are_not_stuck(acme, price):
    s = _sub(acme, price)  # due 02-15 and 03-15 at 03-20
    other = _sub(acme, price, start=at(2027, 2, 20))  # due 03-20 only
    inserted = _insert(s, FIRST_DUE, at(2027, 3, 15), status="open", number="INV-000900")

    out, err = _run("2027-03-20T00:00:00Z")

    assert out.splitlines() == [_line(2, 2, 0, 1)]
    assert err == ""
    invoices = _invoices(s)
    assert [i.period_start for i in invoices] == [FIRST_DUE, at(2027, 3, 15)]
    assert invoices[0] == inserted
    assert _invoice_state(inserted) == ("open", "INV-000900", 1234)
    assert invoices[1].status == "open" and invoices[1].total == 1000
    assert _period(s) == ("active", at(2027, 3, 15), at(2027, 4, 15))
    renewed = _rows(s, "subscription.renewed").order_by("id")
    assert [(r.actor_id, r.from_state, r.to_state) for r in renewed] == [
        (None, CREATED.isoformat(), FIRST_DUE.isoformat()),
        (None, FIRST_DUE.isoformat(), at(2027, 3, 15).isoformat()),
    ]
    assert [i.period_start for i in _invoices(other)] == [at(2027, 3, 20)]

    out, _ = _run("2027-04-15T00:00:00Z")

    assert out.splitlines() == [_line(1, 1, 0, 0)]
    assert [i.period_start for i in _invoices(s)] == [FIRST_DUE, at(2027, 3, 15), at(2027, 4, 15)]
    assert len(_invoices(other)) == 1


def test_unusable_existing_invoices_are_not_taken(acme, price):
    subs = [_sub(acme, price) for _ in range(4)]
    period_end = at(2027, 3, 15)
    inserted = [
        _insert(subs[0], FIRST_DUE, period_end, status="draft"),
        _insert(subs[1], FIRST_DUE, period_end, status="void", number="INV-000901"),
        _insert(subs[2], FIRST_DUE, period_end, status="open", number="INV-000902",
                customer=make_customer(organization=acme)),
        _insert(subs[3], FIRST_DUE, period_end, status="open", number="INV-000903",
                currency="EUR"),
    ]  # fmt: skip
    states = [_invoice_state(i) for i in inserted]

    out, err = _run(ONE_BEHIND)

    assert out.splitlines() == [_line(skipped=4)]
    for sub, invoice, state in zip(subs, inserted, states, strict=True):
        assert _period(sub) == ("active", CREATED, FIRST_DUE)
        assert _invoices(sub) == [invoice]
        assert _invoice_state(invoice) == state
        assert not _rows(sub, "subscription.renewed").exists()
        reason = _messages().REASON_INVOICE_UNUSABLE.format(
            invoice_id=invoice.pk, period_start=FIRST_DUE.isoformat()
        )
        prefix = f"run_billing: subscription {sub.pk} not billed: invoice"
        assert [line for line in err.splitlines() if line.startswith(prefix)] == [
            f"run_billing: subscription {sub.pk} not billed: {reason}"
        ]


def test_locked_database_in_the_conflict_re_read_counts_the_period_once(monkeypatch, acme, price):
    sub = _sub(acme, price)
    inserted = _insert(sub, FIRST_DUE, at(2027, 3, 15), status="open", number="INV-000900")
    conflicts = _install_conflict_hook(monkeypatch, lambda **_: None)
    raised = _patch_once(
        monkeypatch, require("tenancy.locking"), "lock_row",
        lambda *a, **kw: bool(conflicts), OperationalError("database is locked"),
    )  # fmt: skip

    out, _ = _run(ONE_BEHIND)

    assert raised == [True]
    assert out.splitlines() == [_line(skipped=1)]
    assert _period(sub) == ("active", CREATED, FIRST_DUE)
    assert _invoices(sub) == [inserted]
    assert not _rows(sub, "subscription.renewed").exists()

    out, _ = _run(ONE_BEHIND)

    assert out.splitlines() == [_line(skipped=1)]
    assert _period(sub) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert _invoices(sub) == [inserted]
    assert _rows(sub, "subscription.renewed").count() == 1


# --- Changes between the conflict and the re-read -----------------------------------------------


def _cancel_at_conflict(monkeypatch, sub, *, at_period_end):
    services = require("subscriptions.services")

    def cancel(subscription_id, **_):
        assert subscription_id == sub.pk
        services.cancel_subscription(
            subscription=sub, at_period_end=at_period_end, actor=None, require_role=None
        )

    return _install_conflict_hook(monkeypatch, cancel)


def test_subscription_canceled_between_the_conflict_and_the_re_read(monkeypatch, acme, price):
    sub = _sub(acme, price)
    inserted = _insert(sub, FIRST_DUE, at(2027, 3, 15), status="open", number="INV-000900")
    calls = _cancel_at_conflict(monkeypatch, sub, at_period_end=False)

    out, _ = _run(ONE_BEHIND)

    assert calls == [{"subscription_id": sub.pk}]
    assert out.splitlines() == [_line(skipped=1)]
    assert _period(sub) == ("canceled", CREATED, FIRST_DUE)
    assert not _rows(sub, "subscription.renewed").exists()
    assert _invoices(sub) == [inserted]


def test_cancel_scheduled_between_the_conflict_and_the_re_read(monkeypatch, acme, price):
    sub = _sub(acme, price)
    inserted = _insert(sub, FIRST_DUE, at(2027, 3, 15), status="open", number="INV-000900")
    calls = _cancel_at_conflict(monkeypatch, sub, at_period_end=True)

    out, _ = _run(ONE_BEHIND)

    assert calls == [{"subscription_id": sub.pk}]
    assert out.splitlines() == [_line(canceled=1, skipped=1)]
    assert _period(sub) == ("canceled", CREATED, FIRST_DUE)
    [row] = _rows(sub, "subscription.canceled")
    assert (row.actor_id, row.from_state, row.to_state) == (None, "active", "canceled")
    assert not _rows(sub, "subscription.renewed").exists()
    assert _invoices(sub) == [inserted]
