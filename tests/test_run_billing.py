"""`manage.py run_billing`: renew due subscriptions one guarded period at a time."""

import dataclasses
import enum
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection
from django.forms.models import model_to_dict
from django.test import Client
from django.test.utils import CaptureQueriesContext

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
    make_user,
)
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

LIST = "/api/orgs/acme/subscriptions/"
INVOICES = "/api/orgs/acme/invoices/"
BILLING_POINT = "subscriptions.billing_period"


def at(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


CREATED = at(2027, 1, 15)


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


def _run(now=None):
    """Run the command; returns (stdout, stderr)."""
    out, err = StringIO(), StringIO()
    args = ("--now", now) if now is not None else ()
    call_command("run_billing", *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def _invoices(sub):
    return list(_invoice_model().objects.filter(subscription_id=sub.pk).order_by("period_start"))


def _rows(sub, action=None):
    rows = _audit_model().objects.filter(object_type="subscription", object_id=sub.pk)
    return rows.filter(action=action) if action else rows


def _finalized_rows(invoice_ids):
    return _audit_model().objects.filter(
        action="invoice.finalized", object_type="invoice", object_id__in=invoice_ids
    )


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


def _recurring_price(product, **kw):
    kw.setdefault("type", "recurring")
    kw.setdefault("interval", "month")
    kw.setdefault("interval_count", 1)
    kw.setdefault("currency", "USD")
    kw.setdefault("unit_amount", 1000)
    return make_price(product, **kw)


def _install_hook(monkeypatch, action):
    """Run `action(**context)` at the run's period hook point, before each period transaction."""
    hooks = require("tenancy.hooks")

    def hook(point, **context):
        if point == BILLING_POINT:
            action(**context)

    monkeypatch.setattr(hooks, "before_transaction", hook)


def _admin_page_data(client, url):
    """GET an admin change page and return the POST data a browser would submit."""
    page = client.get(url)
    assert page.status_code == 200, f"GET {url} -> {page.status_code}"
    data = {}
    for bound_field in page.context["adminform"].form:
        value = bound_field.value()
        if value is None or value is False:
            continue
        data[bound_field.html_name] = "on" if value is True else value
    return data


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
    return _recurring_price(product)


@pytest.fixture
def customer(acme):
    return make_customer(organization=acme)


@pytest.fixture
def admin_client(acme):
    return client_for(make_membership(organization=acme, role="admin").user)


@pytest.fixture
def root_client():
    client = Client()
    client.force_login(make_user(username="root", is_staff=True, is_superuser=True))
    return client


def _sub(acme, price, start=CREATED, customer=None, **kw):
    customer = customer or make_customer(organization=acme)
    return make_subscription(acme, customer, price, current_period_start=start, **kw)


# --- Messages and types ------------------------------------------------------------------------


def test_messages_and_result_types():
    messages = _messages()
    assert messages.NOT_BILLED == "run_billing: subscription {id} not billed: {reason}"
    assert messages.REASON_BAD_INTERVAL == (
        "price {price_id} is not a recurring price with a valid interval"
    )
    assert messages.REASON_OTHER_ORG == "price or customer belongs to another organization"
    assert messages.REASON_ANCHOR_RANGE == "billing_anchor_day {day} is out of range"
    assert messages.REASON_PERIOD_MISMATCH == (
        "current_period_end {end} does not match the period rules"
    )

    billing = _billing()
    kinds = billing.OutcomeKind
    assert issubclass(kinds, enum.Enum)
    assert {k.name for k in kinds} == {
        "BILLED", "ADVANCED", "CANCELED", "SKIPPED_ALREADY_BILLED", "NOT_ACTIVE", "NOT_DUE",
        "REFUSED",
    }  # fmt: skip
    outcome = billing.PeriodOutcome(kind=kinds.NOT_DUE)
    assert (outcome.current_period_end, outcome.reason) == (None, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.reason = "x"

    assert billing.Summary().line() == _line()
    summary = billing.Summary(billed_ids={4, 7}, invoices_created=3, canceled=1, skipped=2)
    assert summary.line() == _line(2, 3, 1, 2)


# --- Command entry -----------------------------------------------------------------------------


def test_command_runs_with_now_and_bills_against_that_time(acme, price):
    sub = _sub(acme, price)  # period 2027-01-15 .. 2027-02-15

    out, err = _run("2027-03-01T00:00:00Z")

    assert out.splitlines() == [_line(1, 1)]
    assert err == ""
    [invoice] = _invoices(sub)
    assert (invoice.period_start, invoice.period_end) == (at(2027, 2, 15), at(2027, 3, 15))
    assert invoice.issued_at == at(2027, 2, 15)
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))


def _edge_fixture():
    org = make_org()
    price = _recurring_price(make_product(organization=org, name="Pro plan"))

    def sub(start):
        return make_subscription(
            org, make_customer(organization=org), price, current_period_start=start
        )

    return Fixture(
        subscriptions={
            "ends_at_now": sub(at(2027, 2, 1)),
            "ends_after_now": sub(at(2027, 2, 1, 0, 0, 1)),
            "late": sub(at(2027, 1, 15)),
        },
        prices={"pro": price},
    )


@pytest.mark.parametrize("now", ["2027-03-01T00:00:00", "2027-03-01T01:00:00+01:00"])
def test_naive_now_is_utc_and_offsets_are_converted(now):
    fields = ("period_start", "issued_at", "total")
    reference = reference_snapshot(_edge_fixture, "2027-03-01T00:00:00Z", fields)
    invoiced = {row[:2] for row in reference if row[3] == 1000}
    assert invoiced == {("ends_at_now", at(2027, 3, 1)), ("late", at(2027, 2, 15))}

    fixture = _edge_fixture()
    _run(now)

    assert snapshot(fixture, fields) == reference
    organization = fixture.prices["pro"].organization
    for invoice in _invoice_model().objects.filter(organization=organization):
        assert invoice.issued_at.utcoffset() == timedelta(0)


def test_without_now_the_run_uses_the_clock(monkeypatch, acme, price):
    sub = _sub(acme, price)
    freeze(monkeypatch, at(2027, 3, 1))

    out, _ = _run()

    assert out.splitlines() == [_line(1, 1)]
    assert [i.period_start for i in _invoices(sub)] == [at(2027, 2, 15)]


@pytest.mark.parametrize("raw", ["yesterday", "2027-02-30T00:00:00"])
def test_invalid_now_is_a_command_error_and_bills_nothing(acme, price, raw):
    sub = _sub(acme, price)
    count = _invoice_model().objects.count()

    with pytest.raises(CommandError) as excinfo:
        _run(raw)

    assert str(excinfo.value) == f"Invalid --now value: {raw}"
    assert _invoice_model().objects.count() == count
    assert _period(sub) == ("active", at(2027, 1, 15), at(2027, 2, 15))


# --- Renewals ----------------------------------------------------------------------------------


def test_three_periods_behind_are_caught_up_one_invoice_each(acme, price):
    sub = _sub(acme, price)

    out, _ = _run("2027-04-20T00:00:00Z")

    invoices = _invoices(sub)
    starts = [at(2027, 2, 15), at(2027, 3, 15), at(2027, 4, 15)]
    assert [i.period_start for i in invoices] == starts
    assert [i.issued_at for i in invoices] == starts
    assert [i.period_end for i in invoices] == [*starts[1:], at(2027, 5, 15)]
    for invoice in invoices:
        assert invoice.status == "open" and invoice.number
        assert invoice.due_at == invoice.issued_at + timedelta(days=acme.payment_terms_days)
    assert _period(sub) == ("active", at(2027, 4, 15), at(2027, 5, 15))
    assert out.splitlines() == [_line(1, 3)]


def _single_fixture():
    org = make_org()
    price = _recurring_price(make_product(organization=org, name="Pro plan"))
    sub = make_subscription(
        org, make_customer(organization=org), price, current_period_start=at(2027, 1, 15)
    )
    return Fixture(subscriptions={"sub": sub}, prices={"pro": price})


def test_catch_up_matches_on_time_billing():
    fields = ("period_start", "period_end", "issued_at", "due_at", "total", "line_description")
    reference = reference_snapshot(_single_fixture, "2027-04-20T00:00:00Z", fields)

    fixture = _single_fixture()
    for now in ("2027-02-15T00:00:00Z", "2027-03-15T00:00:00Z", "2027-04-15T00:00:00Z"):
        _run(now)

    assert snapshot(fixture, fields) == reference
    invoices = _invoices(fixture.subscriptions["sub"])
    assert len(invoices) == 3
    assert invoices[0].lines.get().description == "Pro plan (2027-02-15 – 2027-03-15)"


def test_not_due_and_canceled_subscriptions_are_untouched(acme, price):
    not_due = _sub(acme, price, start=at(2027, 2, 10))  # ends 2027-03-10
    canceled = _sub(acme, price, status="canceled")  # ended 2027-02-15

    out, _ = _run("2027-03-01T00:00:00Z")

    assert _invoices(not_due) == [] and _invoices(canceled) == []
    assert _period(not_due) == ("active", at(2027, 2, 10), at(2027, 3, 10))
    assert _period(canceled) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    assert out.splitlines() == [_line()]


def test_archived_customer_is_still_billed(acme, price, customer):
    sub = _sub(acme, price, customer=customer)
    customer.archived_at = CREATED
    customer.save(update_fields=["archived_at"])

    out, err = _run("2027-02-20T00:00:00Z")

    assert out.splitlines() == [_line(1, 1)]
    assert err == ""
    [invoice] = _invoices(sub)
    assert (invoice.status, invoice.period_start) == ("open", at(2027, 2, 15))
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))


