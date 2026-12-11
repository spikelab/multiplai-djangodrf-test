"""Edge cases for invoicing and payments that the main suites leave unpinned: large primary
keys compared by value, equal and lowered discounts, an over-cleared invoice, a payment
currency that sorts before the invoice's, and the read serializer accepting no input."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from tests.api import client_for
from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_price,
    make_product,
)
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

T1 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
T2 = datetime(2026, 2, 1, 9, 0, tzinfo=UTC)
# Above CPython's small-int cache (-5..256), so equal ids read twice are distinct objects.
BIG_PK = 50_001


def _models():
    return require("invoicing.models")


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="member"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _invoice_url(invoice):
    return f"/api/orgs/acme/invoices/{invoice.pk}/"


def _line_url(line):
    return f"/api/orgs/acme/invoice-lines/{line.pk}/"


# --- update_draft: customer ----------------------------------------------------------------------


def test_patch_sending_current_archived_customer_with_a_large_id_is_not_checked():
    org = _acme()
    customer = make_customer(organization=org, id=BIG_PK)
    draft = make_invoice(organization=org, customer=customer, currency="EUR")
    type(customer).objects.filter(pk=customer.pk).update(archived_at=timezone.now())
    _, client = _client(org)

    response = client.patch(_invoice_url(draft), {"customer": BIG_PK})

    assert response.status_code == 200, response.content
    assert response.json()["customer"] == BIG_PK
    assert _models().Invoice.objects.get(pk=draft.pk).customer_id == BIG_PK


# --- update_draft: discount_percent --------------------------------------------------------------


def test_patch_lowering_the_discount_applies_it_and_recalculates():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR", discount_percent=Decimal("10"))
    make_line(invoice=draft, unit_amount=1000)
    assert _models().Invoice.objects.get(pk=draft.pk).discount == 100
    _, client = _client(org)

    response = client.patch(_invoice_url(draft), {"discount_percent": "5"})

    assert response.status_code == 200, response.content
    assert response.json()["discount_percent"] == "5.00"
    fresh = _models().Invoice.objects.get(pk=draft.pk)
    assert fresh.discount_percent == Decimal("5.00")
    assert (fresh.subtotal, fresh.discount, fresh.total) == (1000, 50, 950)
    assert_invoice_consistent(draft)


def test_patch_sending_the_current_discount_saves_nothing(monkeypatch):
    org = _acme()
    freeze(monkeypatch, T1)
    draft = make_invoice(organization=org, currency="EUR", discount_percent=Decimal("10"))
    make_line(invoice=draft, unit_amount=1000)
    before = _models().Invoice.objects.get(pk=draft.pk)
    assert before.updated_at == T1
    _, client = _client(org)
    freeze(monkeypatch, T2)

    response = client.patch(_invoice_url(draft), {"discount_percent": "10.00"})

    assert response.status_code == 200, response.content
    fresh = _models().Invoice.objects.get(pk=draft.pk)
    assert fresh.discount_percent == Decimal("10.00")
    assert fresh.updated_at == T1
    assert (fresh.subtotal, fresh.discount, fresh.total) == (1000, 100, 900)


# --- update_line: price -------------------------------------------------------------------------


def test_patch_sending_current_deactivated_price_with_a_large_id_is_not_checked():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    price = make_price(
        product=make_product(organization=org), id=BIG_PK, currency="EUR", unit_amount=1999
    )
    line = make_line(invoice=draft, price=price, unit_amount=price.unit_amount)
    type(price).objects.filter(pk=price.pk).update(active=False)
    _, client = _client(org)

    response = client.patch(_line_url(line), {"price": BIG_PK, "quantity": 2})

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["price"], body["quantity"], body["unit_amount"], body["total"]) == (
        BIG_PK, 2, 1999, 3998,
    )  # fmt: skip
    assert_invoice_consistent(draft)


# --- settle_if_due ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["open", "uncollectible"])
def test_settle_if_due_leaves_an_over_cleared_invoice_alone(status):
    services = require("invoicing.services")
    org = _acme()
    actor = make_membership(organization=org, role="admin").user
    invoice = make_invoice(
        organization=org, status=status, number="INV-000001", total=500, amount_paid=800
    )
    fresh = _models().Invoice.objects.get(pk=invoice.pk)
    assert fresh.amount_due == -300

    result = services.settle_if_due(fresh, actor=actor)

    assert result.status == status
    assert _models().Invoice.objects.get(pk=invoice.pk).status == status
    audit = require("audit.models").AuditLog
    assert not audit.objects.filter(action="invoice.paid").exists()


# --- record_payment: currency -------------------------------------------------------------------


@pytest.mark.parametrize("currency", ["AUD", "CHF", "USD"])
def test_payment_in_any_other_currency_is_refused(currency):
    org = _acme()
    invoice = make_invoice(organization=org, currency="EUR")
    make_line(invoice=invoice, unit_amount=1000)
    _models().Invoice.objects.filter(pk=invoice.pk).update(status="open", number="INV-000001")
    _, client = _client(org)
    payment_model = require("payments.models").Payment

    response = client.post(
        "/api/orgs/acme/payments/",
        {"invoice": invoice.pk, "amount": 100, "method": "card", "currency": currency},
    )

    assert response.status_code == 400, response.content
    assert response.json() == {
        "currency": ["Payment currency must match the invoice currency (EUR)."]
    }
    assert payment_model.objects.count() == 0
    assert _models().Invoice.objects.get(pk=invoice.pk).amount_paid == 0


# --- InvoiceReadSerializer ---------------------------------------------------------------------


def test_invoice_read_serializer_takes_no_amount_due_input():
    serializer_class = require("invoicing.serializers").InvoiceReadSerializer

    empty = serializer_class(data={})
    sent = serializer_class(data={"amount_due": 5})

    assert empty.is_valid(), empty.errors
    assert sent.is_valid(), sent.errors
    assert "amount_due" not in sent.validated_data
