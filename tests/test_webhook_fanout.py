"""Webhook fan-out: each audited event of the 13 types writes one pending delivery per active,
subscribed endpoint of its organization, in the audit row's transaction."""

import json
from datetime import UTC, datetime
from io import StringIO

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext
from rest_framework.renderers import JSONRenderer
from rest_framework.serializers import DateTimeField

from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
    make_user,
    make_webhook_delivery,
    make_webhook_endpoint,
)
from tests.support import require

pytestmark = pytest.mark.django_db

# Copied from the spec: the closed list, in stored order.
EVENT_TYPES = (
    "invoice.finalized",
    "invoice.paid",
    "invoice.voided",
    "invoice.marked_uncollectible",
    "payment.created",
    "refund.created",
    "credit_note.created",
    "subscription.created",
    "subscription.renewed",
    "subscription.canceled",
    "membership.created",
    "membership.updated",
    "membership.deleted",
)
PAYLOAD_KEYS = {"type", "created_at", "organization", "data"}


def _models():
    return require("webhooks.models")


def _deliveries():
    return _models().WebhookDelivery.objects


def _audit_model():
    return require("audit.models").AuditLog


def _record_event():
    return require("audit.services").record_event


def _rendered(data):
    return json.loads(JSONRenderer().render(data))


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def beta():
    return make_org(name="Beta", slug="beta")


@pytest.fixture
def owner(acme):
    return make_membership(organization=acme, role="owner").user


def _draft(org):
    invoice = make_invoice(organization=org, customer=make_customer(organization=org))
    make_line(invoice=invoice, unit_amount=1000)
    return invoice


def _open(org, owner):
    draft = _draft(org)
    require("invoicing.services").finalize_invoice(draft, actor=owner)
    return type(draft).objects.get(pk=draft.pk)


def _monthly(org):
    return make_price(
        make_product(organization=org), type="recurring", interval="month", interval_count=1
    )


def _prepare(event_type, acme, owner):
    """Build the records `event_type`'s action needs and return the call that triggers it."""
    invoicing = require("invoicing.services")
    payments = require("payments.services")
    subscriptions = require("subscriptions.services")
    tenancy = require("tenancy.services")

    if event_type == "invoice.finalized":
        draft = _draft(acme)
        return lambda: invoicing.finalize_invoice(draft, actor=owner)
    if event_type == "invoice.paid":
        inv = _open(acme, owner)
        return lambda: payments.record_payment(
            invoice=inv, amount=inv.amount_due, method="card", actor=owner
        )
    if event_type == "invoice.voided":
        inv = _open(acme, owner)
        return lambda: invoicing.void_invoice(invoice=inv, actor=owner)
    if event_type == "invoice.marked_uncollectible":
        inv = _open(acme, owner)
        return lambda: invoicing.mark_uncollectible(invoice=inv, actor=owner)
    if event_type == "payment.created":
        inv = _open(acme, owner)
        return lambda: payments.record_payment(invoice=inv, amount=100, method="card", actor=owner)
    if event_type == "refund.created":
        inv = _open(acme, owner)
        p = payments.record_payment(invoice=inv, amount=500, method="card", actor=owner)
        return lambda: payments.record_refund(payment=p, amount=50, reason="r", actor=owner)
    if event_type == "credit_note.created":
        inv = _open(acme, owner)
        return lambda: payments.issue_credit_note(invoice=inv, amount=100, reason="r", actor=owner)
    if event_type == "subscription.created":
        c, monthly = make_customer(organization=acme), _monthly(acme)
        return lambda: subscriptions.create_subscription(
            organization=acme, customer_id=c.pk, price_id=monthly.pk, actor=owner
        )
    if event_type == "subscription.renewed":
        make_subscription(
            acme,
            make_customer(organization=acme),
            _monthly(acme),
            current_period_start=datetime(2026, 1, 15, tzinfo=UTC),
        )
        return lambda: call_command(
            "run_billing", "--now=2026-02-20T00:00:00Z", stdout=StringIO(), stderr=StringIO()
        )
    if event_type == "subscription.canceled":
        s = make_subscription(acme, make_customer(organization=acme), _monthly(acme))
        return lambda: subscriptions.cancel_subscription(
            subscription=s, at_period_end=False, actor=owner
        )
    if event_type == "membership.created":
        u = make_user()
        return lambda: tenancy.create_membership(
            organization=acme, actor=owner, username=u.username, role="member"
        )
    if event_type == "membership.updated":
        m = make_membership(organization=acme, role="member")
        return lambda: tenancy.update_membership(membership=m, actor=owner, data={"role": "viewer"})
    if event_type == "membership.deleted":
        m = make_membership(organization=acme, role="member")
        return lambda: tenancy.delete_membership(membership=m, actor=owner)
    raise AssertionError(f"No action for {event_type}")


