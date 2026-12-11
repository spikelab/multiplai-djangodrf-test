"""`POST /api/orgs/<slug>/invoices/<id>/finalize/` and the finalize service: numbering, dates,
zero-total settlement, audit, lock order and races."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import IntegrityError, OperationalError, connection, models, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.api import client_for
from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import (
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_price,
    make_product,
)
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}
DRAFT_ONLY = {"detail": "Only draft invoices can be changed."}
NO_LINES = {"detail": "Cannot finalize an invoice with no lines."}
SNAPSHOT_FIELDS = (
    "status", "number", "issued_at", "due_at", "discount_percent", "subtotal", "discount",
    "tax", "total", "amount_paid", "amount_credited", "amount_refunded",
)  # fmt: skip
INVOICING_DIR = Path(__file__).resolve().parent.parent / "invoicing" / "migrations"


def _models():
    return require("invoicing.models")


def _services():
    services = require("invoicing.services")
    for name in ("finalize_invoice", "settle_if_due", "bump_sequence"):
        assert callable(getattr(services, name, None)), f"Implement invoicing.services.{name}"
    return services


def _sequence_model():
    model = getattr(_models(), "InvoiceSequence", None)
    assert model is not None, "Implement invoicing.models.InvoiceSequence"
    return model


def _audit():
    return require("audit.models").AuditLog


def _acme(**kw):
    return make_org(name="Acme", slug="acme", **kw)


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _draft(org, *, unit_amount=1000, lines=1, **kw):
    kw.setdefault("currency", "EUR")
    invoice = make_invoice(organization=org, **kw)
    for _ in range(lines):
        make_line(invoice=invoice, unit_amount=unit_amount)
    invoice.refresh_from_db()
    return invoice


def _url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/finalize/"


def _detail_url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/"


def _snapshot(invoice):
    return _models().Invoice.objects.filter(pk=invoice.pk).values(*SNAPSHOT_FIELDS).get()


def _rows(invoice, action=None):
    rows = _audit().objects.filter(object_type="invoice", object_id=invoice.pk)
    return rows.filter(action=action) if action else rows


def _sequence_of(org):
    return list(_sequence_model().objects.filter(organization=org).values("pk", "last_number"))


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# --- wiring ----------------------------------------------------------------------------------


def test_model_messages_and_exception():
    messages = require("invoicing.messages")
    exceptions = require("invoicing.exceptions")
    conflict = require("tenancy.exceptions").Conflict
    sequence = _sequence_model()

    assert messages.TRANSITION_REFUSED == "Cannot {action} an invoice with status '{status}'."
    assert messages.NO_LINES == "Cannot finalize an invoice with no lines."
    assert issubclass(exceptions.InvoiceStateConflict, conflict)
    assert exceptions.InvoiceStateConflict("x").status_code == 409
    organization = sequence._meta.get_field("organization")
    assert isinstance(organization, models.OneToOneField)
    assert organization.remote_field.on_delete is models.PROTECT
    assert organization.related_model is require("tenancy.models").Organization
    last_number = sequence._meta.get_field("last_number")
    assert isinstance(last_number, models.PositiveIntegerField)
    assert last_number.default == 0


def test_invoice_sequence_is_in_the_regenerated_initial_migration():
    loader = MigrationLoader(None, ignore_no_migrations=True)
    names = {name for app, name in loader.disk_migrations if app == "invoicing"}

    assert "0001_initial" in names
    assert not any(name.startswith("0002_invoicesequence") for name in names), names
    assert not list(INVOICING_DIR.glob("0002_invoicesequence*.py"))
    # Only migrations the plan names may follow 0001_initial.
    assert names <= {"0001_initial", "0002_seed_invoice_sequences", "0003_invoice_subscription"}
    created = [
        op.name
        for op in loader.disk_migrations[("invoicing", "0001_initial")].operations
        if op.__class__.__name__ == "CreateModel"
    ]
    assert "InvoiceSequence" in created, created


# --- transition and numbering ------------------------------------------------------------------


def test_draft_with_a_line_finalizes_to_open():
    org = _acme()
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "open"
    assert body["number"] == "INV-000001"
    assert body["id"] == draft.pk
    assert len(body) == 22 and len(body["lines"]) == 1
    fresh = _snapshot(draft)
    assert (fresh["status"], fresh["number"]) == ("open", "INV-000001")
    assert fresh["issued_at"] is not None and fresh["due_at"] is not None
    assert_invoice_consistent(draft)


def test_consecutive_numbers_and_separate_numbering_per_organization():
    acme = _acme()
    beta = make_org(name="Beta", slug="beta")
    _, acme_client = _client(acme)
    _, beta_client = _client(beta)
    first, second = _draft(acme), _draft(acme)
    beta_draft = _draft(beta)

    numbers = [acme_client.post(_url(d)).json()["number"] for d in (first, second)]
    beta_response = beta_client.post(_url(beta_draft))

    assert numbers == ["INV-000001", "INV-000002"]
    assert _sequence_model().objects.get(organization=acme).last_number == 2
    assert beta_response.status_code == 200, beta_response.content
    assert beta_response.json()["number"] == "INV-000001"
    assert _sequence_model().objects.get(organization=beta).last_number == 1


def test_duplicate_number_in_an_organization_is_refused_by_the_database():
    org = _acme()
    make_invoice(organization=org, status="open", number="INV-000001")

    with pytest.raises(IntegrityError), transaction.atomic():
        make_invoice(organization=org, status="open", number="INV-000001")

    assert _models().Invoice.objects.filter(organization=org, number="INV-000001").count() == 1


def test_second_sequence_row_for_an_organization_is_refused_by_the_database():
    org = _acme()
    sequence = _sequence_model()
    sequence.objects.create(organization=org, last_number=3)

    with pytest.raises(IntegrityError), transaction.atomic():
        sequence.objects.create(organization=org, last_number=0)

    assert _sequence_of(org)[0]["last_number"] == 3
    assert len(_sequence_of(org)) == 1


def test_sequence_row_recreated_from_the_highest_used_number():
    org = _acme()
    _, client = _client(org)
    for draft in [_draft(org) for _ in range(3)]:
        assert client.post(_url(draft)).status_code == 200
    _sequence_model().objects.filter(organization=org).delete()
    draft = _draft(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    assert response.json()["number"] == "INV-000004"
    rows = _sequence_of(org)
    assert len(rows) == 1 and rows[0]["last_number"] == 4


def test_first_finalize_with_no_sequence_row_creates_it():
    org = _acme()
    _sequence_model().objects.filter(organization=org).delete()
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    assert response.json()["number"] == "INV-000001"
    rows = _sequence_of(org)
    assert len(rows) == 1 and rows[0]["last_number"] == 1


def test_number_of_a_deleted_invoice_is_not_reissued():
    org = _acme()
    _, client = _client(org)
    first, second = _draft(org), _draft(org)
    assert client.post(_url(first)).json()["number"] == "INV-000001"
    assert client.post(_url(second)).json()["number"] == "INV-000002"
    _models().Invoice.objects.filter(pk=second.pk).delete()
    third = _draft(org)

    response = client.post(_url(third))

    assert response.status_code == 200, response.content
    assert response.json()["number"] == "INV-000003"


def test_bump_sequence_adds_one_and_returns_the_new_value():
    services = _services()
    org = _acme()
    _sequence_model().objects.create(organization=org, last_number=7)

    assert services.bump_sequence(org.pk) == 8
    assert services.bump_sequence(org.pk) == 9
    assert _sequence_of(org)[0]["last_number"] == 9


# --- refusals ----------------------------------------------------------------------------------


def test_empty_draft_is_refused_and_does_not_consume_a_number():
    org = _acme()
    empty = make_invoice(organization=org, currency="EUR")
    _, client = _client(org)
    audit_before = _audit().objects.count()

    response = client.post(_url(empty))

    assert response.status_code == 400, response.content
    assert response.json() == NO_LINES
    fresh = _snapshot(empty)
    assert (fresh["status"], fresh["number"], fresh["issued_at"]) == ("draft", None, None)
    assert _audit().objects.count() == audit_before
    assert all(row["last_number"] == 0 for row in _sequence_of(org))

    after = client.post(_url(_draft(org)))
    assert after.status_code == 200, after.content
    assert after.json()["number"] == "INV-000001"


@pytest.mark.parametrize("status", ["open", "paid", "void", "uncollectible"])
def test_finalize_on_a_non_draft_is_refused_and_changes_nothing(status):
    org = _acme()
    invoice = _draft(org)
    _models().Invoice.objects.filter(pk=invoice.pk).update(
        status=status,
        number="INV-000009",
        issued_at=datetime(2026, 1, 1, tzinfo=UTC),
        due_at=datetime(2026, 1, 31, tzinfo=UTC),
        amount_paid=1000 if status == "paid" else 0,
    )
    _, client = _client(org)
    before = _snapshot(invoice)
    sequence_before = _sequence_of(org)
    audit_before = _audit().objects.count()

    response = client.post(_url(invoice))

    assert response.status_code == 409, response.content
    assert response.json() == {"detail": f"Cannot finalize an invoice with status '{status}'."}
    assert _snapshot(invoice) == before
    assert _sequence_of(org) == sequence_before
    assert _audit().objects.count() == audit_before


def test_service_refusal_is_an_invoice_state_conflict():
    services = _services()
    exceptions = require("invoicing.exceptions")
    org = _acme()
    invoice = _draft(org)
    stale = _models().Invoice.objects.get(pk=invoice.pk)
    _models().Invoice.objects.filter(pk=invoice.pk).update(status="void")

    # The stale instance still says draft: only the fresh read counts.
    with pytest.raises(exceptions.InvoiceStateConflict) as excinfo:
        services.finalize_invoice(stale, actor=None)

    assert str(excinfo.value.detail) == "Cannot finalize an invoice with status 'void'."
    assert _snapshot(invoice)["number"] is None


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_cannot_finalize(role):
    org = _acme()
    draft = _draft(org)
    _, client = _client(org, role=role)
    before = _snapshot(draft)

    response = client.post(_url(draft))

    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _snapshot(draft) == before
    assert not _rows(draft).exists()


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owner_and_admin_can_finalize(role):
    org = _acme()
    draft = _draft(org)
    _, client = _client(org, role=role)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "open"


# --- dates -------------------------------------------------------------------------------------


def test_dates_follow_the_frozen_clock_and_the_payment_terms(monkeypatch):
    freeze(monkeypatch, datetime(2026, 3, 1, 10, 0, tzinfo=UTC))
    org = _acme(payment_terms_days=14)
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    body = response.json()
    assert _dt(body["issued_at"]) == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert _dt(body["due_at"]) == datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    fresh = _snapshot(draft)
    assert fresh["issued_at"] == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert fresh["due_at"] == datetime(2026, 3, 15, 10, 0, tzinfo=UTC)


def test_changed_terms_apply_to_the_next_finalize_only(monkeypatch):
    freeze(monkeypatch, datetime(2026, 3, 1, 10, 0, tzinfo=UTC))
    org = _acme(payment_terms_days=14)
    _, admin = _client(org)
    _, owner = _client(org, role="owner")
    earlier, later = _draft(org), _draft(org)
    assert admin.post(_url(earlier)).status_code == 200
    earlier_due = _snapshot(earlier)["due_at"]

    changed = owner.patch("/api/orgs/acme/", {"payment_terms_days": 30})
    assert changed.status_code == 200, changed.content
    response = admin.post(_url(later))

    assert response.status_code == 200, response.content
    fresh = _snapshot(later)
    assert fresh["due_at"] - fresh["issued_at"] == timedelta(days=30)
    assert _snapshot(earlier)["due_at"] == earlier_due


def test_service_uses_explicit_issued_at_and_fresh_organization_terms():
    services = _services()
    org = _acme(payment_terms_days=14)
    draft = _draft(org)
    # The instance passed in still carries the old terms on its cached organization.
    draft.organization.payment_terms_days = 14
    type(org).objects.filter(pk=org.pk).update(payment_terms_days=30)

    result = services.finalize_invoice(
        draft, actor=None, issued_at=datetime(2026, 1, 31, tzinfo=UTC)
    )

    assert result.status == "open"
    fresh = _snapshot(draft)
    assert fresh["status"] == "open"
    assert fresh["issued_at"] == datetime(2026, 1, 31, tzinfo=UTC)
    assert fresh["due_at"] == datetime(2026, 3, 2, tzinfo=UTC)


# --- zero total --------------------------------------------------------------------------------


def test_zero_total_draft_is_paid_on_finalize_with_two_audit_rows():
    org = _acme()
    draft = _draft(org, unit_amount=0)
    membership, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "paid"
    assert body["number"] == "INV-000001"
    assert body["issued_at"] is not None and body["due_at"] is not None
    assert (body["total"], body["amount_due"]) == (0, 0)
    assert _snapshot(draft)["status"] == "paid"
    finalized = list(_rows(draft, "invoice.finalized"))
    paid = list(_rows(draft, "invoice.paid"))
    assert len(finalized) == 1 and len(paid) == 1
    assert (finalized[0].from_state, finalized[0].to_state) == ("draft", "open")
    assert (paid[0].from_state, paid[0].to_state) == ("open", "paid")
    assert finalized[0].data["status"] == "open"
    assert paid[0].data["status"] == "paid"
    assert finalized[0].actor_id == paid[0].actor_id == membership.user.pk
    assert _rows(draft).count() == 2
    assert_invoice_consistent(draft)


def test_full_discount_draft_is_paid_on_finalize():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR", discount_percent=Decimal("100"))
    make_line(invoice=draft, unit_amount=1000, tax_rate=Decimal("20"))
    _, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["total"], body["amount_due"]) == ("paid", 0, 0)
    assert_invoice_consistent(draft)


@pytest.mark.parametrize(
    ("status", "amounts", "settled"),
    [
        ("open", {"total": 1000, "amount_paid": 1000}, True),
        ("uncollectible", {"total": 500, "amount_paid": 300, "amount_credited": 200}, True),
        ("open", {"total": 1000, "amount_paid": 400}, False),
        ("draft", {"total": 0}, False),
        ("void", {"total": 1000, "amount_paid": 1000}, False),
        ("paid", {"total": 1000, "amount_paid": 1000}, False),
    ],
)
def test_settle_if_due_pays_only_a_cleared_open_or_uncollectible_invoice(status, amounts, settled):
    services = _services()
    org = _acme()
    actor = make_membership(organization=org, role="admin").user
    invoice = make_invoice(organization=org, status=status, number="INV-000001", **amounts)
    fresh = _models().Invoice.objects.get(pk=invoice.pk)

    result = services.settle_if_due(fresh, actor=actor)

    expected = "paid" if settled else status
    assert result.status == expected
    assert _snapshot(invoice)["status"] == expected
    rows = list(_rows(invoice, "invoice.paid"))
    if settled:
        assert len(rows) == 1
        assert (rows[0].from_state, rows[0].to_state) == (status, "paid")
        assert rows[0].actor_id == actor.pk
        assert rows[0].data["status"] == "paid"
    else:
        assert rows == []


# --- audit -------------------------------------------------------------------------------------


def test_service_with_no_actor_writes_one_finalized_row_with_a_null_actor():
    services = _services()
    org = _acme()
    draft = _draft(org)

    services.finalize_invoice(draft, actor=None)

    rows = list(_rows(draft, "invoice.finalized"))
    assert len(rows) == 1
    assert rows[0].actor_id is None
    assert (rows[0].from_state, rows[0].to_state) == ("draft", "open")
    assert rows[0].organization_id == org.pk
    assert not _rows(draft, "invoice.paid").exists()


def test_api_finalize_audits_the_admin_with_the_read_form_as_data():
    org = _acme()
    draft = _draft(org)
    membership, client = _client(org)

    response = client.post(_url(draft))
    detail = client.get(_detail_url(draft))

    assert response.status_code == 200, response.content
    rows = list(_rows(draft, "invoice.finalized"))
    assert len(rows) == 1
    assert rows[0].actor_id == membership.user.pk
    assert rows[0].data == detail.json() == response.json()


# --- kept on finalize --------------------------------------------------------------------------


def test_draft_whose_customer_was_archived_can_be_finalized():
    org = _acme()
    customer = make_customer(organization=org)
    draft = _draft(org, customer=customer)
    type(customer).objects.filter(pk=customer.pk).update(archived_at=timezone.now())
    _, client = _client(org)

    response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "open"
    assert response.json()["number"] == "INV-000001"


def test_line_keeps_a_price_deactivated_before_finalize():
    org = _acme()
    price = make_price(product=make_product(organization=org), currency="EUR", unit_amount=1999)
    draft = make_invoice(organization=org, currency="EUR")
    _, member = _client(org, role="member")
    _, admin = _client(org)
    added = member.post(
        "/api/orgs/acme/invoice-lines/",
        {"invoice": draft.pk, "description": "Plan", "quantity": 1, "price": price.pk},
    )
    assert added.status_code == 201, added.content
    deactivated = admin.patch(f"/api/orgs/acme/prices/{price.pk}/", {"active": False})
    assert deactivated.status_code == 200, deactivated.content

    response = admin.post(_url(draft))

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "open"
    line = _models().LineItem.objects.get(invoice=draft)
    assert (line.price_id, line.unit_amount) == (price.pk, 1999)
    assert_invoice_consistent(draft)


def test_deactivating_a_price_after_finalize_keeps_the_issued_amounts():
    org = _acme()
    price = make_price(product=make_product(organization=org), currency="EUR", unit_amount=1999)
    draft = make_invoice(organization=org, currency="EUR")
    make_line(invoice=draft, price=price, unit_amount=1999, quantity=2)
    _, admin = _client(org)
    assert admin.post(_url(draft)).status_code == 200
    before = admin.get(_detail_url(draft)).json()["lines"]

    deactivated = admin.patch(f"/api/orgs/acme/prices/{price.pk}/", {"active": False})
    after = admin.get(_detail_url(draft)).json()

    assert deactivated.status_code == 200, deactivated.content
    assert (
        [(x["unit_amount"], x["total"]) for x in after["lines"]]
        == [(x["unit_amount"], x["total"]) for x in before]
        == [(1999, 3998)]
    )
    assert after["total"] == 3998


# --- lock order --------------------------------------------------------------------------------


def test_finalize_takes_the_invoice_write_lock_first_and_re_reads_inside_the_block(monkeypatch):
    org = _acme()
    draft = _draft(org)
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
        response = client.post(_url(draft))

    assert response.status_code == 200, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    for table in ("tenancy_membership", "invoicing_invoice", "invoicing_invoicesequence"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    for model in (_models().Invoice, _sequence_model()):
        locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is model]
        assert locked, (model, calls)
        assert all(in_atomic for in_atomic, _ in locked)
        assert all(
            any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
        )


# --- races injected before the transaction -----------------------------------------------------


def test_admin_demoted_before_the_transaction_gets_403(monkeypatch):
    org = _acme()
    draft = _draft(org)
    _sequence_model().objects.create(organization=org, last_number=5)
    membership, client = _client(org)
    sequence_before = _sequence_of(org)
    calls = _install_hook(
        monkeypatch,
        "invoicing.finalize_invoice",
        lambda: type(membership).objects.filter(pk=membership.pk).update(role="member"),
    )

    response = client.post(_url(draft))

    assert "invoicing.finalize_invoice" in calls
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    fresh = _snapshot(draft)
    assert (fresh["status"], fresh["number"]) == ("draft", None)
    assert _sequence_of(org) == sequence_before
    assert not _rows(draft, "invoice.finalized").exists()


def _finalize_as(user, invoice):
    def action():
        _services().finalize_invoice(invoice, actor=user, require_role="admin")

    return action


def test_line_added_while_the_draft_is_finalized_gets_409(monkeypatch):
    org = _acme()
    draft = _draft(org)
    admin, _ = _client(org)
    _, member = _client(org, role="member")
    calls = _install_hook(monkeypatch, "invoicing.add_line", _finalize_as(admin.user, draft))

    response = member.post(
        "/api/orgs/acme/invoice-lines/",
        {"invoice": draft.pk, "description": "Extra", "quantity": 1, "unit_amount": 500},
    )

    assert "invoicing.add_line" in calls
    assert response.status_code == 409, response.content
    assert response.json() == DRAFT_ONLY
    fresh = _snapshot(draft)
    assert (fresh["status"], fresh["total"]) == ("open", 1000)
    assert _models().LineItem.objects.filter(invoice=draft).count() == 1
    rows = list(_rows(draft, "invoice.finalized"))
    assert len(rows) == 1 and rows[0].data["total"] == 1000
    assert_invoice_consistent(draft)


@pytest.mark.parametrize(
    ("method", "point"),
    [("patch", "invoicing.update_draft"), ("delete", "invoicing.delete_draft")],
)
def test_draft_patch_and_delete_lose_to_a_finalize(monkeypatch, method, point):
    org = _acme()
    draft = _draft(org)
    admin, _ = _client(org)
    _, member = _client(org, role="member")
    calls = _install_hook(monkeypatch, point, _finalize_as(admin.user, draft))

    if method == "patch":
        response = member.patch(_detail_url(draft), {"discount_percent": "50"})
    else:
        response = member.delete(_detail_url(draft))

    assert point in calls
    assert response.status_code == 409, response.content
    assert response.json() == DRAFT_ONLY
    fresh = _snapshot(draft)
    assert fresh["status"] == "open"
    assert (fresh["discount_percent"], fresh["total"]) == (Decimal("0"), 1000)
    assert_invoice_consistent(draft)


# --- locked database ---------------------------------------------------------------------------


def test_service_passes_a_locked_database_on_to_its_caller(monkeypatch):
    services = _services()
    org = _acme()
    draft = _draft(org)
    _sequence_model().objects.create(organization=org, last_number=2)
    sequence_before = _sequence_of(org)

    def locked(organization_id):
        raise OperationalError("database is locked")

    monkeypatch.setattr(services, "bump_sequence", locked)

    with pytest.raises(OperationalError, match="database is locked"):
        services.finalize_invoice(draft, actor=None)

    fresh = _snapshot(draft)
    assert (fresh["status"], fresh["number"], fresh["issued_at"], fresh["due_at"]) == (
        "draft",
        None,
        None,
        None,
    )
    assert _sequence_of(org) == sequence_before
    assert not _rows(draft).exists()


# --- file-based races --------------------------------------------------------------------------


def test_two_drafts_finalized_at_the_same_time(tmp_path):
    result = run_scenario("invoicing.concurrent_finalize_two_drafts", tmp_path)

    assert [r["status"] for r in result["responses"]] == [200, 200], result["responses"]
    assert sorted(r["body"]["number"] for r in result["responses"]) == [
        "INV-000001",
        "INV-000002",
    ]
    assert sorted(result["numbers"]) == ["INV-000001", "INV-000002"]
    assert result["sequence_rows"] == 1
    assert result["last_number"] == 2


def test_same_draft_finalized_twice_at_the_same_time(tmp_path):
    result = run_scenario("invoicing.concurrent_finalize_same_draft", tmp_path)

    responses = sorted(result["responses"], key=lambda r: r["status"])
    assert [r["status"] for r in responses] == [200, 409], result["responses"]
    assert responses[0]["body"]["number"] == "INV-000001"
    assert responses[1]["body"] == {"detail": "Cannot finalize an invoice with status 'open'."}
    assert result["numbered_invoices"] == 1
    assert result["finalized_rows"] == 1
    assert result["last_number"] == 1


def test_line_change_and_finalize_at_the_same_time(tmp_path):
    result = run_scenario("invoicing.concurrent_line_and_finalize", tmp_path)

    finalize, line = result["finalize"], result["line"]
    assert 500 not in (finalize["status"], line["status"]), result
    assert finalize["status"] == 200, result
    assert line["status"] in (201, 409), result
    if line["status"] == 201:
        assert (result["line_count"], result["total"]) == (2, 1500)
    else:
        assert line["body"] == DRAFT_ONLY
        assert (result["line_count"], result["total"]) == (1, 1000)
    assert result["status"] == "open"
    assert result["total"] == result["line_total_sum"] == result["finalized_total"]