def test_deactivated_price_and_product_are_still_billed(acme, product, price):
    sub = _sub(acme, price)
    price.active = False
    price.save(update_fields=["active"])
    product.active = False
    product.save(update_fields=["active"])

    out, _ = _run("2027-02-20T00:00:00Z")

    [invoice] = _invoices(sub)
    line = invoice.lines.get()
    assert (line.price_id, line.unit_amount) == (price.pk, price.unit_amount)
    assert (invoice.status, invoice.total) == ("open", 1000)
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))
    assert out.splitlines() == [_line(1, 1)]


# --- Refusals ----------------------------------------------------------------------------------


def test_refusal_reason_checks_in_order(acme, price):
    billing, messages = _billing(), _messages()
    sub = _sub(acme, price)
    beta = make_org()
    beta_price = _recurring_price(make_product(organization=beta))
    beta_one_off = make_price(make_product(organization=beta), type="one_off")
    beta_customer = make_customer(organization=beta)

    def fresh(**changes):
        instance = (
            _subscription_model()
            .objects.select_related("organization", "customer", "price__product")
            .get(pk=sub.pk)
        )
        for name, value in changes.items():
            target, _, attr = name.rpartition("__")
            setattr(getattr(instance, target) if target else instance, attr, value)
        return instance

    bad_interval = messages.REASON_BAD_INTERVAL.format(price_id=price.pk)
    assert billing.refusal_reason(fresh()) is None
    assert billing.refusal_reason(fresh(price__type="one_off")) == bad_interval
    assert billing.refusal_reason(fresh(price__interval="week")) == bad_interval
    assert billing.refusal_reason(fresh(price__interval_count=0)) == bad_interval
    assert billing.refusal_reason(fresh(price=beta_price)) == messages.REASON_OTHER_ORG
    assert billing.refusal_reason(fresh(customer=beta_customer)) == messages.REASON_OTHER_ORG
    for day in (0, 32):
        expected = messages.REASON_ANCHOR_RANGE.format(day=day)
        assert billing.refusal_reason(fresh(billing_anchor_day=day)) == expected
    assert billing.refusal_reason(
        fresh(current_period_end=at(2027, 2, 20))
    ) == messages.REASON_PERIOD_MISMATCH.format(end=at(2027, 2, 20).isoformat())
    # The first failing check decides.
    assert billing.refusal_reason(
        fresh(price=beta_one_off, billing_anchor_day=0)
    ) == messages.REASON_BAD_INTERVAL.format(price_id=beta_one_off.pk)
    assert (
        billing.refusal_reason(fresh(price=beta_price, billing_anchor_day=0))
        == messages.REASON_OTHER_ORG
    )
    assert billing.refusal_reason(
        fresh(billing_anchor_day=32, current_period_end=at(2027, 2, 20))
    ) == messages.REASON_ANCHOR_RANGE.format(day=32)