# --- setup and model rules ---


def test_app_is_installed_after_subscriptions_and_the_check_is_clean():
    apps = list(settings.INSTALLED_APPS)
    assert apps.index("webhooks") == apps.index("subscriptions") + 1

    call_command("check", fail_level="WARNING")


def test_event_types_are_the_closed_list_in_order():
    events = require("webhooks.events")
    assert isinstance(events.EVENT_TYPES, tuple)
    assert events.EVENT_TYPES == EVENT_TYPES


def test_models_store_the_specified_defaults_and_names(acme):
    models = _models()
    assert {s.value for s in models.DeliveryStatus} == {"pending", "succeeded", "failed"}
    assert models.DeliveryStatus.PENDING == "pending"

    endpoint = models.WebhookEndpoint.objects.create(
        organization=acme, url="https://example.com/a", signing_secret="s"
    )
    endpoint.refresh_from_db()
    assert endpoint.event_types == []
    assert endpoint.active is True
    assert endpoint.created_at is not None
    assert str(endpoint) == f"https://example.com/a (org {acme.pk})"

    delivery = models.WebhookDelivery.objects.create(
        endpoint=endpoint, event_type="invoice.paid", payload={"type": "invoice.paid"}
    )
    delivery.refresh_from_db()
    assert (delivery.status, delivery.attempts, delivery.next_attempt_at, delivery.last_error) == (
        "pending",
        0,
        None,
        "",
    )
    assert str(delivery) == f"invoice.paid -> endpoint {endpoint.pk} (pending)"


def test_each_endpoint_gets_its_own_signing_secret():
    first, second = make_webhook_endpoint(), make_webhook_endpoint()
    first.refresh_from_db()
    second.refresh_from_db()

    assert first.signing_secret and second.signing_secret
    assert first.signing_secret != second.signing_secret
    secret = require("webhooks.services").generate_signing_secret()
    assert isinstance(secret, str) and len(secret) == 43  # token_urlsafe(32)


def test_endpoint_with_a_delivery_cannot_be_deleted():
    delivery = make_webhook_delivery()
    endpoint = delivery.endpoint

    with pytest.raises(ProtectedError), transaction.atomic():
        endpoint.delete()

    assert type(endpoint).objects.filter(pk=endpoint.pk).exists()
    assert _deliveries().filter(pk=delivery.pk).exists()


def test_organization_with_an_endpoint_delivery_cannot_be_deleted():
    org = make_org()
    endpoint = make_webhook_endpoint(organization=org)
    delivery = make_webhook_delivery(endpoint=endpoint)

    with pytest.raises(ProtectedError), transaction.atomic():
        org.delete()

    assert type(org).objects.filter(pk=org.pk).exists()
    assert type(endpoint).objects.filter(pk=endpoint.pk).exists()
    assert _deliveries().filter(pk=delivery.pk).exists()


# --- fan-out ---


