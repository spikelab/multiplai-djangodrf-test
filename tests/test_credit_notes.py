"""`GET/POST …/credit-notes/` and detail: issuing, the open-only and amount-due checks, clearing
settlement, access, audit, fresh-read checks and lock order."""

import itertools
from datetime import UTC, datetime

import pytest
from django.db import IntegrityError, connection, models, transaction
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.factories import (
    make_credit_note,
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
STATUS_ERROR = {"invoice": ["Credit notes can be issued only on open invoices."]}
READ_KEYS = {"id", "organization", "invoice", "amount", "reason", "created_at"}
SNAPSHOT_FIELDS = (
    "status", "number", "total", "amount_paid", "amount_credited", "amount_refunded",
    "issued_at", "due_at",
)  # fmt: skip
FROZEN = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

_numbers = itertools.count(1)


def _credit_note_model():
    model = getattr(require("payments.models"), "CreditNote", None)
    assert model is not None, "Implement payments.models.CreditNote"
    return model


def _issue_credit_note():
    services = require("payments.services")
    assert callable(getattr(services, "issue_credit_note", None)), (
        "Implement payments.services.issue_credit_note"
    )
    return services.issue_credit_note


def _audit():
    return require("audit.models").AuditLog


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _invoice(org, status="open", *, total=10000, paid=0):
    """An invoice with one line of `total` and a payment of `paid`, put straight into `status`."""
    invoice = make_invoice(organization=org, currency="EUR")
    make_line(invoice=invoice, unit_amount=total)
    if status != "draft":
        require("invoicing.models").Invoice.objects.filter(pk=invoice.pk).update(
            status="open", number=f"INV-{next(_numbers):06d}", issued_at=FROZEN, due_at=FROZEN
        )
        invoice.refresh_from_db()
    if paid:
        make_payment(invoice=invoice, amount=paid)
    type(invoice).objects.filter(pk=invoice.pk).update(status=status)
    invoice.refresh_from_db()
    return invoice


def _list_url(org):
    return f"/api/orgs/{org.slug}/credit-notes/"


def _detail_url(org, credit_note_id):
    return f"/api/orgs/{org.slug}/credit-notes/{credit_note_id}/"


def _invoice_url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/"


def _snapshot(invoice):
    model = require("invoicing.models").Invoice
    return model.objects.filter(pk=invoice.pk).values(*SNAPSHOT_FIELDS).get()


def _counts():
    return _credit_note_model().objects.count(), _audit().objects.count()


def _rows(action, object_type, object_id):
    return _audit().objects.filter(action=action, object_type=object_type, object_id=object_id)


def _credit(client, invoice, amount, reason="Goodwill", **extra):
    payload = {"invoice": invoice.pk, "amount": amount, "reason": reason, **extra}
    return client.post(_list_url(invoice.organization), payload)


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _assert_refused(response, status, body, invoice, before, counts):
    assert response.status_code == status, response.content
    assert response.json() == body
    assert _snapshot(invoice) == before
    assert _counts() == counts


# --- wiring ------------------------------------------------------------------------------------


def test_message_model_fields_and_read_fields():
    messages = require("invoicing.messages")
    assert getattr(messages, "CREDIT_NOTE_STATUS", None) == (
        "Credit notes can be issued only on open invoices."
    )
    model = _credit_note_model()
    invoice_field = model._meta.get_field("invoice")
    assert invoice_field.related_model is require("invoicing.models").Invoice
    assert invoice_field.remote_field.on_delete is models.PROTECT
    assert invoice_field.remote_field.related_name == "credit_notes"
    organization_field = model._meta.get_field("organization")
    assert organization_field.related_model is require("tenancy.models").Organization
    assert organization_field.remote_field.on_delete is models.PROTECT
    assert isinstance(model._meta.get_field("amount"), models.PositiveBigIntegerField)
    assert isinstance(model._meta.get_field("reason"), models.TextField)
    assert model._meta.get_field("created_at").auto_now_add is True
    serializers = require("payments.serializers")
    assert serializers.CreditNoteReadSerializer.Meta.fields == (
        "id", "organization", "invoice", "amount", "reason", "created_at",
    )  # fmt: skip


def test_amount_below_1_is_refused_by_the_database():
    invoice = _invoice(_acme())
    model = _credit_note_model()
    assert "credit_note_amount_gte_1" in {c.name for c in model._meta.constraints}

    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.create(
            organization=invoice.organization, invoice=invoice, amount=0, reason="x"
        )

    assert not model.objects.exists()


def test_make_credit_note_builds_a_valid_credit_note_and_raises_amount_credited():
    invoice = _invoice(_acme())

    credit_note = make_credit_note(invoice=invoice)

    credit_note.full_clean()
    assert (credit_note.amount, credit_note.reason) == (100, "Credit")
    assert credit_note.organization_id == invoice.organization_id
    assert (invoice.amount_credited, invoice.amount_due) == (100, 9900)
    assert list(invoice.credit_notes.all()) == [credit_note]
    assert_invoice_consistent(invoice)

    standalone = make_credit_note()
    standalone.full_clean()
    assert standalone.invoice.status == "open"
    assert_invoice_consistent(standalone.invoice)


# --- issuing -----------------------------------------------------------------------------------


def test_partial_credit_note_raises_amount_credited_and_lowers_amount_due():
    org = _acme()
    invoice = _invoice(org)
    _, admin = _client(org)

    response = _credit(admin, invoice, 2000)

    assert response.status_code == 201, response.content
    read = admin.get(_invoice_url(invoice)).json()
    assert (read["amount_credited"], read["amount_due"], read["status"]) == (2000, 8000, "open")
    fresh = _snapshot(invoice)
    assert (fresh["amount_credited"], fresh["amount_paid"], fresh["status"]) == (2000, 0, "open")
    assert not _rows("invoice.paid", "invoice", invoice.pk).exists()
    assert_invoice_consistent(invoice)


def test_credit_note_read_keys_ignored_client_values_and_audit_row(monkeypatch):
    freeze(monkeypatch, FROZEN)
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    invoice = _invoice(org)
    admin_membership, admin = _client(org)
    _, viewer = _client(org, "viewer")

    response = _credit(
        admin, invoice, 2000, organization=beta.pk, created_at="2020-01-01T00:00:00Z"
    )

    assert response.status_code == 201, response.content
    created = response.json()
    assert set(created) == READ_KEYS
    assert (created["organization"], created["invoice"]) == (org.pk, invoice.pk)
    assert (created["amount"], created["reason"]) == (2000, "Goodwill")
    assert _dt(created["created_at"]) == FROZEN
    detail = viewer.get(_detail_url(org, created["id"]))
    assert detail.status_code == 200, detail.content
    assert detail.json() == created
    listed = viewer.get(_list_url(org)).json()
    assert [item for item in listed["results"] if item["id"] == created["id"]] == [created]
    stored = _credit_note_model().objects.get(pk=created["id"])
    assert (stored.organization_id, stored.created_at) == (org.pk, FROZEN)
    rows = list(_rows("credit_note.created", "creditnote", stored.pk))
    assert len(rows) == 1
    assert (rows[0].from_state, rows[0].to_state) == (None, None)
    assert rows[0].actor_id == admin_membership.user.pk
    assert rows[0].organization_id == org.pk
    assert rows[0].data == detail.json()
    assert _audit().objects.filter(organization=org).count() == 1


def test_amount_0_is_refused():
    org = _acme()
    invoice = _invoice(org)
    _, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _credit(admin, invoice, 0)

    _assert_refused(
        response,
        400,
        {"amount": ["Ensure this value is greater than or equal to 1."]},
        invoice,
        before,
        counts,
    )


@pytest.mark.parametrize(
    ("reason", "message"),
    [(None, "This field is required."), ("", "This field may not be blank.")],
    ids=["missing", "blank"],
)
def test_reason_is_required_and_not_blank(reason, message):
    org = _acme()
    invoice = _invoice(org)
    _, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()
    payload = {"invoice": invoice.pk, "amount": 100}
    if reason is not None:
        payload["reason"] = reason

    response = admin.post(_list_url(org), payload)

    _assert_refused(response, 400, {"reason": [message]}, invoice, before, counts)


# --- refusals ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "paid"),
    [("draft", 0), ("paid", 10000), ("void", 3000), ("uncollectible", 3000)],
    ids=["draft", "paid", "void", "uncollectible"],
)
def test_credit_note_on_a_non_open_invoice_is_refused(status, paid):
    org = _acme()
    invoice = _invoice(org, status, paid=paid)
    _, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _credit(admin, invoice, 100)

    _assert_refused(response, 400, STATUS_ERROR, invoice, before, counts)
    assert_invoice_consistent(invoice)


