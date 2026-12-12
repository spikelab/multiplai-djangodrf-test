"""Behaviour that needs every invoicing record at once: mixed movements, voiding with money
records, one audit row per event, roles and organization scoping across all five routes,
PROTECT on referenced records, and the factories."""

import itertools
from datetime import UTC, datetime

import pytest
from django.apps import apps
from django.db import transaction
from django.db.models import ProtectedError

from tests.api import client_for
from tests.factories import (
    make_credit_note,
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_payment,
    make_price,
    make_product,
    make_refund,
)
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}
NOT_FOUND = {"detail": "Not found."}
ROUTES = ("invoices", "invoice-lines", "payments", "refunds", "credit-notes")
STATE_FIELDS = (
    "status", "number", "issued_at", "due_at", "subtotal", "discount", "tax", "total",
    "amount_paid", "amount_credited", "amount_refunded",
)  # fmt: skip
ISSUED = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

_numbers = itertools.count(1)


def _invoice_model():
    return require("invoicing.models").Invoice


def _credit_note_model():
    model = getattr(require("payments.models"), "CreditNote", None)
    assert model is not None, "Implement payments.models.CreditNote"
    return model


def _audit():
    return require("audit.models").AuditLog


def _acme():
    return make_org(name="Acme", slug="acme")


def _beta():
    return make_org(name="Beta", slug="beta")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _draft(org, *, total=10000):
    invoice = make_invoice(organization=org, currency="EUR")
    make_line(invoice=invoice, unit_amount=total)
    return invoice


def _open(org, *, total=10000):
    invoice = _draft(org, total=total)
    _invoice_model().objects.filter(pk=invoice.pk).update(
        status="open", number=f"INV-{next(_numbers):06d}", issued_at=ISSUED, due_at=ISSUED
    )
    invoice.refresh_from_db()
    return invoice


def _url(org, route, pk=None, action=None):
    url = f"/api/orgs/{org.slug}/{route}/"
    if pk is not None:
        url += f"{pk}/"
    if action is not None:
        url += f"{action}/"
    return url


def _state(invoice):
    fresh = _invoice_model().objects.get(pk=invoice.pk)
    state = {name: getattr(fresh, name) for name in STATE_FIELDS}
    state["amount_due"] = fresh.amount_due
    return state


def _table_counts():
    return {
        model._meta.label: model.objects.count()
        for label in ("invoicing", "payments")
        for model in apps.get_app_config(label).get_models()
    }


def _amounts(read):
    return (
        read["amount_paid"],
        read["amount_credited"],
        read["amount_refunded"],
        read["amount_due"],
    )


# --- money across records ----------------------------------------------------------------------


def test_amounts_after_mixed_movements():
    org = _acme()
    invoice = _open(org)
    _, admin = _client(org)

    payment = admin.post(
        _url(org, "payments"), {"invoice": invoice.pk, "amount": 3000, "method": "card"}
    )
    assert payment.status_code == 201, payment.content
    credit = admin.post(
        _url(org, "credit-notes"), {"invoice": invoice.pk, "amount": 2000, "reason": "Goodwill"}
    )
    assert credit.status_code == 201, credit.content
    refund = admin.post(
        _url(org, "refunds"),
        {"payment": payment.json()["id"], "amount": 500, "reason": "Duplicate charge"},
    )
    assert refund.status_code == 201, refund.content

    read = admin.get(_url(org, "invoices", invoice.pk)).json()
    assert read["total"] == 10000
    assert _amounts(read) == (3000, 2000, 500, 5000)
    assert read["status"] == "open"
    assert_invoice_consistent(invoice)


def test_void_keeps_payments_and_credit_notes():
    org = _acme()
    invoice = _open(org)
    _, admin = _client(org)
    payment = admin.post(
        _url(org, "payments"), {"invoice": invoice.pk, "amount": 3000, "method": "card"}
    ).json()
    credit = admin.post(
        _url(org, "credit-notes"), {"invoice": invoice.pk, "amount": 1000, "reason": "Goodwill"}
    ).json()

    response = admin.post(_url(org, "invoices", invoice.pk, "void"))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "void"
    payments = admin.get(_url(org, "payments"), {"invoice": invoice.pk}).json()
    assert [item["id"] for item in payments["results"]] == [payment["id"]]
    credit_notes = admin.get(_url(org, "credit-notes")).json()
    assert [item["id"] for item in credit_notes["results"]] == [credit["id"]]
    assert admin.get(_url(org, "credit-notes", credit["id"])).json() == credit
    read = admin.get(_url(org, "invoices", invoice.pk)).json()
    assert (read["amount_paid"], read["amount_credited"], read["amount_refunded"]) == (
        3000,
        1000,
        0,
    )
    assert require("payments.models").Refund.objects.count() == 0
    assert_invoice_consistent(invoice)


