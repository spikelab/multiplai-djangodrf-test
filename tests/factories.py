"""Plain-function factories. Each call saves and returns one row, building missing parents."""

import itertools

from django.contrib.auth import get_user_model

from tests.support import require

_counter = itertools.count(1)


def _tenancy_models():
    return require("tenancy.models")


def make_user(username=None, password="pw", **kw):
    n = next(_counter)
    return get_user_model().objects.create_user(
        username=username or f"user{n}", password=password, **kw
    )


def make_org(name=None, slug=None, **kw):
    n = next(_counter)
    return _tenancy_models().Organization.objects.create(
        name=name or f"Org {n}", slug=slug or f"org-{n}", **kw
    )


def make_membership(user=None, organization=None, role="member"):
    return _tenancy_models().Membership.objects.create(
        user=user or make_user(),
        organization=organization or make_org(),
        role=role,
    )


def make_customer(organization=None, **kw):
    n = next(_counter)
    kw.setdefault("name", f"Customer {n}")
    kw.setdefault("email", f"customer{n}@example.com")
    return require("customers.models").Customer.objects.create(
        organization=organization or make_org(), **kw
    )


def make_product(organization=None, **kw):
    n = next(_counter)
    kw.setdefault("name", f"Product {n}")
    return require("catalog.models").Product.objects.create(
        organization=organization or make_org(), **kw
    )


def make_price(product=None, **kw):
    product = product or make_product()
    price_model = getattr(require("catalog.models"), "Price", None)
    assert price_model is not None, "Implement catalog.models.Price"
    kw.setdefault("currency", "USD")
    kw.setdefault("unit_amount", 1000)
    kw.setdefault("type", "one_off")
    return price_model.objects.create(organization=product.organization, product=product, **kw)


def make_invoice(organization=None, customer=None, **kw):
    if organization is None:
        organization = customer.organization if customer is not None else make_org()
    customer = customer or make_customer(organization=organization)
    kw.setdefault("currency", "USD")
    kw.setdefault("status", "draft")
    return require("invoicing.models").Invoice.objects.create(
        organization=organization, customer=customer, **kw
    )


def make_line(invoice=None, **kw):
    """A line built through `build_line`, with the invoice's totals recalculated."""
    builders = require("invoicing.builders")
    for name in ("build_line", "recalculate_totals"):
        assert callable(getattr(builders, name, None)), f"Implement invoicing.builders.{name}"
    from decimal import Decimal

    n = next(_counter)
    invoice = invoice or make_invoice()
    kw.setdefault("description", f"Line {n}")
    kw.setdefault("quantity", 1)
    kw.setdefault("unit_amount", 1000)
    kw.setdefault("tax_rate", Decimal("0"))
    line = builders.build_line(invoice=invoice, **kw)
    builders.recalculate_totals(invoice)
    invoice.refresh_from_db()
    line.refresh_from_db()
    return line


def make_payment(invoice=None, **kw):
    """A payment on `invoice` (an open invoice by default), raising its `amount_paid` with an
    `F()` update; the passed invoice is refreshed."""
    from django.db.models import F
    from django.utils import timezone

    payment_model = getattr(require("payments.models"), "Payment", None)
    assert payment_model is not None, "Implement payments.models.Payment"
    invoice = invoice or make_invoice(status="open")
    kw.setdefault("amount", 100)
    kw.setdefault("currency", invoice.currency)
    kw.setdefault("method", "card")
    kw.setdefault("received_at", timezone.now())
    payment = payment_model.objects.create(
        organization=invoice.organization, invoice=invoice, **kw
    )
    type(invoice).objects.filter(pk=invoice.pk).update(amount_paid=F("amount_paid") + kw["amount"])
    invoice.refresh_from_db()
    return payment


def make_refund(payment=None, **kw):
    """A refund of `payment` (a new payment by default), raising its invoice's `amount_refunded`
    with an `F()` update; the payment's cached invoice is refreshed."""
    from django.db.models import F

    refund_model = getattr(require("payments.models"), "Refund", None)
    assert refund_model is not None, "Implement payments.models.Refund"
    payment = payment or make_payment()
    kw.setdefault("amount", 50)
    kw.setdefault("reason", "Refund")
    refund = refund_model.objects.create(organization=payment.organization, payment=payment, **kw)
    invoice = payment.invoice
    type(invoice).objects.filter(pk=invoice.pk).update(
        amount_refunded=F("amount_refunded") + kw["amount"]
    )
    invoice.refresh_from_db()
    return refund


def make_credit_note(invoice=None, **kw):
    """A credit note on `invoice` (an open invoice by default), raising its `amount_credited`
    with an `F()` update; the passed invoice is refreshed."""
    from django.db.models import F

    credit_note_model = getattr(require("payments.models"), "CreditNote", None)
    assert credit_note_model is not None, "Implement payments.models.CreditNote"
    invoice = invoice or make_invoice(status="open")
    kw.setdefault("amount", 100)
    kw.setdefault("reason", "Credit")
    credit_note = credit_note_model.objects.create(
        organization=invoice.organization, invoice=invoice, **kw
    )
    type(invoice).objects.filter(pk=invoice.pk).update(
        amount_credited=F("amount_credited") + kw["amount"]
    )
    invoice.refresh_from_db()
    return credit_note


def make_subscription(organization, customer, price, **kw):
    """An active subscription whose first period starts now (or at `current_period_start`) and
    ends where the period rules put it for `price`."""
    from django.utils import timezone

    subscriptions = require("subscriptions.models")
    period_end = require("subscriptions.periods").period_end
    start = kw.setdefault("current_period_start", timezone.now())
    anchor = kw.setdefault("billing_anchor_day", start.day)
    if "current_period_end" not in kw:
        kw["current_period_end"] = period_end(
            start, interval=price.interval, interval_count=price.interval_count, anchor_day=anchor
        )
    kw.setdefault("status", subscriptions.SubscriptionStatus.ACTIVE)
    return subscriptions.Subscription.objects.create(
        organization=organization, customer=customer, price=price, **kw
    )


def make_webhook_endpoint(organization=None, **kw):
    n = next(_counter)
    kw.setdefault("url", f"https://example.com/hook-{n}")
    if "event_types" not in kw:
        kw["event_types"] = list(require("webhooks.events").EVENT_TYPES)
    kw.setdefault("active", True)
    if "signing_secret" not in kw:
        kw["signing_secret"] = require("webhooks.services").generate_signing_secret()
    return require("webhooks.models").WebhookEndpoint.objects.create(
        organization=organization or make_org(), **kw
    )


def make_webhook_delivery(endpoint=None, **kw):
    from django.utils import timezone

    endpoint = endpoint or make_webhook_endpoint()
    kw.setdefault("event_type", "invoice.paid")
    if "payload" not in kw:
        kw["payload"] = {
            "type": "invoice.paid",
            "created_at": "2026-01-01T00:00:00Z",
            "organization": endpoint.organization.slug,
            "data": {},
        }
    kw.setdefault("status", "pending")
    kw.setdefault("attempts", 0)
    if "next_attempt_at" not in kw:
        kw["next_attempt_at"] = timezone.now()
    kw.setdefault("last_error", "")
    return require("webhooks.models").WebhookDelivery.objects.create(endpoint=endpoint, **kw)
