"""`run_billing` on rows whose `current_period_end` is not after `current_period_start`.

Only a direct write (the shell, the ORM) makes such rows. The run must refuse the subscription
with one stderr line and go on, never mistake it for a period another writer already billed.
"""

from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command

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

BILLING_POINTS = ("subscriptions.billing_period", "subscriptions.billing_conflict")
CONFLICT_POINT = "subscriptions.billing_conflict"
# Far more period transactions than any scenario here needs; reaching it means the run loops.
MAX_TRANSACTIONS = 25


def at(year, month, day):
    return datetime(year, month, day, tzinfo=UTC)


CREATED = at(2027, 1, 15)
FIRST_DUE = at(2027, 2, 15)
NOW = "2027-02-20T00:00:00Z"

DEGENERATE_ENDS = {
    "end_equals_start": CREATED,
    "end_before_start": CREATED - timedelta(days=1),
}


class RunDidNotEnd(AssertionError):
    pass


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


def _invoices(sub):
    return list(_invoice_model().objects.filter(subscription_id=sub.pk).order_by("period_start"))


def _rows(sub, action=None):
    rows = _audit_model().objects.filter(object_type="subscription", object_id=sub.pk)
    return rows.filter(action=action) if action else rows


def _period(sub):
    return tuple(
        _subscription_model()
        .objects.filter(pk=sub.pk)
        .values_list("status", "current_period_start", "current_period_end")
        .get()
    )


def _not_billed_lines(err, sub):
    prefix = f"run_billing: subscription {sub.pk} not billed:"
    return [line for line in err.splitlines() if line.startswith(prefix)]


def _mismatch(end):
    return _messages().REASON_PERIOD_MISMATCH.format(end=end.isoformat())


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, CREATED)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def price(acme):
    product = make_product(organization=acme, name="Pro plan")
    return make_price(product, type="recurring", interval="month", interval_count=1,
                      currency="USD", unit_amount=1000)  # fmt: skip


def _sub(acme, price, **kw):
    return make_subscription(
        acme, make_customer(organization=acme), price, current_period_start=CREATED, **kw
    )


def _set_rows(sub, **fields):
    _subscription_model().objects.filter(pk=sub.pk).update(**fields)


def _guard(monkeypatch, on_conflict=None):
    """Fail the test instead of hanging when the run starts period transactions without end."""
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        if point not in BILLING_POINTS:
            return
        calls.append(point)
        if len(calls) > MAX_TRANSACTIONS:
            raise RunDidNotEnd(f"run_billing started more than {MAX_TRANSACTIONS} transactions")
        if point == CONFLICT_POINT and on_conflict is not None:
            on_conflict(**context)

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def _run(now=NOW):
    out, err = StringIO(), StringIO()
    call_command("run_billing", "--now", now, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("end", DEGENERATE_ENDS.values(), ids=DEGENERATE_ENDS.keys())
def test_subscription_whose_period_does_not_end_after_it_starts_is_not_billed(
    monkeypatch, acme, price, end
):
    first, second = _sub(acme, price), _sub(acme, price)
    _set_rows(first, current_period_end=end)
    audit_count = _rows(first).count()
    _guard(monkeypatch)

    out, err = _run()

    assert err.splitlines() == [
        f"run_billing: subscription {first.pk} not billed: {_mismatch(end)}"
    ]
    assert _invoices(first) == []
    assert _rows(first).count() == audit_count
    assert _period(first) == ("active", CREATED, end)
    assert [i.period_start for i in _invoices(second)] == [FIRST_DUE]
    assert _period(second) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert out.splitlines() == [_line(billed=1, created=1)]

    # A later run checks it again, reports it again and bills nothing for it.
    out, err = _run()
    assert len(_not_billed_lines(err, first)) == 1
    assert _invoices(first) == []
    assert _period(first) == ("active", CREATED, end)
    assert out.splitlines() == [_line()]


@pytest.mark.parametrize("end", DEGENERATE_ENDS.values(), ids=DEGENERATE_ENDS.keys())
def test_degenerate_subscription_scheduled_to_cancel_is_canceled(monkeypatch, acme, price, end):
    sub = _sub(acme, price, cancel_at_period_end=True)
    _set_rows(sub, current_period_end=end)
    _guard(monkeypatch)

    out, err = _run()

    assert err == ""
    assert _period(sub) == ("canceled", CREATED, end)
    assert _invoices(sub) == []
    [row] = _rows(sub, "subscription.canceled")
    assert (row.actor_id, row.from_state, row.to_state) == (None, "active", "canceled")
    assert not _rows(sub, "subscription.renewed").exists()
    assert out.splitlines() == [_line(canceled=1)]


def test_rows_made_degenerate_before_the_conflict_re_read_are_not_billed(
    monkeypatch, acme, price
):
    sub, other = _sub(acme, price), _sub(acme, price)
    inserted = make_invoice(
        acme, sub.customer, subscription=sub, period_start=FIRST_DUE,
        period_end=at(2027, 3, 15), status="open", number="INV-000900",
        subtotal=1234, total=1234,
    )  # fmt: skip
    # Between the conflict and the re-read, a direct write leaves the period empty.
    _guard(
        monkeypatch,
        on_conflict=lambda subscription_id, **_: (
            subscription_id == sub.pk
            and _set_rows(sub, current_period_start=FIRST_DUE, current_period_end=FIRST_DUE)
        ),
    )

    out, err = _run()

    assert len(_not_billed_lines(err, sub)) == 1
    assert len(err.splitlines()) == 1
    assert _invoices(sub) == [inserted]
    assert tuple(
        _invoice_model().objects.filter(pk=inserted.pk).values_list("status", "number", "total")
        .get()
    ) == ("open", "INV-000900", 1234)
    assert _period(sub) == ("active", FIRST_DUE, FIRST_DUE)
    assert not _rows(sub, "subscription.renewed").exists()
    assert [i.period_start for i in _invoices(other)] == [FIRST_DUE]
    assert out.splitlines() == [_line(billed=1, created=1, skipped=1)]


@pytest.mark.parametrize("end", DEGENERATE_ENDS.values(), ids=DEGENERATE_ENDS.keys())
def test_bill_next_period_refuses_rather_than_reporting_the_period_billed(acme, price, end):
    billing = _billing()
    sub = _sub(acme, price)
    _set_rows(sub, current_period_end=end)

    outcome = billing.bill_next_period(
        subscription_id=sub.pk, now=at(2027, 2, 20), expected_start=end
    )

    assert (outcome.kind, outcome.reason) == (billing.OutcomeKind.REFUSED, _mismatch(end))
    assert _period(sub) == ("active", CREATED, end)
    assert _invoices(sub) == []
    assert not _rows(sub).exists()


@pytest.mark.parametrize("end", DEGENERATE_ENDS.values(), ids=DEGENERATE_ENDS.keys())
def test_resolve_conflict_refuses_rather_than_reporting_the_period_advanced(acme, price, end):
    billing = _billing()
    sub = _sub(acme, price)
    _set_rows(sub, current_period_end=end)

    outcome = billing.resolve_conflict(
        subscription_id=sub.pk, period_start=end, now=at(2027, 2, 20)
    )

    assert (outcome.kind, outcome.reason) == (billing.OutcomeKind.REFUSED, _mismatch(end))
    assert _period(sub) == ("active", CREATED, end)
    assert not _rows(sub).exists()
