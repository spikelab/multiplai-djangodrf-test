"""`POST …/invoices/<id>/void/` and `POST …/invoices/<id>/mark-uncollectible/`: transitions,
refusals, audit, roles, number reuse and lock order."""

from datetime import UTC, datetime

import pytest
from django.db import connection, transaction
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.factories import make_invoice, make_line, make_membership, make_org
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}
SNAPSHOT_FIELDS = (
    "status", "number", "issued_at", "due_at", "customer_id", "currency", "discount_percent",
    "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited", "amount_refunded",
)  # fmt: skip
READ_KEYS = {
    "id", "organization", "customer", "currency", "discount_percent", "number", "status",
    "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited", "amount_refunded",
    "amount_due", "issued_at", "due_at", "period_start", "period_end", "created_at",
    "updated_at", "lines",
}  # fmt: skip
ISSUED = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
DUE = datetime(2026, 3, 31, 10, 0, tzinfo=UTC)

# URL segment, the action word of the refused-transition message, the audit event and the status
# a success leaves.
VOID = ("void", "void", "invoice.voided", "void")
MARK = ("mark-uncollectible", "mark uncollectible", "invoice.marked_uncollectible", "uncollectible")


def _models():
    return require("invoicing.models")


def _services():
    services = require("invoicing.services")
    for name in ("void_invoice", "mark_uncollectible"):
        assert callable(getattr(services, name, None)), f"Implement invoicing.services.{name}"
    return services


def _audit():
    return require("audit.models").AuditLog


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _invoice(org, status, *, number="INV-000001", amount_paid=0, amount_credited=0):
    """An issued invoice with one line of 10000, put straight into `status`."""
    invoice = make_invoice(organization=org, currency="EUR")
    make_line(invoice=invoice, unit_amount=10000)
    fields = {"status": status}
    if status != "draft":
        fields.update(number=number, issued_at=ISSUED, due_at=DUE)
    if status == "paid":
        amount_paid = 10000
    fields.update(amount_paid=amount_paid, amount_credited=amount_credited)
    _models().Invoice.objects.filter(pk=invoice.pk).update(**fields)
    invoice.refresh_from_db()
    return invoice


def _url(invoice, segment):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/{segment}/"


def _detail_url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/"


def _snapshot(invoice):
    return _models().Invoice.objects.filter(pk=invoice.pk).values(*SNAPSHOT_FIELDS).get()


def _rows(invoice, action=None):
    rows = _audit().objects.filter(object_type="invoice", object_id=invoice.pk)
    return rows.filter(action=action) if action else rows


# --- allowed transitions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "action"),
    [
        pytest.param("open", VOID, id="open-to-void"),
        pytest.param("open", MARK, id="open-to-uncollectible"),
        pytest.param("uncollectible", VOID, id="uncollectible-to-void"),
    ],
)
def test_allowed_transition_returns_the_new_status_and_writes_one_audit_row(start, action):
    segment, _, event, target = action
    org = _acme()
    # A partial payment and a credit note are left as recorded.
    invoice = _invoice(org, start, amount_paid=3000, amount_credited=1000)
    membership, client = _client(org)
    before = _snapshot(invoice)

    response = client.post(_url(invoice, segment))

    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == READ_KEYS
    assert body["id"] == invoice.pk
    assert body["status"] == target
    assert body["number"] == "INV-000001"
    amounts = ("amount_paid", "amount_credited", "amount_refunded")
    assert [body[name] for name in amounts] == [3000, 1000, 0]
    assert body["amount_due"] == 6000
    after = _snapshot(invoice)
    assert after == {**before, "status": target}
    rows = list(_rows(invoice))
    assert len(rows) == 1
    row = rows[0]
    assert (row.action, row.from_state, row.to_state) == (event, start, target)
    assert row.actor_id == membership.user.pk
    assert row.organization_id == org.pk
    assert row.data == client.get(_detail_url(invoice)).json() == body
    assert_invoice_consistent(invoice)


# --- refused transitions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "action"),
    [
        pytest.param("draft", VOID, id="void-draft"),
        pytest.param("paid", VOID, id="void-paid"),
        pytest.param("void", VOID, id="void-void"),
        pytest.param("draft", MARK, id="mark-draft"),
        pytest.param("paid", MARK, id="mark-paid"),
        pytest.param("void", MARK, id="mark-void"),
        pytest.param("uncollectible", MARK, id="mark-uncollectible"),
    ],
)
def test_refused_transition_gives_409_and_changes_nothing(start, action):
    segment, word, _, _ = action
    org = _acme()
    invoice = _invoice(org, start)
    _, client = _client(org)
    before = _snapshot(invoice)
    audit_before = _audit().objects.count()

    response = client.post(_url(invoice, segment))

    assert response.status_code == 409, response.content
    assert response.json() == {"detail": f"Cannot {word} an invoice with status '{start}'."}
    assert _snapshot(invoice) == before
    assert _audit().objects.count() == audit_before


def test_voiding_a_paid_invoice_is_refused():
    org = _acme()
    invoice = _invoice(org, "paid")
    _, client = _client(org)

    response = client.post(_url(invoice, "void"))

    assert response.status_code == 409, response.content
    assert response.json() == {"detail": "Cannot void an invoice with status 'paid'."}
    assert client.get(_detail_url(invoice)).json()["status"] == "paid"


