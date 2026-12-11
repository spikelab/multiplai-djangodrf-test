"""`GET/POST …/payments/` and detail: recording, check order, refusals, clearing settlement,
audit, filters, access, rollback, fresh-read checks, lock order and the two-thread race."""

import itertools
from datetime import UTC, datetime

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.db.models import ProtectedError
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import (
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_payment,
)
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}
NOT_FOUND = {"detail": "Not found."}
STATUS_ERROR = {"invoice": ["Payments can be recorded only on open or uncollectible invoices."]}
CURRENCY_ERROR = {"currency": ["Payment currency must match the invoice currency (EUR)."]}
READ_KEYS = {
    "id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at",
}  # fmt: skip
EMPTY_PAGE = {"count": 0, "next": None, "previous": None, "results": []}
SNAPSHOT_FIELDS = (
    "status", "number", "total", "amount_paid", "amount_credited", "amount_refunded",
    "issued_at", "due_at",
)  # fmt: skip
FROZEN = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

_numbers = itertools.count(1)


def _payment_model():
    model = getattr(require("payments.models"), "Payment", None)
    assert model is not None, "Implement payments.models.Payment"
    return model


def _record_payment():
    services = require("payments.services")
    assert callable(getattr(services, "record_payment", None)), (
        "Implement payments.services.record_payment"
    )
    return services.record_payment


def _audit():
    return require("audit.models").AuditLog


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="member"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _invoice(org, status="open", *, total=10000, currency="EUR"):
    """An invoice with one line of `total`, put straight into `status`."""
    invoice = make_invoice(organization=org, currency=currency)
    make_line(invoice=invoice, unit_amount=total)
    fields = {"status": status}
    if status != "draft":
        fields.update(number=f"INV-{next(_numbers):06d}", issued_at=FROZEN, due_at=FROZEN)
    require("invoicing.models").Invoice.objects.filter(pk=invoice.pk).update(**fields)
    invoice.refresh_from_db()
    return invoice


def _paid_invoice(org, *, total=1000):
    """A paid invoice whose `amount_paid` is backed by a payment row."""
    invoice = _invoice(org, "open", total=total)
    make_payment(invoice=invoice, amount=total)
    type(invoice).objects.filter(pk=invoice.pk).update(status="paid")
    invoice.refresh_from_db()
    return invoice


def _list_url(org):
    return f"/api/orgs/{org.slug}/payments/"


def _detail_url(org, payment_id):
    return f"/api/orgs/{org.slug}/payments/{payment_id}/"


def _invoice_url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/"


def _snapshot(invoice):
    model = require("invoicing.models").Invoice
    return model.objects.filter(pk=invoice.pk).values(*SNAPSHOT_FIELDS).get()


def _counts():
    return _payment_model().objects.count(), _audit().objects.count()


def _rows(action, object_type, object_id):
    return _audit().objects.filter(action=action, object_type=object_type, object_id=object_id)


def _pay(client, invoice, amount, **extra):
    payload = {"invoice": invoice.pk, "amount": amount, "method": "card", **extra}
    return client.post(_list_url(invoice.organization), payload)


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _assert_refused(response, body, invoice, before, counts):
    assert response.status_code == 400, response.content
    assert response.json() == body
    assert _snapshot(invoice) == before
    assert _counts() == counts


# --- wiring ------------------------------------------------------------------------------------


def test_messages_app_order_and_read_fields():
    messages = require("invoicing.messages")
    assert messages.PAYMENT_STATUS == (
        "Payments can be recorded only on open or uncollectible invoices."
    )
    assert messages.PAYMENT_CURRENCY_MISMATCH == (
        "Payment currency must match the invoice currency ({currency})."
    )
    assert messages.AMOUNT_EXCEEDS_DUE == "Amount exceeds the amount due ({amount_due})."
    apps_list = list(settings.INSTALLED_APPS)
    assert "payments" in apps_list, "Add payments to INSTALLED_APPS"
    assert apps_list.index("payments") == apps_list.index("invoicing") + 1
    serializers = require("payments.serializers")
    assert serializers.PaymentReadSerializer.Meta.fields == (
        "id", "organization", "invoice", "amount", "currency", "method", "received_at",
        "created_at",
    )  # fmt: skip