def test_subscription_moved_to_a_one_off_price_is_not_billed(acme, product, price):
    first = _sub(acme, price)
    second = _sub(acme, price)
    one_off = make_price(product, type="one_off")
    _subscription_model().objects.filter(pk=first.pk).update(price=one_off)
    audit_count = _rows(first).count()
    before = _period(first)

    out, err = _run("2027-02-20T00:00:00Z")

    reason = f"price {one_off.pk} is not a recurring price with a valid interval"
    assert err.splitlines() == [f"run_billing: subscription {first.pk} not billed: {reason}"]
    assert _invoices(first) == []
    assert _rows(first).count() == audit_count
    assert _period(first) == before
    assert [i.period_start for i in _invoices(second)] == [at(2027, 2, 15)]
    assert out.splitlines() == [_line(1, 1)]

    # A later run checks it again and reports it again.
    _, err = _run("2027-02-20T00:00:00Z")
    assert len(_not_billed_lines(err, first)) == 1
    assert _invoices(first) == []


def test_subscription_with_a_mismatched_period_end_is_not_billed(acme, price):
    sub = _sub(acme, price)  # anchor 15
    _subscription_model().objects.filter(pk=sub.pk).update(current_period_end=at(2027, 2, 20))

    out, err = _run("2027-03-01T00:00:00Z")

    reason = f"current_period_end {at(2027, 2, 20).isoformat()} does not match the period rules"
    assert err.splitlines() == [f"run_billing: subscription {sub.pk} not billed: {reason}"]
    assert _invoices(sub) == []
    assert _period(sub) == ("active", at(2027, 1, 15), at(2027, 2, 20))
    assert out.splitlines() == [_line()]