@pytest.mark.parametrize(
    ("service", "word"), [("void_invoice", "void"), ("mark_uncollectible", "mark uncollectible")]
)
def test_service_checks_the_fresh_status_not_the_stale_instance(service, word):
    services = _services()
    exceptions = require("invoicing.exceptions")
    org = _acme()
    invoice = _invoice(org, "open")
    membership, _ = _client(org)
    stale = _models().Invoice.objects.get(pk=invoice.pk)
    _models().Invoice.objects.filter(pk=invoice.pk).update(status="paid", amount_paid=10000)
    before = _snapshot(invoice)

    # The stale instance still says open: only the fresh read counts.
    with pytest.raises(exceptions.InvoiceStateConflict) as excinfo:
        getattr(services, service)(invoice=stale, actor=membership.user)

    assert str(excinfo.value.detail) == f"Cannot {word} an invoice with status 'paid'."
    assert excinfo.value.status_code == 409
    assert _snapshot(invoice) == before
    assert not _rows(invoice).exists()


@pytest.mark.parametrize("service", ["void_invoice", "mark_uncollectible"])
def test_service_returns_the_saved_invoice(service):
    services = _services()
    org = _acme()
    invoice = _invoice(org, "open")
    membership, _ = _client(org)

    result = getattr(services, service)(invoice=invoice, actor=membership.user)

    expected = "void" if service == "void_invoice" else "uncollectible"
    assert isinstance(result, _models().Invoice)
    assert result.pk == invoice.pk
    assert result.status == expected
    assert _snapshot(invoice)["status"] == expected


# --- audit -------------------------------------------------------------------------------------


def test_mark_uncollectible_then_void_writes_one_row_each_with_the_read_form_at_that_moment():
    org = _acme()
    invoice = _invoice(org, "open")
    membership, client = _client(org)

    marked = client.post(_url(invoice, "mark-uncollectible"))
    after_mark = client.get(_detail_url(invoice)).json()
    voided = client.post(_url(invoice, "void"))
    after_void = client.get(_detail_url(invoice)).json()

    assert (marked.status_code, voided.status_code) == (200, 200), (marked.content, voided.content)
    marked_rows = list(_rows(invoice, "invoice.marked_uncollectible"))
    voided_rows = list(_rows(invoice, "invoice.voided"))
    assert len(marked_rows) == 1 and len(voided_rows) == 1
    assert _rows(invoice).count() == 2
    mark_row, void_row = marked_rows[0], voided_rows[0]
    assert (mark_row.from_state, mark_row.to_state) == ("open", "uncollectible")
    assert (void_row.from_state, void_row.to_state) == ("uncollectible", "void")
    assert mark_row.actor_id == void_row.actor_id == membership.user.pk
    assert mark_row.data == after_mark
    assert mark_row.data["status"] == "uncollectible"
    assert void_row.data == after_void
    assert void_row.data["status"] == "void"


# --- numbering ---------------------------------------------------------------------------------


def test_voided_number_is_not_reused():
    org = _acme()
    _, client = _client(org)
    first = make_invoice(organization=org, currency="EUR")
    make_line(invoice=first)
    second = make_invoice(organization=org, currency="EUR")
    make_line(invoice=second)

    finalized = client.post(_url(first, "finalize"))
    voided = client.post(_url(first, "void"))
    next_one = client.post(_url(second, "finalize"))

    assert finalized.status_code == 200, finalized.content
    assert finalized.json()["number"] == "INV-000001"
    assert voided.status_code == 200, voided.content
    assert voided.json()["number"] == "INV-000001"
    assert next_one.status_code == 200, next_one.content
    assert next_one.json()["number"] == "INV-000002"


# --- roles -------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["member", "viewer"])
@pytest.mark.parametrize("segment", ["void", "mark-uncollectible"])
def test_member_and_viewer_are_refused(role, segment):
    org = _acme()
    invoice = _invoice(org, "open")
    _, client = _client(org, role=role)
    before = _snapshot(invoice)

    response = client.post(_url(invoice, segment))

    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _snapshot(invoice) == before
    assert not _rows(invoice).exists()


@pytest.mark.parametrize("role", ["admin", "owner"])
def test_admin_and_owner_mark_uncollectible_and_void(role):
    org = _acme()
    invoice = _invoice(org, "open")
    _, client = _client(org, role=role)

    marked = client.post(_url(invoice, "mark-uncollectible"))
    voided = client.post(_url(invoice, "void"))

    assert marked.status_code == 200, marked.content
    assert marked.json()["status"] == "uncollectible"
    assert voided.status_code == 200, voided.content
    assert voided.json()["status"] == "void"
    assert _snapshot(invoice)["status"] == "void"


@pytest.mark.parametrize(
    ("segment", "point"),
    [("void", "invoicing.void_invoice"), ("mark-uncollectible", "invoicing.mark_uncollectible")],
)
def test_admin_demoted_before_the_transaction_gets_403(monkeypatch, segment, point):
    hooks = require("tenancy.hooks")
    org = _acme()
    invoice = _invoice(org, "open")
    membership, client = _client(org)
    before = _snapshot(invoice)
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            type(membership).objects.filter(pk=membership.pk).update(role="member")

    monkeypatch.setattr(hooks, "before_transaction", hook)

    response = client.post(_url(invoice, segment))

    assert point in calls
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _snapshot(invoice) == before
    assert not _rows(invoice).exists()


# --- lock order --------------------------------------------------------------------------------


@pytest.mark.parametrize("segment", ["void", "mark-uncollectible"])
def test_takes_the_invoice_write_lock_first_and_re_reads_inside_the_block(monkeypatch, segment):
    org = _acme()
    invoice = _invoice(org, "open")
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
        response = client.post(_url(invoice, segment))

    assert response.status_code == 200, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    assert block[0].endswith(f"= {invoice.pk}"), block[0]
    for table in ("tenancy_membership", "invoicing_invoice"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is _models().Invoice]
    assert locked, calls
    assert all(in_atomic for in_atomic, _ in locked)
    assert all(
        any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
    )
