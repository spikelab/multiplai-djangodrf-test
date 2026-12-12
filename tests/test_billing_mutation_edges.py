"""Edge cases of `run_billing`'s checks: boundary values, ordering of ids and currencies, and
ids that come from separate database rows."""

from datetime import UTC, datetime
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


def at(year, month, day):
    return datetime(year, month, day, tzinfo=UTC)


CREATED = at(2027, 1, 15)
FIRST_DUE = at(2027, 2, 15)


def _billing():
    return require("subscriptions.billing")


def _messages():
    return require("subscriptions.messages")


def _subscription_model():
    return require("subscriptions.models").Subscription


def _invoice_model():
    return require("invoicing.models").Invoice


def _run(now):
    out, err = StringIO(), StringIO()
    call_command("run_billing", "--now", now, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def _line(billed=0, created=0, canceled=0, skipped=0):
    return (
        f"run_billing: subscriptions_billed={billed} invoices_created={created} "
        f"subscriptions_canceled={canceled} periods_skipped={skipped}"
    )


def _invoices(sub):
    return list(_invoice_model().objects.filter(subscription_id=sub.pk).order_by("period_start"))


def _period(sub):
    return tuple(
        _subscription_model()
        .objects.filter(pk=sub.pk)
        .values_list("status", "current_period_start", "current_period_end")
        .get()
    )


def _fresh(sub):
    return (
        _subscription_model()
        .objects.select_related("organization", "customer", "price__product")
        .get(pk=sub.pk)
    )


def _recurring(product, **kw):
    kw.setdefault("interval", "month")
    kw.setdefault("interval_count", 1)
    return make_price(product, type="recurring", currency="USD", unit_amount=1000, **kw)


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, CREATED)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def price(acme):
    return _recurring(make_product(organization=acme))


def _sub(org, price, start=CREATED, customer=None, **kw):
    return make_subscription(
        org,
        customer or make_customer(organization=org),
        price,
        current_period_start=start,
        **kw,
    )


# --- refusal checks ----------------------------------------------------------------------------


def test_interval_count_above_one_is_billed(acme):
    two_months = _recurring(make_product(organization=acme), interval_count=2)
    sub = _sub(acme, two_months)
    assert _period(sub) == ("active", CREATED, at(2027, 3, 15))
    assert _billing().refusal_reason(_fresh(sub)) is None

    out, err = _run("2027-03-20T00:00:00Z")

    assert err == ""
    assert out.strip() == _line(billed=1, created=1)
    assert [(i.period_start, i.period_end) for i in _invoices(sub)] == [
        (at(2027, 3, 15), at(2027, 5, 15))
    ]
    assert _period(sub) == ("active", at(2027, 3, 15), at(2027, 5, 15))


def test_anchor_day_31_is_in_range_and_billed(acme, price):
    sub = _sub(acme, price, start=at(2027, 1, 31), billing_anchor_day=31)
    assert _period(sub) == ("active", at(2027, 1, 31), at(2027, 2, 28))
    assert _billing().refusal_reason(_fresh(sub)) is None

    out, err = _run("2027-03-01T00:00:00Z")

    assert err == ""
    assert out.strip() == _line(billed=1, created=1)
    assert [(i.period_start, i.period_end) for i in _invoices(sub)] == [
        (at(2027, 2, 28), at(2027, 3, 31))
    ]
    assert _period(sub) == ("active", at(2027, 2, 28), at(2027, 3, 31))


def test_price_of_an_organization_with_a_lower_id_is_refused():
    lower = make_org()
    acme = make_org(name="Acme", slug="acme")
    assert lower.pk < acme.pk
    own_price = _recurring(make_product(organization=acme))
    lower_price = _recurring(make_product(organization=lower))
    sub = _sub(acme, own_price)
    _subscription_model().objects.filter(pk=sub.pk).update(price=lower_price)

    assert _billing().refusal_reason(_fresh(sub)) == _messages().REASON_OTHER_ORG

    out, err = _run("2027-02-20T00:00:00Z")

    assert out.strip() == _line()
    assert err.strip() == _messages().NOT_BILLED.format(
        id=sub.pk, reason=_messages().REASON_OTHER_ORG
    )
    assert _invoices(sub) == []
    assert _period(sub) == ("active", CREATED, FIRST_DUE)


def test_organization_and_customer_with_large_ids_are_billed():
    """Ids read from separate rows are equal values, not the same object."""
    big = make_org(name="Big", slug="big", id=1000)
    customer = make_customer(organization=big, id=2000)
    big_price = _recurring(make_product(organization=big, id=3000), id=4000)
    sub = _sub(big, big_price, customer=customer, id=5000)

    assert _billing().refusal_reason(_fresh(sub)) is None

    out, err = _run("2027-02-20T00:00:00Z")

    assert err == ""
    assert out.strip() == _line(billed=1, created=1)
    assert [i.period_start for i in _invoices(sub)] == [FIRST_DUE]
    assert _period(sub) == ("active", FIRST_DUE, at(2027, 3, 15))