# --- audit -------------------------------------------------------------------------------------


def test_one_row_per_event_with_the_read_output_taken_right_after_it():
    org = _acme()
    _, admin = _client(org)
    a = _draft(org)
    b = _open(org, total=500)
    d = _open(org, total=700)
    captured = []

    def step(response, status, action, object_type, route, pk):
        assert response.status_code == status, response.content
        read = admin.get(_url(org, route, pk))
        assert read.status_code == 200, read.content
        captured.append((action, object_type, pk, read.json()))
        return read.json()

    step(admin.post(_url(org, "invoices", a.pk, "finalize")), 200,
         "invoice.finalized", "invoice", "invoices", a.pk)  # fmt: skip
    p = admin.post(_url(org, "payments"), {"invoice": a.pk, "amount": 3000, "method": "card"})
    step(p, 201, "payment.created", "payment", "payments", p.json()["id"])
    c = admin.post(
        _url(org, "credit-notes"), {"invoice": a.pk, "amount": 2000, "reason": "Goodwill"}
    )
    step(c, 201, "credit_note.created", "creditnote", "credit-notes", c.json()["id"])
    r = admin.post(
        _url(org, "refunds"), {"payment": p.json()["id"], "amount": 500, "reason": "Partial"}
    )
    step(r, 201, "refund.created", "refund", "refunds", r.json()["id"])
    step(admin.post(_url(org, "invoices", b.pk, "mark-uncollectible")), 200,
         "invoice.marked_uncollectible", "invoice", "invoices", b.pk)  # fmt: skip
    step(admin.post(_url(org, "invoices", d.pk, "void")), 200,
         "invoice.voided", "invoice", "invoices", d.pk)  # fmt: skip

    for action, object_type, pk, read in captured:
        rows = list(_audit().objects.filter(action=action, object_type=object_type, object_id=pk))
        assert len(rows) == 1, (action, rows)
        assert rows[0].data == read, action
    assert _audit().objects.filter(organization=org).count() == len(captured)
    finalized = _audit().objects.get(action="invoice.finalized", object_id=a.pk)
    assert (finalized.data["amount_paid"], finalized.data["amount_credited"]) == (0, 0)
    final = admin.get(_url(org, "invoices", a.pk)).json()
    assert _amounts(final) == (3000, 2000, 500, 5000)


# --- roles -------------------------------------------------------------------------------------


def test_member_is_refused_every_privileged_action():
    org = _acme()
    draft = _draft(org)
    invoice = _open(org)
    payment = make_payment(invoice=invoice, amount=1000)
    _, member = _client(org, "member")
    before = {pk: _state(i) for pk, i in ((draft.pk, draft), (invoice.pk, invoice))}
    counts, audit = _table_counts(), _audit().objects.count()

    responses = [
        member.post(_url(org, "invoices", draft.pk, "finalize")),
        member.post(_url(org, "invoices", invoice.pk, "void")),
        member.post(_url(org, "invoices", invoice.pk, "mark-uncollectible")),
        member.post(_url(org, "refunds"), {"payment": payment.pk, "amount": 100, "reason": "x"}),
        member.post(
            _url(org, "credit-notes"), {"invoice": invoice.pk, "amount": 100, "reason": "x"}
        ),
    ]

    for response in responses:
        assert response.status_code == 403, response.content
        assert response.json() == FORBIDDEN
    assert {pk: _state(i) for pk, i in ((draft.pk, draft), (invoice.pk, invoice))} == before
    assert (_table_counts(), _audit().objects.count()) == (counts, audit)