def test_status_is_checked_before_amount():
    org = _acme()
    invoice = _invoice(org, "paid", total=1000, paid=1000)
    _, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _credit(admin, invoice, 999999)

    _assert_refused(response, 400, STATUS_ERROR, invoice, before, counts)


def test_over_credit_is_refused():
    org = _acme()
    invoice = _invoice(org, paid=2000)
    _, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()

    response = _credit(admin, invoice, 8001)

    _assert_refused(
        response,
        400,
        {"amount": ["Amount exceeds the amount due (8000)."]},
        invoice,
        before,
        counts,
    )
    read = admin.get(_invoice_url(invoice)).json()
    assert (read["amount_credited"], read["amount_due"], read["status"]) == (0, 8000, "open")
    assert_invoice_consistent(invoice)


def test_second_credit_note_is_checked_against_the_updated_balance():
    org = _acme()
    invoice = _invoice(org, total=1000)
    _, admin = _client(org)

    first = _credit(admin, invoice, 600)
    second = _credit(admin, invoice, 600)

    assert first.status_code == 201, first.content
    assert second.status_code == 400, second.content
    assert second.json() == {"amount": ["Amount exceeds the amount due (400)."]}
    assert _snapshot(invoice)["amount_credited"] == 600
    assert_invoice_consistent(invoice)


