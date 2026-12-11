"""Every invoicing API write answers 409 when SQLite's write lock cannot be taken in time.

Later blocks append their operations' cases to `CASES`.
"""

from decimal import Decimal

import pytest
from django.apps import apps
from django.db import OperationalError

from tests.api import client_for
from tests.factories import make_customer, make_invoice, make_membership, make_org
from tests.support import require

pytestmark = pytest.mark.django_db

LOCKED = {"detail": "The invoice is being changed by another request. Try again."}
INVOICE_FIELDS = (
    "status", "number", "customer_id", "currency", "discount_percent", "subtotal", "discount",
    "tax", "total", "amount_paid", "amount_credited", "amount_refunded", "issued_at", "due_at",
)  # fmt: skip
LINE_FIELDS = (
    "invoice_id", "description", "quantity", "unit_amount", "price_id", "tax_rate", "subtotal",
    "discount", "tax", "total",
)  # fmt: skip


def _draft_with_line(org):
    invoice = make_invoice(organization=org, currency="EUR", subtotal=1000, total=1000)
    require("invoicing.models").LineItem.objects.create(
        invoice=invoice, description="Consulting", quantity=1, unit_amount=1000,
        subtotal=1000, total=1000,
    )  # fmt: skip
    return invoice


def _invoice_create(org):
    customer = make_customer(organization=org)
    return "post", f"/api/orgs/{org.slug}/invoices/", {"customer": customer.pk, "currency": "EUR"}


def _draft_patch(org):
    draft = _draft_with_line(org)
    other = make_customer(organization=org)
    url = f"/api/orgs/{org.slug}/invoices/{draft.pk}/"
    return "patch", url, {"customer": other.pk, "discount_percent": "50"}


def _draft_delete(org):
    draft = _draft_with_line(org)
    return "delete", f"/api/orgs/{org.slug}/invoices/{draft.pk}/", None


def _line_create(org):
    draft = _draft_with_line(org)
    url = f"/api/orgs/{org.slug}/invoice-lines/"
    payload = {"invoice": draft.pk, "description": "Extra", "quantity": 1, "unit_amount": 500}
    return "post", url, payload


def _line_edit(org):
    line = _draft_with_line(org).lines.get()
    return "patch", f"/api/orgs/{org.slug}/invoice-lines/{line.pk}/", {"quantity": 3}


def _line_delete(org):
    line = _draft_with_line(org).lines.get()
    return "delete", f"/api/orgs/{org.slug}/invoice-lines/{line.pk}/", None


def _finalize(org):
    draft = _draft_with_line(org)
    return "post", f"/api/orgs/{org.slug}/invoices/{draft.pk}/finalize/", None


def _open_invoice(org):
    invoice = _draft_with_line(org)
    invoice.status, invoice.number = "open", "INV-000002"
    invoice.save(update_fields=["status", "number"])
    return invoice


def _void(org):
    return "post", f"/api/orgs/{org.slug}/invoices/{_open_invoice(org).pk}/void/", None


def _mark_uncollectible(org):
    invoice = _open_invoice(org)
    return "post", f"/api/orgs/{org.slug}/invoices/{invoice.pk}/mark-uncollectible/", None


def _payment(org):
    payload = {"invoice": _open_invoice(org).pk, "amount": 100, "method": "card"}
    return "post", f"/api/orgs/{org.slug}/payments/", payload


def _refund(org):
    from tests.factories import make_payment

    payment = make_payment(invoice=_open_invoice(org), amount=1000)
    payload = {"payment": payment.pk, "amount": 100, "reason": "Duplicate charge"}
    return "post", f"/api/orgs/{org.slug}/refunds/", payload


def _credit_note(org):
    payload = {"invoice": _open_invoice(org).pk, "amount": 100, "reason": "Goodwill"}
    return "post", f"/api/orgs/{org.slug}/credit-notes/", payload


# (builder, minimum role): builder(org) -> (method, url, payload)
CASES = [
    pytest.param(_invoice_create, "member", id="invoice-create"),
    pytest.param(_draft_patch, "member", id="draft-patch"),
    pytest.param(_draft_delete, "member", id="draft-delete"),
    pytest.param(_line_create, "member", id="line-create"),
    pytest.param(_line_edit, "member", id="line-edit"),
    pytest.param(_line_delete, "member", id="line-delete"),
    pytest.param(_finalize, "admin", id="finalize"),
    pytest.param(_void, "admin", id="void"),
    pytest.param(_mark_uncollectible, "admin", id="mark-uncollectible"),
    pytest.param(_payment, "member", id="payment"),
    pytest.param(_refund, "admin", id="refund"),
    pytest.param(_credit_note, "admin", id="credit-note"),
]


def _snapshot():
    invoicing_models = require("invoicing.models")
    counts = {
        model._meta.label: model.objects.count()
        for label in ("invoicing", "payments")
        if apps.is_installed(label)
        for model in apps.get_app_config(label).get_models()
    }
    invoices = list(
        invoicing_models.Invoice.objects.order_by("pk").values_list("pk", *INVOICE_FIELDS)
    )
    lines = list(invoicing_models.LineItem.objects.order_by("pk").values_list("pk", *LINE_FIELDS))
    audit = require("audit.models").AuditLog.objects.count()
    return counts, invoices, lines, audit


@pytest.mark.parametrize(("build", "role"), CASES)
def test_locked_database_gives_409(monkeypatch, build, role):
    locking = require("tenancy.locking")
    org = make_org(name="Acme", slug="acme")
    make_invoice(
        organization=org, status="open", number="INV-000001", discount_percent=Decimal("5")
    )
    method, url, payload = build(org)
    client = client_for(make_membership(organization=org, role=role).user)
    before = _snapshot()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    if payload is None:
        response = getattr(client, method)(url)
    else:
        response = getattr(client, method)(url, payload)

    assert response.status_code == 409, response.content
    assert response.json() == LOCKED
    assert _snapshot() == before


def test_cases_cover_the_twelve_operations_and_the_six_invoicing_tables():
    counts, _, _, _ = _snapshot()

    assert len(CASES) == 12
    assert set(counts) == {
        "invoicing.Invoice", "invoicing.LineItem", "invoicing.InvoiceSequence",
        "payments.Payment", "payments.Refund", "payments.CreditNote",
    }  # fmt: skip
