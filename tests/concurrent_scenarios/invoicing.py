"""Concurrency scenarios for invoicing."""

from django.db.models import Sum

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import make_invoice, make_line, make_membership, make_org
from tests.support import require


def _admin_clients(org, n):
    return [client_for(make_membership(organization=org, role="admin").user) for _ in range(n)]


def _draft(org):
    draft = make_invoice(organization=org, currency="EUR")
    make_line(invoice=draft, quantity=1, unit_amount=1000)
    return draft


def _url(invoice):
    return f"/api/orgs/acme/invoices/{invoice.pk}/finalize/"


def _sequence(org):
    model = require("invoicing.models").InvoiceSequence
    rows = list(model.objects.filter(organization=org).values_list("last_number", flat=True))
    return len(rows), (rows[0] if rows else None)


def concurrent_finalize_two_drafts() -> dict:
    invoice_model = require("invoicing.models").Invoice
    org = make_org(name="Acme", slug="acme")
    drafts = [_draft(org), _draft(org)]
    clients = _admin_clients(org, 2)

    responses = race(
        *((lambda c=c, d=d: c.post(_url(d))) for c, d in zip(clients, drafts, strict=True))
    )

    rows, last_number = _sequence(org)
    return {
        "responses": responses,
        "numbers": list(
            invoice_model.objects.filter(pk__in=[d.pk for d in drafts]).values_list(
                "number", flat=True
            )
        ),
        "sequence_rows": rows,
        "last_number": last_number,
    }


def concurrent_finalize_same_draft() -> dict:
    invoice_model = require("invoicing.models").Invoice
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    draft = _draft(org)
    clients = _admin_clients(org, 2)

    responses = race(*((lambda c=c: c.post(_url(draft))) for c in clients))

    _, last_number = _sequence(org)
    return {
        "responses": responses,
        "numbered_invoices": invoice_model.objects.filter(
            organization=org, number__isnull=False
        ).count(),
        "finalized_rows": audit_log.objects.filter(
            action="invoice.finalized", object_type="invoice", object_id=draft.pk
        ).count(),
        "last_number": last_number,
    }


def concurrent_line_and_finalize() -> dict:
    models = require("invoicing.models")
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    draft = _draft(org)
    admin = _admin_clients(org, 1)[0]
    member = client_for(make_membership(organization=org, role="member").user)
    payload = {"invoice": draft.pk, "description": "Extra", "quantity": 1, "unit_amount": 500}

    finalize, line = race(
        lambda: admin.post(_url(draft)),
        lambda: member.post("/api/orgs/acme/invoice-lines/", payload),
    )

    fresh = models.Invoice.objects.get(pk=draft.pk)
    row = audit_log.objects.filter(
        action="invoice.finalized", object_type="invoice", object_id=draft.pk
    ).first()
    return {
        "finalize": finalize,
        "line": line,
        "status": fresh.status,
        "total": fresh.total,
        "line_count": models.LineItem.objects.filter(invoice=draft).count(),
        "line_total_sum": models.LineItem.objects.filter(invoice=draft).aggregate(t=Sum("total"))[
            "t"
        ],
        "finalized_total": row.data["total"] if row else None,
    }


def concurrent_payments() -> dict:
    invoice_model = require("invoicing.models").Invoice
    payment_model = require("payments.models").Payment
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme")
    invoice = _draft(org)
    invoice_model.objects.filter(pk=invoice.pk).update(status="open", number="INV-000001")
    members = [
        client_for(make_membership(organization=org, role="member").user) for _ in range(2)
    ]
    payload = {"invoice": invoice.pk, "amount": 600, "method": "card"}

    responses = race(*((lambda c=c: c.post("/api/orgs/acme/payments/", payload)) for c in members))

    fresh = invoice_model.objects.get(pk=invoice.pk)
    payment_ids = list(payment_model.objects.filter(invoice=invoice).values_list("pk", flat=True))
    return {
        "responses": responses,
        "status": fresh.status,
        "amount_paid": fresh.amount_paid,
        "amount_due": fresh.amount_due,
        "payment_count": len(payment_ids),
        "created_rows": audit_log.objects.filter(
            action="payment.created", object_type="payment", object_id__in=payment_ids
        ).count(),
    }