def test_cancel_at_period_end_is_applied_before_the_refusal_checks(acme, product, price):
    sub = _sub(acme, price)
    one_off = make_price(product, type="one_off")
    _subscription_model().objects.filter(pk=sub.pk).update(price=one_off, cancel_at_period_end=True)

    out, err = _run("2027-02-20T00:00:00Z")

    assert err == ""
    assert _period(sub) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    assert _invoices(sub) == []
    assert out.splitlines() == [_line(canceled=1)]


def test_django_admin_cannot_stop_or_reprice_billing(
    root_client, admin_client, acme, customer, price
):
    beta = make_org()
    created = admin_client.post(LIST, {"customer": customer.pk, "price": price.pk})
    assert created.status_code == 201, created.content
    sub = _subscription_model().objects.get(pk=created.json()["id"])
    [first] = _invoices(sub)
    first_line = model_to_dict(first.lines.get())
    assert (first.total, first.currency) == (1000, "USD")
    price_before = model_to_dict(type(price).objects.get(pk=price.pk))

    price_url = f"/admin/catalog/price/{price.pk}/change/"
    data = _admin_page_data(root_client, price_url)
    data.update({"type": "one_off", "interval": "year", "interval_count": "3",
                 "currency": "EUR", "unit_amount": "1200",
                 "organization": str(beta.pk)})  # fmt: skip
    assert root_client.post(price_url, data).status_code == 302
    customer_url = f"/admin/customers/customer/{customer.pk}/change/"
    data = _admin_page_data(root_client, customer_url)
    data["organization"] = str(beta.pk)
    assert root_client.post(customer_url, data).status_code == 302

    assert model_to_dict(type(price).objects.get(pk=price.pk)) == price_before
    assert type(customer).objects.get(pk=customer.pk).organization_id == acme.pk

    out, err = _run("2027-02-20T00:00:00Z")

    assert "not billed:" not in err
    first_again, renewal = _invoices(sub)
    assert first_again.total == 1000
    assert model_to_dict(first_again.lines.get()) == first_line
    assert (renewal.period_start, renewal.total, renewal.currency) == (
        at(2027, 2, 15), 1000, "USD",
    )  # fmt: skip
    line = renewal.lines.get()
    assert (line.unit_amount, line.price_id) == (1000, price.pk)
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))
    assert out.splitlines() == [_line(1, 1)]


# --- Cancels -----------------------------------------------------------------------------------