@pytest.mark.parametrize("role", ["admin", "owner"])
def test_admin_and_owner_may_take_every_privileged_action(role):
    org = _acme()
    invoice = _draft(org)
    _, client = _client(org, role)

    finalized = client.post(_url(org, "invoices", invoice.pk, "finalize"))
    assert finalized.status_code == 200, finalized.content
    payment = make_payment(invoice=invoice, amount=3000)
    refund = client.post(
        _url(org, "refunds"), {"payment": payment.pk, "amount": 500, "reason": "Partial"}
    )
    credit = client.post(
        _url(org, "credit-notes"), {"invoice": invoice.pk, "amount": 1000, "reason": "Goodwill"}
    )
    marked = client.post(_url(org, "invoices", invoice.pk, "mark-uncollectible"))
    voided = client.post(_url(org, "invoices", invoice.pk, "void"))

    assert (refund.status_code, credit.status_code) == (201, 201), (refund.content, credit.content)
    assert (marked.status_code, voided.status_code) == (200, 200), (marked.content, voided.content)
    assert (marked.json()["status"], voided.json()["status"]) == ("uncollectible", "void")
    read = client.get(_url(org, "invoices", invoice.pk)).json()
    assert _amounts(read) == (3000, 1000, 500, 6000)
    assert_invoice_consistent(invoice)


def test_viewer_reads_every_record():
    org = _acme()
    invoice = _open(org)
    line = invoice.lines.get()
    payment = make_payment(invoice=invoice, amount=1000)
    refund = make_refund(payment=payment, amount=100)
    credit_note = make_credit_note(invoice=invoice, amount=500)
    _, viewer = _client(org, "viewer")

    for route, pk in zip(
        ROUTES, (invoice.pk, line.pk, payment.pk, refund.pk, credit_note.pk), strict=True
    ):
        listed = viewer.get(_url(org, route))
        detail = viewer.get(_url(org, route, pk))
        assert listed.status_code == 200, (route, listed.content)
        assert detail.status_code == 200, (route, detail.content)
        assert detail.json()["id"] == pk
        assert [item["id"] for item in listed.json()["results"]] == [pk]


def test_viewer_is_refused_every_write():
    org = _acme()
    draft = _draft(org)
    line = draft.lines.get()
    invoice = _open(org)
    payment = make_payment(invoice=invoice, amount=1000)
    customer = make_customer(organization=org)
    _, viewer = _client(org, "viewer")
    before = {pk: _state(i) for pk, i in ((draft.pk, draft), (invoice.pk, invoice))}
    counts, audit = _table_counts(), _audit().objects.count()

    responses = [
        viewer.post(_url(org, "invoices"), {"customer": customer.pk, "currency": "EUR"}),
        viewer.patch(_url(org, "invoices", draft.pk), {"discount_percent": "50"}),
        viewer.delete(_url(org, "invoices", draft.pk)),
        viewer.post(
            _url(org, "invoice-lines"),
            {"invoice": draft.pk, "description": "Extra", "quantity": 1, "unit_amount": 500},
        ),
        viewer.patch(_url(org, "invoice-lines", line.pk), {"quantity": 3}),
        viewer.delete(_url(org, "invoice-lines", line.pk)),
        viewer.post(_url(org, "invoices", draft.pk, "finalize")),
        viewer.post(_url(org, "invoices", invoice.pk, "void")),
        viewer.post(_url(org, "invoices", invoice.pk, "mark-uncollectible")),
        viewer.post(
            _url(org, "payments"), {"invoice": invoice.pk, "amount": 100, "method": "card"}
        ),
        viewer.post(_url(org, "refunds"), {"payment": payment.pk, "amount": 100, "reason": "x"}),
        viewer.post(
            _url(org, "credit-notes"), {"invoice": invoice.pk, "amount": 100, "reason": "x"}
        ),
    ]

    for response in responses:
        assert response.status_code == 403, response.content
        assert response.json() == FORBIDDEN
    assert {pk: _state(i) for pk, i in ((draft.pk, draft), (invoice.pk, invoice))} == before
    assert (_table_counts(), _audit().objects.count()) == (counts, audit)
    assert len(counts) == 6


# --- routes and organization scoping -----------------------------------------------------------


@pytest.mark.parametrize("route", ROUTES)
def test_routes_resolve_to_paginated_lists(route):
    org = _acme()
    _, admin = _client(org)

    response = admin.get(_url(org, route))

    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert (body["count"], body["next"], body["previous"], body["results"]) == (0, None, None, [])


def _acme_records():
    org = _acme()
    invoice = _open(org)
    payment = make_payment(invoice=invoice, amount=1000)
    records = {
        "invoices": invoice,
        "invoice-lines": invoice.lines.get(),
        "payments": payment,
        "refunds": make_refund(payment=payment, amount=100),
        "credit-notes": make_credit_note(invoice=invoice, amount=500),
    }
    return org, records


