"""Stop and resume: each scenario is compared with one uninterrupted run of the same data."""

from collections import Counter
from datetime import UTC, datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import OperationalError

from tests.api import client_for
from tests.billing_support import Fixture, reference_snapshot, snapshot
from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_invoice,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
)
from tests.support import require

pytestmark = pytest.mark.django_db

BILLING_POINT = "subscriptions.billing_period"
NOW = "2027-04-20T00:00:00Z"


def at(year, month, day):
    return datetime(year, month, day, tzinfo=UTC)


CREATED = at(2027, 1, 15)
# Due periods at NOW: a 2 (03-10, 04-10), b 1 (04-05), c 3 (02-01, 03-01, 04-01).
STARTS = {"a": at(2027, 2, 10), "b": at(2027, 3, 5), "c": at(2027, 1, 1)}


class _Killed(Exception):
    """Stands in for the process being killed mid-run."""


def _line(billed=0, created=0, canceled=0, skipped=0):
    return (
        f"run_billing: subscriptions_billed={billed} invoices_created={created} "
        f"subscriptions_canceled={canceled} periods_skipped={skipped}"
    )


def _run(now):
    out = StringIO()
    call_command("run_billing", "--now", now, stdout=out, stderr=StringIO())
    return out.getvalue()


def _invoice_model():
    return require("invoicing.models").Invoice


def _audit_model():
    return require("audit.models").AuditLog


def _invoice_ids(sub):
    return set(_invoice_model().objects.filter(subscription_id=sub.pk).values_list("pk", flat=True))


def _recurring_price(product, **kw):
    return make_price(product, type="recurring", interval="month", interval_count=1,
                      currency="USD", **kw)  # fmt: skip


def _build_three():
    org = make_org()
    price = _recurring_price(make_product(organization=org, name="Pro plan"), unit_amount=1000)
    subs = {
        label: make_subscription(
            org, make_customer(organization=org), price, current_period_start=start
        )
        for label, start in STARTS.items()
    }
    return Fixture(subscriptions=subs, prices={"pro": price})


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, CREATED)


def test_S1_killed_run_resumes(monkeypatch):
    fields = ("period_start", "issued_at", "total")
    reference = reference_snapshot(_build_three, NOW, fields)
    fixture = _build_three()
    a, b, c = (fixture.subscriptions[k] for k in "abc")
    hooks = require("tenancy.hooks")
    killed = []

    def hook(point, **context):
        if point == BILLING_POINT and context.get("subscription_id") == b.pk and not killed:
            killed.append(b.pk)
            raise _Killed

    monkeypatch.setattr(hooks, "before_transaction", hook)

    with pytest.raises(_Killed):
        _run(NOW)

    committed = _invoice_ids(a)
    assert len(committed) == 2
    assert _invoice_ids(b) == set() and _invoice_ids(c) == set()

    out = _run(NOW)

    assert out.splitlines() == [_line(2, 4)]
    assert _invoice_ids(a) == committed
    assert snapshot(fixture, fields) == reference


def test_S2_error_inside_period_leaves_nothing(monkeypatch):
    fields = ("period_start", "period_end", "issued_at", "due_at", "total")
    reference = reference_snapshot(_build_three, NOW, fields)
    fixture = _build_three()
    b = fixture.subscriptions["b"]
    invoicing_services = require("invoicing.services")
    real = invoicing_services.finalize_invoice
    raised = []

    def finalize(invoice, **kw):
        if invoice.subscription_id == b.pk and not raised:
            raised.append(invoice.period_start)
            raise RuntimeError("disk full")
        return real(invoice, **kw)

    monkeypatch.setattr(invoicing_services, "finalize_invoice", finalize)

    with pytest.raises(RuntimeError, match="disk full"):
        _run(NOW)

    assert raised == [at(2027, 4, 5)]
    assert _invoice_ids(b) == set()
    subscription_model = require("subscriptions.models").Subscription
    fresh = subscription_model.objects.get(pk=b.pk)
    assert (fresh.current_period_start, fresh.current_period_end) == (
        at(2027, 3, 5), at(2027, 4, 5),
    )  # fmt: skip
    assert (
        not _audit_model()
        .objects.filter(action="subscription.renewed", object_type="subscription", object_id=b.pk)
        .exists()
    )
    organization = b.organization
    finalized = _audit_model().objects.filter(action="invoice.finalized", organization=organization)
    invoices = _invoice_model().objects.filter(organization=organization)
    assert set(finalized.values_list("object_id", flat=True)) == set(
        invoices.values_list("pk", flat=True)
    )

    _run(NOW)

    assert snapshot(fixture, fields) == reference


def test_S3_second_run_does_nothing():
    fields = ("period_start", "period_end", "issued_at", "due_at", "total")
    reference = reference_snapshot(_build_three, NOW, fields)
    fixture = _build_three()
    _run(NOW)
    count = _invoice_model().objects.count()

    out = _run(NOW)

    assert out.splitlines() == [_line()]
    assert "subscriptions_billed=0 invoices_created=0" in out
    assert _invoice_model().objects.count() == count
    assert snapshot(fixture, fields) == reference