def test_cancel_scheduled_through_the_api_is_applied_by_the_run(admin_client, acme, price):
    sub = _sub(acme, price)
    response = admin_client.post(f"{LIST}{sub.pk}/cancel/")
    assert response.status_code == 200, response.content
    count = len(_invoices(sub))

    out, _ = _run("2027-02-20T00:00:00Z")

    assert _period(sub) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    assert len(_invoices(sub)) == count
    assert out.splitlines() == [_line(canceled=1)]
    rows = list(_rows(sub, "subscription.canceled"))
    assert [(r.actor_id, r.from_state, r.to_state) for r in rows] == [(None, "active", "canceled")]
    assert not _rows(sub, "subscription.renewed").exists()


def test_price_change_on_a_subscription_scheduled_to_cancel_bills_nothing(
    admin_client, acme, product, price
):
    sub = _sub(acme, price)
    other = _recurring_price(product, unit_amount=1500)
    patched = admin_client.patch(f"{LIST}{sub.pk}/", {"price": other.pk})
    assert patched.status_code == 200, patched.content
    assert patched.json()["price"] == other.pk
    assert admin_client.post(f"{LIST}{sub.pk}/cancel/").status_code == 200

    out, _ = _run("2027-02-20T00:00:00Z")

    assert _rows(sub, "subscription.price_changed").count() == 1
    assert _period(sub) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    assert _invoices(sub) == []
    assert out.splitlines() == [_line(canceled=1)]


# --- Earlier blocks' guarantees under a run ----------------------------------------------------


def test_client_sent_subscription_link_does_not_block_the_run(root_client, acme, customer, price):
    sub = _sub(acme, price, customer=customer)
    start, end = at(2027, 2, 15), at(2027, 3, 15)
    member = client_for(make_membership(organization=acme, role="member").user)
    sent = {"subscription": sub.pk, "period_start": start.isoformat(),
            "period_end": end.isoformat()}  # fmt: skip
    created = member.post(INVOICES, {"customer": customer.pk, "currency": "USD", **sent})
    assert created.status_code == 201, created.content
    draft = make_invoice(organization=acme, customer=customer)
    assert member.patch(f"{INVOICES}{draft.pk}/", sent).status_code == 200
    admin_sent = {**sent, "period_start_0": "2027-02-15", "period_start_1": "00:00:00",
                  "period_end_0": "2027-03-15", "period_end_1": "00:00:00"}  # fmt: skip
    other_draft = make_invoice(organization=acme, customer=customer)
    form = {k: v for k, v in model_to_dict(other_draft).items() if v is not None}
    count = _invoice_model().objects.count()
    # Invoice admin is view-only: both posts must be refused, not re-rendered as a 200 form.
    changed = root_client.post(
        f"/admin/invoicing/invoice/{other_draft.pk}/change/", {**form, **admin_sent}
    )
    assert changed.status_code == 403, changed.content
    added = root_client.post(
        "/admin/invoicing/invoice/add/",
        {"organization": acme.pk, "customer": customer.pk, "currency": "USD",
         "status": "draft", "discount_percent": "0", **admin_sent},
    )  # fmt: skip
    assert added.status_code == 403, added.content
    assert _invoice_model().objects.count() == count
    assert _invoices(sub) == []

    out, _ = _run("2027-02-20T00:00:00Z")

    assert [(i.period_start, i.status) for i in _invoices(sub)] == [(start, "open")]
    assert out.splitlines() == [_line(1, 1)]


def test_cancel_with_a_stale_instance_keeps_the_period_the_run_wrote(acme, price):
    sub = _sub(acme, price)
    stale = _subscription_model().objects.get(pk=sub.pk)
    _run("2027-03-20T00:00:00Z")

    require("subscriptions.services").cancel_subscription(
        subscription=stale, at_period_end=False, actor=None, require_role=None
    )

    assert _period(sub) == ("canceled", at(2027, 3, 15), at(2027, 4, 15))


# --- Audit and time zones ----------------------------------------------------------------------


def test_renewals_are_audited_with_a_null_actor(acme, price):
    sub = _sub(acme, price)

    _run("2027-03-20T00:00:00Z")

    renewed = _rows(sub, "subscription.renewed").order_by("id")
    starts = [at(2027, 1, 15), at(2027, 2, 15), at(2027, 3, 15)]
    assert [(r.actor_id, r.from_state, r.to_state) for r in renewed] == [
        (None, starts[0].isoformat(), starts[1].isoformat()),
        (None, starts[1].isoformat(), starts[2].isoformat()),
    ]
    invoice_ids = [i.pk for i in _invoices(sub)]
    assert len(invoice_ids) == 2
    finalized = _finalized_rows(invoice_ids)
    assert sorted(r.object_id for r in finalized) == sorted(invoice_ids)
    assert {(r.actor_id, r.from_state, r.to_state) for r in finalized} == {(None, "draft", "open")}