# --- settlement --------------------------------------------------------------------------------


def test_clearing_credit_note_marks_the_invoice_paid_with_two_audit_rows():
    org = _acme()
    invoice = _invoice(org, paid=3000)
    admin_membership, admin = _client(org)

    response = _credit(admin, invoice, 7000)

    assert response.status_code == 201, response.content
    read = admin.get(_invoice_url(invoice)).json()
    assert (read["status"], read["amount_due"]) == ("paid", 0)
    assert (read["amount_paid"], read["amount_credited"]) == (3000, 7000)
    assert _snapshot(invoice)["status"] == "paid"
    created = list(_rows("credit_note.created", "creditnote", response.json()["id"]))
    paid = list(_rows("invoice.paid", "invoice", invoice.pk))
    assert len(created) == 1 and len(paid) == 1
    assert (paid[0].from_state, paid[0].to_state) == ("open", "paid")
    assert paid[0].actor_id == created[0].actor_id == admin_membership.user.pk
    assert (paid[0].data["status"], paid[0].data["amount_due"]) == ("paid", 0)
    assert _audit().objects.filter(organization=org).count() == 2
    assert_invoice_consistent(invoice)


# --- roles and access --------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_cannot_issue(role):
    org = _acme()
    invoice = _invoice(org)
    _, client = _client(org, role)
    before, counts = _snapshot(invoice), _counts()

    response = _credit(client, invoice, 100)

    _assert_refused(response, 403, FORBIDDEN, invoice, before, counts)


def test_owner_can_issue():
    org = _acme()
    invoice = _invoice(org)
    _, owner = _client(org, "owner")

    response = _credit(owner, invoice, 100)

    assert response.status_code == 201, response.content
    assert _snapshot(invoice)["amount_credited"] == 100


def test_viewer_lists_and_reads_only_the_organizations_credit_notes():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    own = make_credit_note(invoice=_invoice(org))
    make_credit_note(invoice=_invoice(beta))
    _, viewer = _client(org, "viewer")

    listed = viewer.get(_list_url(org))
    detail = viewer.get(_detail_url(org, own.pk))

    assert listed.status_code == 200, listed.content
    body = listed.json()
    assert (body["count"], body["next"], body["previous"]) == (1, None, None)
    assert [item["id"] for item in body["results"]] == [own.pk]
    assert detail.status_code == 200, detail.content
    assert detail.json() == body["results"][0]
    assert (detail.json()["invoice"], detail.json()["amount"]) == (own.invoice_id, 100)


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_credit_notes_are_immutable(method):
    org = _acme()
    invoice = _invoice(org)
    credit_note = make_credit_note(invoice=invoice, amount=100)
    _, owner = _client(org, "owner")
    before = _credit_note_model().objects.filter(pk=credit_note.pk).values().get()
    payload = {"invoice": invoice.pk, "amount": 900, "reason": "Changed"}

    url = _detail_url(org, credit_note.pk)
    call = getattr(owner, method.lower())
    response = call(url) if method == "DELETE" else call(url, payload)

    assert response.status_code == 405, response.content
    assert response.json() == {"detail": f'Method "{method}" not allowed.'}
    assert _credit_note_model().objects.filter(pk=credit_note.pk).values().get() == before


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_owner_of_another_organization_gets_404(method):
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    credit_note = make_credit_note(invoice=_invoice(org))
    _, outsider = _client(beta, "owner")
    before = _credit_note_model().objects.filter(pk=credit_note.pk).values().get()

    response = getattr(outsider, method)(_detail_url(org, credit_note.pk))

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _credit_note_model().objects.filter(pk=credit_note.pk).values().get() == before