def test_amount_below_1_is_refused_by_the_database():
    from django.db import IntegrityError

    invoice = _invoice(_acme())
    with pytest.raises(IntegrityError), transaction.atomic():
        _payment_model().objects.create(
            organization=invoice.organization, invoice=invoice, amount=0, currency="EUR",
            method="card", received_at=FROZEN,
        )  # fmt: skip
    assert not _payment_model().objects.exists()


def test_make_payment_builds_a_valid_payment_and_raises_amount_paid():
    invoice = _invoice(_acme(), total=1000)

    payment = make_payment(invoice=invoice, amount=300)

    payment.full_clean()
    assert (payment.amount, payment.currency, payment.method) == (300, "EUR", "card")
    assert payment.organization_id == invoice.organization_id
    assert invoice.amount_paid == 300  # the passed instance is refreshed
    assert_invoice_consistent(invoice)

    standalone = make_payment()
    standalone.full_clean()
    assert standalone.invoice.status == "open"
    assert standalone.currency == standalone.invoice.currency
    assert_invoice_consistent(standalone.invoice)


# --- recording ---------------------------------------------------------------------------------


def test_partial_payment_raises_amount_paid_and_lowers_amount_due():
    org = _acme()
    invoice = _invoice(org, total=10000)
    _, client = _client(org)

    response = _pay(client, invoice, 4000)

    assert response.status_code == 201, response.content
    assert response.json()["amount"] == 4000
    fresh = _snapshot(invoice)
    assert (fresh["status"], fresh["amount_paid"]) == ("open", 4000)
    read = client.get(_invoice_url(invoice)).json()
    assert (read["amount_paid"], read["amount_due"], read["status"]) == (4000, 6000, "open")
    assert _payment_model().objects.filter(invoice=invoice).count() == 1
    assert_invoice_consistent(invoice)


def test_payment_read_keys_defaults_and_ignored_client_values(monkeypatch):
    freeze(monkeypatch, FROZEN)
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    invoice = _invoice(org, total=1000)
    member, client = _client(org)
    _, viewer = _client(org, "viewer")

    response = _pay(
        client, invoice, 100, organization=beta.pk, created_at="2020-01-01T00:00:00Z"
    )

    assert response.status_code == 201, response.content
    created = response.json()
    assert set(created) == READ_KEYS
    assert (created["organization"], created["invoice"]) == (org.pk, invoice.pk)
    assert (created["amount"], created["currency"], created["method"]) == (100, "EUR", "card")
    assert _dt(created["received_at"]) == FROZEN
    assert _dt(created["created_at"]) == FROZEN
    detail = viewer.get(_detail_url(org, created["id"]))
    assert detail.status_code == 200, detail.content
    assert detail.json() == created
    listed = viewer.get(_list_url(org)).json()
    assert [item for item in listed["results"] if item["id"] == created["id"]] == [created]
    stored = _payment_model().objects.get(pk=created["id"])
    assert (stored.organization_id, stored.currency) == (org.pk, "EUR")
    assert stored.received_at == stored.created_at == FROZEN
    rows = list(_rows("payment.created", "payment", created["id"]))
    assert len(rows) == 1
    assert (rows[0].from_state, rows[0].to_state) == (None, None)
    assert rows[0].actor_id == member.user.pk
    assert rows[0].organization_id == org.pk
    assert rows[0].data == created


def test_explicit_received_at_is_stored():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)

    response = _pay(client, invoice, 100, received_at="2026-02-14T08:30:00Z")

    assert response.status_code == 201, response.content
    expected = datetime(2026, 2, 14, 8, 30, tzinfo=UTC)
    assert _dt(response.json()["received_at"]) == expected
    assert _payment_model().objects.get(pk=response.json()["id"]).received_at == expected


def test_amount_0_is_refused():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 0)

    _assert_refused(
        response,
        {"amount": ["Ensure this value is greater than or equal to 1."]},
        invoice,
        before,
        counts,
    )


def test_lower_case_currency_is_stored_upper_case():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)

    response = _pay(client, invoice, 100, currency="eur")

    assert response.status_code == 201, response.content
    assert response.json()["currency"] == "EUR"
    assert _payment_model().objects.get(pk=response.json()["id"]).currency == "EUR"


@pytest.mark.parametrize("currency", ["EU1", "EURO"])
def test_bad_currency_gets_the_three_letter_message(currency):
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 100, currency=currency)

    _assert_refused(
        response, {"currency": ["Currency must be a 3-letter code."]}, invoice, before, counts
    )