def test_subscription_and_invoice_datetimes_are_aware_utc(admin_client, customer, price):
    created = admin_client.post(LIST, {"customer": customer.pk, "price": price.pk})
    assert created.status_code == 201, created.content

    _run("2027-02-20T00:00:00Z")

    sub = _subscription_model().objects.get(pk=created.json()["id"])
    invoices = _invoices(sub)
    assert len(invoices) == 2
    values = [sub.current_period_start, sub.current_period_end]
    for invoice in invoices:
        values += [invoice.period_start, invoice.period_end, invoice.issued_at, invoice.due_at]
    for value in values:
        assert value.tzinfo is not None and value.utcoffset() == timedelta(0), value
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True


# --- Lock order and fresh reads ----------------------------------------------------------------


def test_period_takes_the_write_lock_before_the_re_read(acme, price):
    sub = _sub(acme, price)

    with CaptureQueriesContext(connection) as ctx:
        _run("2027-02-20T00:00:00Z")

    assert len(_invoices(sub)) == 1
    statements = block_statements(ctx)
    assert statements, "the period must run inside its own transaction block"
    assert statements[0].startswith('UPDATE "subscriptions_subscription"'), statements[0]
    reads = [
        i for i, sql in enumerate(statements)
        if sql.startswith("SELECT") and 'FROM "subscriptions_subscription"' in sql
    ]  # fmt: skip
    assert reads and min(reads) > 0


def test_subscription_canceled_after_the_run_listed_it_is_not_billed(monkeypatch, acme, price):
    sub = _sub(acme, price)
    services = require("subscriptions.services")
    fired = []

    def cancel(subscription_id, **_):
        if not fired:
            fired.append(subscription_id)
            services.cancel_subscription(
                subscription=sub, at_period_end=False, actor=None, require_role=None
            )

    _install_hook(monkeypatch, cancel)

    out, _ = _run("2027-02-20T00:00:00Z")

    assert fired == [sub.pk]
    assert _invoices(sub) == []
    assert not _rows(sub, "subscription.renewed").exists()
    assert _rows(sub, "subscription.canceled").count() == 1
    assert _period(sub) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    assert out.splitlines() == [_line()]


def test_period_billed_by_another_writer_after_listing_is_skipped(monkeypatch, acme, price):
    billing = _billing()
    sub = _sub(acme, price)
    now = at(2027, 2, 20)
    outcomes = []

    def bill_first(subscription_id, **_):
        if not outcomes:
            outcomes.append(
                billing.bill_next_period(
                    subscription_id=subscription_id, now=now, expected_start=at(2027, 2, 15)
                )
            )

    _install_hook(monkeypatch, bill_first)

    out, _ = _run("2027-02-20T00:00:00Z")

    assert [o.kind for o in outcomes] == [billing.OutcomeKind.BILLED]
    assert out.splitlines() == [_line(skipped=1)]
    assert [i.period_start for i in _invoices(sub)] == [at(2027, 2, 15)]
    assert _rows(sub, "subscription.renewed").count() == 1
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))