def _build_priced():
    org = make_org()
    product = make_product(organization=org, name="Pro plan")
    old = _recurring_price(product, unit_amount=1000)
    new = _recurring_price(product, unit_amount=1500)
    customer = make_customer(organization=org)
    admin = make_membership(organization=org, role="admin").user
    created = client_for(admin).post(
        f"/api/orgs/{org.slug}/subscriptions/", {"customer": customer.pk, "price": old.pk}
    )
    assert created.status_code == 201, created.content
    sub = require("subscriptions.models").Subscription.objects.get(pk=created.json()["id"])
    return Fixture(subscriptions={"s": sub}, prices={"old": old, "new": new})


def _patch_to_new_price(fixture):
    sub = fixture.subscriptions["s"]
    admin = make_membership(organization=sub.organization, role="admin").user
    response = client_for(admin).patch(
        f"/api/orgs/{sub.organization.slug}/subscriptions/{sub.pk}/",
        {"price": fixture.prices["new"].pk},
    )
    assert response.status_code == 200, response.content


def _line_state(invoice):
    line = invoice.lines.get()
    return (invoice.total, line.description, line.unit_amount, line.price_id)


def test_S5_price_change_applies_forward_only():
    fields = ("period_start", "period_end", "issued_at", "due_at", "total",
              "line_price", "line_unit_amount")  # fmt: skip
    later = "2027-03-15T00:00:00Z"
    reference = reference_snapshot(_build_priced, later, fields, before_run=_patch_to_new_price)
    fixture = _build_priced()
    sub, old, new = fixture.subscriptions["s"], fixture.prices["old"], fixture.prices["new"]
    first = _invoice_model().objects.get(subscription_id=sub.pk)
    before = _line_state(first)
    assert before[0] == 1000 and before[3] == old.pk

    _patch_to_new_price(fixture)
    _run("2027-02-15T00:00:00Z")
    _run(later)

    first.refresh_from_db()
    assert _line_state(first) == before
    renewals = list(
        _invoice_model().objects.filter(subscription_id=sub.pk).exclude(pk=first.pk)
        .order_by("period_start")
    )  # fmt: skip
    assert [i.period_start for i in renewals] == [at(2027, 2, 15), at(2027, 3, 15)]
    for invoice in renewals:
        state = _line_state(invoice)
        assert (state[0], state[2], state[3]) == (1500, 1500, new.pk)
    assert snapshot(fixture, fields) == reference


def _pairs(fixture):
    """Invoice count for each (label, period_start) pair of the fixture's subscriptions."""
    labels = {sub.pk: label for label, sub in fixture.subscriptions.items()}
    rows = _invoice_model().objects.filter(subscription_id__in=labels)
    return Counter(
        (labels[sid], start) for sid, start in rows.values_list("subscription_id", "period_start")
    )


def test_S4_overlapping_run_skips_invoiced_period():
    fields = ("period_start", "issued_at", "total")
    reference = reference_snapshot(_build_three, NOW, fields)
    fixture = _build_three()
    a = fixture.subscriptions["a"]
    skipped = at(2027, 3, 10)
    inserted = make_invoice(
        a.organization, a.customer, subscription=a, period_start=skipped,
        period_end=at(2027, 4, 10), issued_at=skipped, status="open", number="INV-000900",
        subtotal=1234, total=1234,
    )  # fmt: skip

    out = _run(NOW)

    assert out.splitlines() == [_line(3, 5, 0, 1)]
    pair = _invoice_model().objects.filter(subscription_id=a.pk, period_start=skipped)
    assert list(pair) == [inserted]
    assert (pair.get().number, pair.get().total) == ("INV-000900", 1234)

    def without_pair(rows):
        return {row for row in rows if row[:2] != ("a", skipped)}

    result = snapshot(fixture, fields)
    assert without_pair(result) == without_pair(reference)
    assert ("a", at(2027, 4, 10), at(2027, 4, 10), 1000) in result
    assert set(_pairs(fixture).values()) == {1}


def test_S4_overlapping_run_skips_locked_period(monkeypatch):
    fields = ("period_start", "issued_at", "total")
    reference = reference_snapshot(_build_three, NOW, fields)
    fixture = _build_three()
    b = fixture.subscriptions["b"]
    builders = require("invoicing.builders")
    real = builders.build_invoice
    raised = []

    def build_invoice(**kw):
        sub = kw.get("subscription")
        if sub is not None and sub.pk == b.pk and not raised:
            raised.append(kw.get("period_start"))
            raise OperationalError("database is locked")
        return real(**kw)

    monkeypatch.setattr(builders, "build_invoice", build_invoice)

    out = _run(NOW)

    assert raised == [at(2027, 4, 5)]
    assert out.splitlines() == [_line(2, 5, 0, 1)]
    assert _invoice_ids(b) == set()

    out = _run(NOW)

    assert out.splitlines() == [_line(1, 1, 0, 0)]
    assert set(_pairs(fixture).values()) == {1}
    assert len(_pairs(fixture)) == 6
    assert snapshot(fixture, fields) == reference