@pytest.mark.parametrize("event_type", EVENT_TYPES)
def test_each_of_the_13_event_types_fans_out(event_type, acme, beta, owner):
    trigger = _prepare(event_type, acme, owner)
    subscribed = [
        make_webhook_endpoint(organization=acme, event_types=[event_type]) for _ in range(2)
    ]
    inactive = make_webhook_endpoint(organization=acme, event_types=[event_type], active=False)
    decoy_type = "refund.created" if event_type.startswith("membership.") else "membership.deleted"
    decoy = make_webhook_endpoint(organization=acme, event_types=[decoy_type])
    foreign = make_webhook_endpoint(organization=beta, event_types=[event_type])
    last_audit_id = _audit_model().objects.order_by("-id").values_list("id", flat=True).first() or 0

    trigger()

    rows = list(
        _audit_model().objects.filter(id__gt=last_audit_id, organization=acme, action=event_type)
    )
    assert len(rows) == 1, rows
    for endpoint in subscribed:
        deliveries = list(_deliveries().filter(endpoint=endpoint))
        assert len(deliveries) == 1, (endpoint.pk, deliveries)
        d = deliveries[0]
        assert (d.event_type, d.status, d.attempts, d.last_error) == (event_type, "pending", 0, "")
        assert set(d.payload) == PAYLOAD_KEYS
        assert d.payload["type"] == event_type
        assert d.payload["organization"] == "acme"
        assert d.payload["data"] == rows[0].data
        assert d.payload["created_at"] == DateTimeField().to_representation(rows[0].created_at)
    for endpoint in (inactive, decoy, foreign):
        assert not _deliveries().filter(endpoint=endpoint).exists(), endpoint


def test_new_delivery_is_due_at_the_time_it_was_created(monkeypatch, acme):
    t0 = datetime(2026, 3, 1, 12, 30, tzinfo=UTC)
    freeze(monkeypatch, t0)
    endpoint = make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])

    _record_event()(acme, None, "invoice.paid", make_invoice(organization=acme), "open", "paid", {})

    delivery = _deliveries().get(endpoint=endpoint)
    assert delivery.next_attempt_at == t0


def test_enqueue_deliveries_returns_the_stored_deliveries_in_endpoint_order(monkeypatch, acme):
    services = require("webhooks.services")
    assert callable(getattr(services, "enqueue_deliveries", None)), "Implement enqueue_deliveries"
    t0 = datetime(2026, 4, 2, 8, 0, tzinfo=UTC)
    freeze(monkeypatch, t0)
    endpoints = [
        make_webhook_endpoint(organization=acme, event_types=["invoice.paid"]) for _ in range(2)
    ]
    invoice = make_invoice(organization=acme)
    # Bypass record_event so the only deliveries are the ones this call makes.
    entry = _audit_model().objects.create(
        organization=acme,
        action="invoice.paid",
        object_type="invoice",
        object_id=invoice.pk,
        from_state="open",
        to_state="paid",
        data={"id": invoice.pk},
    )
    other = _audit_model().objects.create(
        organization=acme, action="customer.archived", object_type="customer", object_id=1, data={}
    )

    with CaptureQueriesContext(connection) as ctx:
        assert services.enqueue_deliveries(other) == []
    assert ctx.captured_queries == []

    created = services.enqueue_deliveries(entry)

    assert [d.endpoint_id for d in created] == [e.pk for e in endpoints]
    stored = list(_deliveries().filter(endpoint__in=endpoints).order_by("endpoint_id"))
    assert [d.endpoint_id for d in stored] == [e.pk for e in endpoints]
    for d in stored:
        assert d.next_attempt_at == t0
        assert d.payload == {
            "type": "invoice.paid",
            "created_at": DateTimeField().to_representation(entry.created_at),
            "organization": "acme",
            "data": {"id": invoice.pk},
        }


def test_run_billing_renewals_fan_out(acme):
    endpoint = make_webhook_endpoint(organization=acme, event_types=["subscription.renewed"])
    sub = make_subscription(
        acme,
        make_customer(organization=acme),
        _monthly(acme),
        current_period_start=datetime(2026, 1, 15, tzinfo=UTC),
    )
    out = StringIO()

    call_command("run_billing", "--now=2026-02-20T00:00:00Z", stdout=out, stderr=StringIO())

    assert "subscriptions_billed=1 invoices_created=1" in out.getvalue()
    deliveries = list(_deliveries().filter(endpoint=endpoint))
    assert len(deliveries) == 1
    assert (deliveries[0].event_type, deliveries[0].status) == ("subscription.renewed", "pending")
    row = _audit_model().objects.get(action="subscription.renewed", object_id=sub.pk)
    assert row.actor_id is None
    assert deliveries[0].payload["data"] == row.data