def test_bill_next_period_outcomes(acme, product, price):
    billing = _billing()
    kinds = billing.OutcomeKind
    now = at(2027, 2, 20)
    due = _sub(acme, price)
    not_due = _sub(acme, price, start=at(2027, 2, 10))
    canceled = _sub(acme, price, status="canceled")
    scheduled = _sub(acme, price, cancel_at_period_end=True)
    refused = _sub(acme, price)
    one_off = make_price(product, type="one_off")
    _subscription_model().objects.filter(pk=refused.pk).update(price=one_off)

    def bill(sub, expected):
        return billing.bill_next_period(subscription_id=sub.pk, now=now, expected_start=expected)

    assert bill(canceled, at(2027, 2, 15)).kind == kinds.NOT_ACTIVE
    assert bill(not_due, at(2027, 3, 10)).kind == kinds.NOT_DUE
    skipped = bill(due, at(2027, 1, 15))
    assert (skipped.kind, skipped.current_period_end) == (kinds.SKIPPED_ALREADY_BILLED,
                                                          at(2027, 2, 15))  # fmt: skip
    assert _invoices(due) == []
    billed = bill(due, at(2027, 2, 15))
    assert (billed.kind, billed.current_period_end) == (kinds.BILLED, at(2027, 3, 15))
    assert [i.period_start for i in _invoices(due)] == [at(2027, 2, 15)]
    assert bill(scheduled, at(2027, 2, 15)).kind == kinds.CANCELED
    assert _period(scheduled) == ("canceled", at(2027, 1, 15), at(2027, 2, 15))
    outcome = bill(refused, at(2027, 2, 15))
    assert (outcome.kind, outcome.reason) == (
        kinds.REFUSED, _messages().REASON_BAD_INTERVAL.format(price_id=one_off.pk),
    )  # fmt: skip
    assert _invoices(refused) == [] and _invoices(not_due) == [] and _invoices(canceled) == []


# --- Failures ----------------------------------------------------------------------------------


def test_earlier_periods_survive_a_later_failure(monkeypatch, acme, price):
    invoicing_services = require("invoicing.services")
    real = invoicing_services.finalize_invoice
    sub = _sub(acme, price)

    def finalize(invoice, **kw):
        if invoice.period_start == at(2027, 3, 15):
            raise RuntimeError("disk full")
        return real(invoice, **kw)

    monkeypatch.setattr(invoicing_services, "finalize_invoice", finalize)

    with pytest.raises(RuntimeError, match="disk full"):
        _run("2027-03-20T00:00:00Z")

    [invoice] = _invoices(sub)
    assert (invoice.period_start, invoice.status) == (at(2027, 2, 15), "open")
    assert invoice.number
    assert _finalized_rows([invoice.pk]).count() == 1
    assert _audit_model().objects.filter(action="invoice.finalized").count() == 1
    renewed = _rows(sub, "subscription.renewed")
    assert [(r.from_state, r.to_state) for r in renewed] == [
        (at(2027, 1, 15).isoformat(), at(2027, 2, 15).isoformat())
    ]
    assert _period(sub) == ("active", at(2027, 2, 15), at(2027, 3, 15))


def test_transition_refusal_from_finalize_ends_the_run(monkeypatch, acme, price):
    invoicing_services = require("invoicing.services")
    conflict = require("invoicing.exceptions").InvoiceStateConflict
    message = "Cannot finalize an invoice with status 'open'."
    first = _sub(acme, price)
    second = _sub(acme, price)

    def finalize(invoice, **kw):
        raise conflict(message)

    monkeypatch.setattr(invoicing_services, "finalize_invoice", finalize)

    with pytest.raises(conflict) as excinfo:
        _run("2027-02-20T00:00:00Z")

    assert str(excinfo.value) == message
    for sub in (first, second):
        assert _invoices(sub) == []
        assert not _rows(sub, "subscription.renewed").exists()
        assert _period(sub) == ("active", at(2027, 1, 15), at(2027, 2, 15))
    assert not _audit_model().objects.filter(action="invoice.finalized").exists()


# --- Summary -----------------------------------------------------------------------------------


def test_summary_line_counts_every_outcome_once(monkeypatch, acme, price):
    billing = _billing()
    now = at(2027, 3, 20)
    two = _sub(acme, price)  # 2027-02-15 and 2027-03-15 due
    one = _sub(acme, price, start=at(2027, 2, 15))  # 2027-03-15 due
    _sub(acme, price, start=at(2027, 2, 10), cancel_at_period_end=True)
    raced = _sub(acme, price, start=at(2027, 2, 18))  # 2027-03-18 due, billed by the hook
    fired = []

    def bill_raced(subscription_id, **_):
        if subscription_id == raced.pk and not fired:
            fired.append(
                billing.bill_next_period(
                    subscription_id=raced.pk, now=now, expected_start=at(2027, 3, 18)
                )
            )

    _install_hook(monkeypatch, bill_raced)

    out, err = _run("2027-03-20T00:00:00Z")

    assert out.splitlines() == [_line(2, 3, 1, 1)]
    assert err == ""
    assert (len(_invoices(two)), len(_invoices(one)), len(_invoices(raced))) == (2, 1, 1)