# --- check order and refusals ------------------------------------------------------------------


def test_status_is_checked_before_currency_and_amount():
    org = _acme()
    invoice = _paid_invoice(org)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 999999, currency="USD")

    _assert_refused(response, STATUS_ERROR, invoice, before, counts)


def test_currency_is_checked_before_amount():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 999999, currency="USD")

    _assert_refused(response, CURRENCY_ERROR, invoice, before, counts)


@pytest.mark.parametrize("status", ["draft", "paid", "void"])
def test_payment_on_a_wrong_status_is_refused(status):
    org = _acme()
    invoice = _paid_invoice(org) if status == "paid" else _invoice(org, status, total=1000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 100)

    _assert_refused(response, STATUS_ERROR, invoice, before, counts)
    assert_invoice_consistent(invoice)


def test_overpayment_is_refused():
    org = _acme()
    invoice = _invoice(org, total=10000)
    make_payment(invoice=invoice, amount=4000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 6001)

    _assert_refused(
        response, {"amount": ["Amount exceeds the amount due (6000)."]}, invoice, before, counts
    )
    assert_invoice_consistent(invoice)


def test_second_payment_is_checked_against_the_updated_balance():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)

    first = _pay(client, invoice, 600)
    assert first.status_code == 201, first.content
    before, counts = _snapshot(invoice), _counts()

    second = _pay(client, invoice, 600)

    _assert_refused(
        second, {"amount": ["Amount exceeds the amount due (400)."]}, invoice, before, counts
    )
    assert (before["status"], before["amount_paid"]) == ("open", 600)
    assert_invoice_consistent(invoice)


def test_mismatched_currency_is_refused():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _pay(client, invoice, 100, currency="USD")

    _assert_refused(response, CURRENCY_ERROR, invoice, before, counts)


# --- settlement --------------------------------------------------------------------------------


@pytest.mark.parametrize("start", ["open", "uncollectible"])
def test_clearing_payment_marks_the_invoice_paid_with_two_audit_rows(start):
    org = _acme()
    invoice = _invoice(org, start, total=1000)
    make_payment(invoice=invoice, amount=300)
    member, client = _client(org)

    response = _pay(client, invoice, 700)

    assert response.status_code == 201, response.content
    read = client.get(_invoice_url(invoice)).json()
    assert (read["status"], read["amount_paid"], read["amount_due"]) == ("paid", 1000, 0)
    assert _snapshot(invoice)["status"] == "paid"
    created = list(_rows("payment.created", "payment", response.json()["id"]))
    paid = list(_rows("invoice.paid", "invoice", invoice.pk))
    assert len(created) == 1 and len(paid) == 1
    assert (paid[0].from_state, paid[0].to_state) == (start, "paid")
    assert paid[0].actor_id == created[0].actor_id == member.user.pk
    assert paid[0].data["status"] == "paid"
    assert paid[0].data["amount_due"] == 0
    assert _audit().objects.filter(organization=org).count() == 2
    assert_invoice_consistent(invoice)


def test_partial_payment_writes_no_paid_row():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)

    response = _pay(client, invoice, 999)

    assert response.status_code == 201, response.content
    assert not _rows("invoice.paid", "invoice", invoice.pk).exists()
    assert _snapshot(invoice)["status"] == "open"


def test_states_recorded_on_finalize_payment_uncollectible_and_void():
    org = _acme()
    _, admin = _client(org, "admin")
    first = make_invoice(organization=org, currency="EUR")
    make_line(invoice=first, unit_amount=1000)
    second = _invoice(org, total=500)

    finalized = admin.post(f"{_invoice_url(first)}finalize/")
    assert finalized.status_code == 200, finalized.content
    payment = _pay(admin, first, 400)
    assert payment.status_code == 201, payment.content
    marked = admin.post(f"{_invoice_url(second)}mark-uncollectible/")
    assert marked.status_code == 200, marked.content
    voided = admin.post(f"{_invoice_url(second)}void/")
    assert voided.status_code == 200, voided.content

    def states(action, object_type, object_id):
        rows = list(_rows(action, object_type, object_id))
        assert len(rows) == 1, (action, rows)
        return rows[0].from_state, rows[0].to_state

    assert states("invoice.finalized", "invoice", first.pk) == ("draft", "open")
    assert states("payment.created", "payment", payment.json()["id"]) == (None, None)
    assert states("invoice.marked_uncollectible", "invoice", second.pk) == (
        "open",
        "uncollectible",
    )
    assert states("invoice.voided", "invoice", second.pk) == ("uncollectible", "void")