def test_payload_for_a_finalized_invoice(acme, owner):
    endpoint = make_webhook_endpoint(organization=acme, event_types=["invoice.finalized"])
    draft = _draft(acme)

    require("invoicing.services").finalize_invoice(draft, actor=owner)

    fresh = type(draft).objects.get(pk=draft.pk)
    row = _audit_model().objects.get(action="invoice.finalized", object_id=draft.pk)
    serializer = require("invoicing.serializers").InvoiceReadSerializer
    payload = _deliveries().get(endpoint=endpoint).payload
    assert set(payload) == PAYLOAD_KEYS
    assert payload["type"] == "invoice.finalized"
    assert payload["organization"] == "acme"
    assert payload["created_at"] == DateTimeField().to_representation(row.created_at)
    assert payload["data"] == row.data == _rendered(serializer(fresh).data)


def test_payload_for_a_deleted_membership(acme, owner):
    endpoint = make_webhook_endpoint(organization=acme, event_types=["membership.deleted"])
    m = make_membership(organization=acme, role="member")
    pk = m.pk
    captured = _rendered(require("tenancy.serializers").MembershipSerializer(m).data)
    assert captured["id"] == pk

    require("tenancy.services").delete_membership(membership=m, actor=owner)

    delivery = _deliveries().get(endpoint=endpoint)
    row = _audit_model().objects.get(action="membership.deleted", organization=acme)
    assert delivery.event_type == "membership.deleted"
    assert delivery.payload["data"] == captured
    assert row.data == captured
    assert row.object_id == pk


@pytest.mark.parametrize(
    "action", ["customer.archived", "webhook_endpoint.updated", "webhook_delivery.succeeded"]
)
def test_audit_action_outside_the_list_creates_no_delivery(action, acme):
    make_webhook_endpoint(organization=acme, event_types=list(EVENT_TYPES))
    customer = make_customer(organization=acme)
    deliveries_before = _deliveries().count()

    with CaptureQueriesContext(connection) as ctx:
        _record_event()(acme, None, action, customer, "active", "archived", {})

    assert _audit_model().objects.filter(organization=acme, action=action).count() == 1
    assert _deliveries().count() == deliveries_before
    assert not any("webhooks_" in q["sql"] for q in ctx.captured_queries)


def test_organization_with_no_endpoints_gets_only_its_audit_row():
    org = make_org()
    make_webhook_endpoint(event_types=["invoice.paid"])  # another organization's endpoint
    invoice = make_invoice(organization=org)
    deliveries_before = _deliveries().count()

    _record_event()(org, None, "invoice.paid", invoice, "open", "paid", {})

    assert _audit_model().objects.filter(organization=org, action="invoice.paid").count() == 1
    assert _deliveries().count() == deliveries_before


def test_endpoint_read_comes_after_the_audit_insert(acme):
    make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])
    invoice = make_invoice(organization=acme)

    with CaptureQueriesContext(connection) as ctx:
        _record_event()(acme, None, "invoice.paid", invoice, "open", "paid", {})

    sql = [q["sql"] for q in ctx.captured_queries]
    audit_insert = next(
        i for i, s in enumerate(sql) if s.startswith('INSERT INTO "audit_auditlog"')
    )
    webhook_reads = [i for i, s in enumerate(sql) if "webhooks_webhookendpoint" in s]
    assert webhook_reads and min(webhook_reads) > audit_insert


def test_failure_after_record_event_rolls_back_both(acme):
    make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])
    invoice = make_invoice(organization=acme)
    audit_before = _audit_model().objects.count()
    deliveries_before = _deliveries().count()

    with pytest.raises(RuntimeError), transaction.atomic():
        _record_event()(acme, None, "invoice.paid", invoice, "open", "paid", {})
        assert _deliveries().count() == deliveries_before + 1
        raise RuntimeError("after record_event")

    assert _audit_model().objects.count() == audit_before
    assert _deliveries().count() == deliveries_before