def test_invoice_of_another_organization_or_unknown_id_gets_invalid_pk():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    beta_invoice = _invoice(beta)
    _, admin = _client(org)
    before, counts = _snapshot(beta_invoice), _counts()
    unknown = beta_invoice.pk + 1000

    foreign = admin.post(_list_url(org), {"invoice": beta_invoice.pk, "amount": 100, "reason": "x"})
    missing = admin.post(_list_url(org), {"invoice": unknown, "amount": 100, "reason": "x"})

    assert foreign.status_code == 400, foreign.content
    assert foreign.json() == {
        "invoice": [f'Invalid pk "{beta_invoice.pk}" - object does not exist.']
    }
    assert missing.status_code == 400, missing.content
    assert missing.json() == {"invoice": [f'Invalid pk "{unknown}" - object does not exist.']}
    assert _snapshot(beta_invoice) == before
    assert _counts() == counts


# --- service and fresh reads -------------------------------------------------------------------


def test_service_returns_the_saved_credit_note_and_checks_the_fresh_read():
    from rest_framework.exceptions import ValidationError

    issue_credit_note = _issue_credit_note()
    org = _acme()
    invoice = _invoice(org, total=1000)
    admin, client = _client(org)
    stale = type(invoice).objects.get(pk=invoice.pk)
    assert _credit(client, invoice, 600).status_code == 201

    with pytest.raises(ValidationError) as caught:
        issue_credit_note(invoice=stale, amount=500, reason="Stale", actor=admin.user)

    assert caught.value.detail == {"amount": ["Amount exceeds the amount due (400)."]}
    credit_note = issue_credit_note(invoice=stale, amount=400, reason="Rest", actor=admin.user)
    assert isinstance(credit_note, _credit_note_model())
    stored = _credit_note_model().objects.get(pk=credit_note.pk)
    assert (stored.invoice_id, stored.organization_id, stored.amount, stored.reason) == (
        invoice.pk,
        org.pk,
        400,
        "Rest",
    )
    fresh = _snapshot(invoice)
    assert (fresh["status"], fresh["amount_credited"]) == ("paid", 1000)
    assert_invoice_consistent(invoice)


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == "payments.issue_credit_note":
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def test_invoice_voided_before_the_transaction_gets_the_status_error(monkeypatch):
    org = _acme()
    invoice = _invoice(org)
    _, admin = _client(org)
    invoice_model = type(invoice)
    calls = _install_hook(
        monkeypatch, lambda: invoice_model.objects.filter(pk=invoice.pk).update(status="void")
    )
    counts = _counts()

    response = _credit(admin, invoice, 100)

    assert "payments.issue_credit_note" in calls
    assert response.status_code == 400, response.content
    assert response.json() == STATUS_ERROR
    assert _counts() == counts
    assert _snapshot(invoice)["amount_credited"] == 0


def test_admin_demoted_before_the_transaction_gets_403(monkeypatch):
    org = _acme()
    invoice = _invoice(org)
    admin_membership, admin = _client(org)
    before, counts = _snapshot(invoice), _counts()
    membership_model = type(admin_membership)
    calls = _install_hook(
        monkeypatch,
        lambda: membership_model.objects.filter(pk=admin_membership.pk).update(role="member"),
    )

    response = _credit(admin, invoice, 100)

    assert "payments.issue_credit_note" in calls
    _assert_refused(response, 403, FORBIDDEN, invoice, before, counts)


def test_invoice_deleted_before_the_transaction_gets_invalid_pk(monkeypatch):
    org = _acme()
    invoice = _invoice(org)
    invoice_model = type(invoice)
    _, admin = _client(org)
    counts = _counts()
    _install_hook(monkeypatch, lambda: invoice_model.objects.filter(pk=invoice.pk).delete())

    response = _credit(admin, invoice, 100)

    assert response.status_code == 400, response.content
    assert response.json() == {"invoice": [f'Invalid pk "{invoice.pk}" - object does not exist.']}
    assert _counts() == counts
    assert not invoice_model.objects.filter(pk=invoice.pk).exists()


def test_takes_the_invoice_write_lock_first_and_re_reads_inside_the_block(monkeypatch):
    org = _acme()
    invoice = _invoice(org)
    _, admin = _client(org)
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
        response = _credit(admin, invoice, 100)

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
    assert any(sql.startswith("INSERT") and '"payments_creditnote"' in sql for sql in block)
    locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is type(invoice)]
    assert locked, calls
    assert all(in_atomic for in_atomic, _ in locked)
    assert all(
        any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
    )