# --- list filter -------------------------------------------------------------------------------


def test_filter_by_invoice_lists_exactly_its_payments():
    org = _acme()
    a = _invoice(org, total=1000)
    b = _invoice(org, total=1000)
    a_ids = [make_payment(invoice=a, amount=100).pk, make_payment(invoice=a, amount=200).pk]
    make_payment(invoice=b, amount=300)
    _, viewer = _client(org, "viewer")

    response = viewer.get(_list_url(org), {"invoice": a.pk})

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["count"] == 2
    assert sorted(item["id"] for item in body["results"]) == sorted(a_ids)
    assert {item["invoice"] for item in body["results"]} == {a.pk}


def test_filter_by_a_foreign_or_unknown_invoice_gives_an_empty_page():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    make_payment(invoice=_invoice(org, total=1000))
    beta_invoice = _invoice(beta, total=1000)
    make_payment(invoice=beta_invoice)
    unknown = require("invoicing.models").Invoice.objects.order_by("-pk").first().pk + 1000
    _, viewer = _client(org, "viewer")

    foreign = viewer.get(_list_url(org), {"invoice": beta_invoice.pk})
    missing = viewer.get(_list_url(org), {"invoice": unknown})

    assert (foreign.status_code, missing.status_code) == (200, 200)
    assert foreign.json() == EMPTY_PAGE
    assert missing.json() == EMPTY_PAGE
    assert foreign.content == missing.content


# --- access ------------------------------------------------------------------------------------


def test_viewer_reads_but_cannot_record():
    org = _acme()
    invoice = _invoice(org, total=1000)
    payment = make_payment(invoice=invoice)
    _, viewer = _client(org, "viewer")
    before, counts = _snapshot(invoice), _counts()

    listed = viewer.get(_list_url(org))
    detail = viewer.get(_detail_url(org, payment.pk))
    posted = _pay(viewer, invoice, 100)

    assert listed.status_code == 200, listed.content
    assert [item["id"] for item in listed.json()["results"]] == [payment.pk]
    assert detail.status_code == 200, detail.content
    assert detail.json()["id"] == payment.pk
    assert posted.status_code == 403, posted.content
    assert posted.json() == FORBIDDEN
    assert _snapshot(invoice) == before
    assert _counts() == counts


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_payments_are_immutable(method):
    org = _acme()
    invoice = _invoice(org, total=1000)
    payment = make_payment(invoice=invoice, amount=100)
    _, owner = _client(org, "owner")
    before = _payment_model().objects.filter(pk=payment.pk).values().get()
    payload = {"invoice": invoice.pk, "amount": 900, "method": "cash", "currency": "EUR"}

    url = _detail_url(org, payment.pk)
    call = getattr(owner, method.lower())
    response = call(url) if method == "DELETE" else call(url, payload)

    assert response.status_code == 405, response.content
    assert response.json() == {"detail": f'Method "{method}" not allowed.'}
    assert _payment_model().objects.filter(pk=payment.pk).values().get() == before


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_owner_of_another_organization_gets_404(method):
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    payment = make_payment(invoice=_invoice(org, total=1000))
    _, outsider = _client(beta, "owner")
    before = _payment_model().objects.filter(pk=payment.pk).values().get()

    response = getattr(outsider, method)(_detail_url(org, payment.pk))

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _payment_model().objects.filter(pk=payment.pk).values().get() == before


def test_invoice_of_another_organization_or_unknown_id_gets_invalid_pk():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    beta_invoice = _invoice(beta, total=1000)
    _, client = _client(org, "admin")
    before, counts = _snapshot(beta_invoice), _counts()
    unknown = beta_invoice.pk + 1000

    foreign = client.post(
        _list_url(org), {"invoice": beta_invoice.pk, "amount": 100, "method": "card"}
    )
    missing = client.post(_list_url(org), {"invoice": unknown, "amount": 100, "method": "card"})

    assert foreign.status_code == 400, foreign.content
    assert foreign.json() == {
        "invoice": [f'Invalid pk "{beta_invoice.pk}" - object does not exist.']
    }
    assert missing.status_code == 400, missing.content
    assert missing.json() == {"invoice": [f'Invalid pk "{unknown}" - object does not exist.']}
    assert _snapshot(beta_invoice) == before
    assert _counts() == counts