# --- accepted_period_invoice -------------------------------------------------------------------


def test_accepted_period_invoice_with_large_ids_read_from_the_database():
    big = make_org(name="Big", slug="big", id=1000)
    customer = make_customer(organization=big, id=2000)
    big_price = _recurring(make_product(organization=big, id=3000), id=4000)
    sub = _sub(big, big_price, customer=customer, id=5000)
    invoice = make_invoice(big, customer, status="open", currency="USD")

    fresh_invoice = _invoice_model().objects.get(pk=invoice.pk)
    assert _billing().accepted_period_invoice(fresh_invoice, _fresh(sub)) is True


def _unsaved_invoice(sub, **kw):
    kw.setdefault("organization_id", sub.organization_id)
    kw.setdefault("customer_id", sub.customer_id)
    kw.setdefault("currency", sub.price.currency)
    kw.setdefault("status", "open")
    return _invoice_model()(**kw)


def test_accepted_period_invoice_refuses_a_lower_organization_id(acme, price):
    sub = _fresh(_sub(acme, price))
    billing = _billing()
    assert billing.accepted_period_invoice(_unsaved_invoice(sub), sub) is True
    lower = _unsaved_invoice(sub, organization_id=sub.organization_id - 1)
    assert billing.accepted_period_invoice(lower, sub) is False
    higher = _unsaved_invoice(sub, organization_id=sub.organization_id + 1)
    assert billing.accepted_period_invoice(higher, sub) is False


def test_accepted_period_invoice_refuses_a_lower_customer_id(acme, price):
    make_customer(organization=acme)  # so the subscription's customer id is above the lowest
    sub = _fresh(_sub(acme, price))
    billing = _billing()
    lower = _unsaved_invoice(sub, customer_id=sub.customer_id - 1)
    assert billing.accepted_period_invoice(lower, sub) is False
    higher = _unsaved_invoice(sub, customer_id=sub.customer_id + 1)
    assert billing.accepted_period_invoice(higher, sub) is False


@pytest.mark.parametrize("currency", ["ZAR", "EUR", "AUD"])
def test_accepted_period_invoice_refuses_any_other_currency(acme, price, currency):
    sub = _fresh(_sub(acme, price))
    assert sub.price.currency == "USD"
    invoice = _unsaved_invoice(sub, currency=currency)
    assert _billing().accepted_period_invoice(invoice, sub) is False


# --- status and period checks of the period transactions ---------------------------------------


@pytest.mark.parametrize("status", ["", "abandoned"])
def test_bill_next_period_does_not_bill_a_status_other_than_active(acme, price, status):
    billing = _billing()
    sub = _sub(acme, price)
    _subscription_model().objects.filter(pk=sub.pk).update(status=status)

    outcome = billing.bill_next_period(
        subscription_id=sub.pk, now=at(2027, 2, 20), expected_start=FIRST_DUE
    )

    assert outcome.kind == billing.OutcomeKind.NOT_ACTIVE
    assert _invoices(sub) == []
    assert _period(sub) == (status, CREATED, FIRST_DUE)


@pytest.mark.parametrize("status", ["", "abandoned"])
def test_resolve_conflict_does_not_touch_a_status_other_than_active(acme, price, status):
    billing = _billing()
    sub = _sub(acme, price)
    _subscription_model().objects.filter(pk=sub.pk).update(status=status)

    outcome = billing.resolve_conflict(
        subscription_id=sub.pk, period_start=FIRST_DUE, now=at(2027, 2, 20)
    )

    assert outcome.kind == billing.OutcomeKind.NOT_ACTIVE
    assert _period(sub) == (status, CREATED, FIRST_DUE)


def test_resolve_conflict_on_the_current_period_neither_cancels_nor_renews(acme, price):
    """A re-read already at `period_start` has nothing left to settle, even if scheduled."""
    billing = _billing()
    audit = require("audit.models").AuditLog
    sub = _sub(acme, price, start=FIRST_DUE, cancel_at_period_end=True)
    audit_before = audit.objects.filter(object_type="subscription", object_id=sub.pk).count()

    outcome = billing.resolve_conflict(
        subscription_id=sub.pk, period_start=FIRST_DUE, now=at(2027, 2, 20)
    )

    assert (outcome.kind, outcome.current_period_end) == (
        billing.OutcomeKind.ADVANCED,
        at(2027, 3, 15),
    )
    assert _period(sub) == ("active", FIRST_DUE, at(2027, 3, 15))
    assert (
        audit.objects.filter(object_type="subscription", object_id=sub.pk).count() == audit_before
    )