def _values(record):
    return type(record).objects.filter(pk=record.pk).values().get()


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_owner_of_another_organization_gets_404_on_every_record(method):
    org, records = _acme_records()
    _, outsider = _client(_beta(), "owner")
    before = {route: _values(record) for route, record in records.items()}

    for route, record in records.items():
        response = getattr(outsider, method)(_url(org, route, record.pk))
        assert response.status_code == 404, (route, response.content)
        assert response.json() == NOT_FOUND, route

    assert {route: _values(record) for route, record in records.items()} == before


def test_records_of_another_organization_cannot_be_linked():
    org = _acme()
    beta = _beta()
    beta_draft = _draft(beta)
    beta_open = _open(beta)
    beta_payment = make_payment(invoice=beta_open, amount=1000)
    _, admin = _client(org)
    before = {pk: _state(i) for pk, i in ((beta_draft.pk, beta_draft), (beta_open.pk, beta_open))}
    counts, audit = _table_counts(), _audit().objects.count()

    def invalid(field, pk):
        return {field: [f'Invalid pk "{pk}" - object does not exist.']}

    cases = [
        (
            "invoice-lines",
            {"invoice": beta_draft.pk, "description": "X", "quantity": 1, "unit_amount": 100},
            invalid("invoice", beta_draft.pk),
        ),
        (
            "payments",
            {"invoice": beta_open.pk, "amount": 100, "method": "card"},
            invalid("invoice", beta_open.pk),
        ),
        (
            "refunds",
            {"payment": beta_payment.pk, "amount": 100, "reason": "x"},
            invalid("payment", beta_payment.pk),
        ),
        (
            "credit-notes",
            {"invoice": beta_open.pk, "amount": 100, "reason": "x"},
            invalid("invoice", beta_open.pk),
        ),
    ]
    for route, payload, body in cases:
        response = admin.post(_url(org, route), payload)
        assert response.status_code == 400, (route, response.content)
        assert response.json() == body, route

    assert {
        pk: _state(i) for pk, i in ((beta_draft.pk, beta_draft), (beta_open.pk, beta_open))
    } == (before)
    assert (_table_counts(), _audit().objects.count()) == (counts, audit)


# --- PROTECT -----------------------------------------------------------------------------------


def test_referenced_price_payment_and_invoice_cannot_be_deleted():
    services = require("invoicing.services")
    org = _acme()
    price = make_price(make_product(organization=org), currency="EUR", unit_amount=1999)
    finalized = make_invoice(organization=org, currency="EUR")
    line = make_line(invoice=finalized, unit_amount=1999, price=price)
    services.finalize_invoice(finalized, actor=None)
    invoice = _open(org)
    payment = make_payment(invoice=invoice, amount=3000)
    refund = make_refund(payment=payment, amount=500)
    credit_note = make_credit_note(invoice=invoice, amount=1000)
    before = {pk: _state(i) for pk, i in ((finalized.pk, finalized), (invoice.pk, invoice))}

    for record in (price, payment, invoice):
        with pytest.raises(ProtectedError), transaction.atomic():
            record.delete()

    for record in (price, line, finalized, payment, refund, invoice, credit_note):
        assert type(record).objects.filter(pk=record.pk).exists(), record
    assert {pk: _state(i) for pk, i in ((finalized.pk, finalized), (invoice.pk, invoice))} == before
    assert before[finalized.pk]["status"] == "open"
    assert_invoice_consistent(invoice)


# --- factories ---------------------------------------------------------------------------------


def test_invoicing_factories_build_valid_rows_from_their_parents_only():
    org = make_org()
    customer = make_customer(organization=org)

    invoice = make_invoice(organization=org, customer=customer)
    line = make_line(invoice=invoice)
    payment = make_payment(invoice=invoice)
    refund = make_refund(payment=payment)
    credit_note = make_credit_note(invoice=invoice)

    for record in (invoice, line, payment, refund, credit_note):
        assert record.pk is not None
        fresh = type(record).objects.get(pk=record.pk)
        fresh.full_clean()
    assert (line.invoice_id, payment.invoice_id, credit_note.invoice_id) == (invoice.pk,) * 3
    assert refund.payment_id == payment.pk
    assert_invoice_consistent(invoice)