def test_invoice_with_a_payment_cannot_be_deleted():
    invoice = _invoice(_acme(), total=1000)
    payment = make_payment(invoice=invoice, amount=100)
    before = _snapshot(invoice)

    with pytest.raises(ProtectedError), transaction.atomic():
        invoice.delete()

    assert _snapshot(invoice) == before
    assert _payment_model().objects.filter(pk=payment.pk).exists()


# --- atomicity and fresh reads -----------------------------------------------------------------


def test_audit_failure_rolls_back_the_payment_and_the_balance(monkeypatch):
    audit_services = require("audit.services")
    org = _acme()
    invoice = _invoice(org, total=5000)
    _, client = _client(org)
    before = _snapshot(invoice)
    real = audit_services.record_event

    def failing(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_services, "record_event", failing)

    with pytest.raises(RuntimeError, match="audit store down"):
        _pay(client, invoice, 1000)

    assert _snapshot(invoice) == before
    assert not _payment_model().objects.exists()
    assert not _audit().objects.filter(action="payment.created").exists()


def test_stale_instance_does_not_bypass_the_amount_limit():
    from rest_framework.exceptions import ValidationError

    record_payment = _record_payment()
    org = _acme()
    invoice = _invoice(org, total=1000)
    stale = type(invoice).objects.get(pk=invoice.pk)
    assert stale.amount_due == 1000
    member, client = _client(org)
    assert _pay(client, invoice, 600).status_code == 201

    with pytest.raises(ValidationError) as caught:
        record_payment(invoice=stale, amount=500, method="card", actor=member.user)

    assert caught.value.detail == {"amount": ["Amount exceeds the amount due (400)."]}
    fresh = type(invoice).objects.get(pk=invoice.pk)
    assert (fresh.status, fresh.amount_paid, fresh.amount_due) == ("open", 600, 400)
    assert _payment_model().objects.filter(invoice=invoice).count() == 1
    assert_invoice_consistent(invoice)


def test_caller_removed_before_the_transaction_gets_404(monkeypatch):
    hooks = require("tenancy.hooks")
    org = _acme()
    invoice = _invoice(org, total=1000)
    member, client = _client(org)
    before, counts = _snapshot(invoice), _counts()
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == "payments.record_payment":
            type(member).objects.filter(pk=member.pk).delete()

    monkeypatch.setattr(hooks, "before_transaction", hook)

    response = _pay(client, invoice, 100)

    assert "payments.record_payment" in calls
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _snapshot(invoice) == before
    assert _counts() == counts


def test_takes_the_invoice_write_lock_first_and_re_reads_inside_the_block(monkeypatch):
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, client = _client(org)
    calls = []
    holder = [None]
    original = QuerySet.select_for_update

    def spy(self, *args, **kwargs):
        seen = [q["sql"] for q in holder[0].captured_queries] if holder[0] else []
        calls.append((self.model, transaction.get_connection().in_atomic_block, seen))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy)

    with CaptureQueriesContext(connection) as ctx:
        holder[0] = ctx
        response = _pay(client, invoice, 100)

    assert response.status_code == 201, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    assert block[0].endswith(f"= {invoice.pk}"), block[0]
    for table in ("tenancy_membership", "invoicing_invoice"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    invoice_model = require("invoicing.models").Invoice
    locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is invoice_model]
    assert locked, calls
    assert all(in_atomic for in_atomic, _ in locked)
    assert all(
        any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
    )


def test_two_payments_at_the_same_time(tmp_path):
    result = run_scenario("invoicing.concurrent_payments", tmp_path)

    responses = sorted(result["responses"], key=lambda r: r["status"])
    assert [r["status"] for r in responses] == [201, 400], result["responses"]
    assert responses[1]["body"] == {"amount": ["Amount exceeds the amount due (400)."]}
    assert (result["status"], result["amount_paid"], result["amount_due"]) == ("open", 600, 400)
    assert result["payment_count"] == 1
    assert result["created_rows"] == 1
