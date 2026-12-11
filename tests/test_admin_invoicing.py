"""Django admin is view-only for invoicing records; only a draft invoice can be deleted, from its
own delete page, under the write lock."""

import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.contrib import admin as django_admin
from django.core.management import call_command
from django.db import OperationalError, connection
from django.forms.models import model_to_dict
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from tests.factories import (
    make_credit_note,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_payment,
    make_refund,
    make_user,
)
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

LOCKED_MESSAGE = "The invoice is being changed by another request. Try again."
LOCKED_TEMPLATE = "admin/invoicing/invoice/delete_locked.html"
ADMIN_DELETE_POINT = "invoicing.admin_delete"

# (app label, model name) of the six view-only models.
MODELS = (
    ("invoicing", "invoice"),
    ("invoicing", "lineitem"),
    ("invoicing", "invoicesequence"),
    ("payments", "payment"),
    ("payments", "refund"),
    ("payments", "creditnote"),
)


def _model(app_label, model_name):
    from django.apps import apps

    return apps.get_model(app_label, model_name)


def _invoicing():
    return require("invoicing.models")


def _audit_rows():
    return require("audit.models").AuditLog.objects.all()


def _change(obj):
    return f"/admin/{obj._meta.app_label}/{obj._meta.model_name}/{obj.pk}/change/"


def _delete_url(obj_or_label, pk=None):
    if pk is None:
        obj = obj_or_label
        return f"/admin/{obj._meta.app_label}/{obj._meta.model_name}/{obj.pk}/delete/"
    return f"/admin/{obj_or_label}/{pk}/delete/"


def _state(obj):
    return model_to_dict(type(obj).objects.get(pk=obj.pk))


def _counts():
    return {name: _model(app, name).objects.count() for app, name in MODELS}


@pytest.fixture
def root():
    return make_user(username="root", is_staff=True, is_superuser=True)


@pytest.fixture
def admin_client(root):
    client = Client()
    client.force_login(root)
    return client


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def issued(acme):
    """An open invoice with a line, a payment with a refund, a credit note, and acme's
    sequence row."""
    invoice = make_invoice(
        organization=acme,
        currency="EUR",
        status="open",
        number="INV-000001",
        issued_at=datetime(2026, 3, 1, 10, 0, tzinfo=UTC),
        due_at=datetime(2026, 3, 31, 10, 0, tzinfo=UTC),
    )
    line = make_line(invoice=invoice, quantity=2, unit_amount=1500)
    payment = make_payment(invoice=invoice, amount=1000)
    refund = make_refund(payment=payment, amount=200)
    credit_note = make_credit_note(invoice=invoice, amount=500)
    sequence = _invoicing().InvoiceSequence.objects.create(organization=acme, last_number=1)
    return {
        "invoice": invoice,
        "line": line,
        "payment": payment,
        "refund": refund,
        "credit_note": credit_note,
        "sequence": sequence,
    }


def _draft_with_line(org, **kw):
    draft = make_invoice(organization=org, currency="EUR", **kw)
    line = make_line(invoice=draft, quantity=1, unit_amount=1000)
    draft.refresh_from_db()
    return draft, line


# --- Registration ---------------------------------------------------------------------------


def test_six_models_are_registered_view_only_without_inlines():
    invoicing_admin = require("invoicing.admin")
    payments_admin = require("payments.admin")
    view_only = getattr(invoicing_admin, "ViewOnlyAdmin", None)
    assert view_only is not None, "Implement invoicing.admin.ViewOnlyAdmin"
    assert issubclass(view_only, django_admin.ModelAdmin)

    registry = django_admin.site._registry
    expected = {
        ("invoicing", "invoice"): (invoicing_admin, "InvoiceAdmin"),
        ("invoicing", "lineitem"): (invoicing_admin, "LineItemAdmin"),
        ("invoicing", "invoicesequence"): (invoicing_admin, "InvoiceSequenceAdmin"),
        ("payments", "payment"): (payments_admin, "PaymentAdmin"),
        ("payments", "refund"): (payments_admin, "RefundAdmin"),
        ("payments", "creditnote"): (payments_admin, "CreditNoteAdmin"),
    }
    six = set()
    for (app, name), (module, class_name) in expected.items():
        model = _model(app, name)
        six.add(model)
        admin_class = getattr(module, class_name, None)
        assert admin_class is not None, f"Implement {module.__name__}.{class_name}"
        assert issubclass(admin_class, view_only), class_name
        assert isinstance(registry.get(model), admin_class), (model, registry.get(model))

    for model, model_admin in registry.items():
        inline_models = {inline.model for inline in model_admin.inlines}
        if model in six:
            assert not model_admin.inlines, model
        assert not inline_models & six, (model, inline_models)

    call_command("check", fail_level="WARNING")


# --- No add or change -----------------------------------------------------------------------


def test_add_pages_and_posted_change_forms_are_refused(admin_client, acme, issued):
    invoice, line = issued["invoice"], issued["line"]
    payment, sequence = issued["payment"], issued["sequence"]
    draft, _ = _draft_with_line(acme, discount_percent=Decimal("10"))

    for app, name in MODELS:
        url = f"/admin/{app}/{name}/add/"
        assert admin_client.get(url).status_code == 403, url

    posts = [
        (invoice, {"number": "INV-999999", "status": "paid"}),
        (draft, {"discount_percent": "50"}),
        (line, {"quantity": "9"}),
        (payment, {"amount": str(payment.amount + 1000)}),
        (sequence, {"last_number": "0"}),
    ]
    before = {(type(obj), obj.pk): _state(obj) for obj, _ in posts}
    counts = _counts()

    for obj, changes in posts:
        data = {k: v for k, v in model_to_dict(obj).items() if v is not None}
        data.update(changes)
        response = admin_client.post(_change(obj), data)
        assert response.status_code == 403, (_change(obj), response.status_code)

    assert _counts() == counts
    for obj, _ in posts:
        assert _state(obj) == before[(type(obj), obj.pk)], obj
    assert_invoice_consistent(invoice)
    assert_invoice_consistent(draft)

    assert admin_client.get(_change(invoice)).status_code == 200


# --- No delete of issued records ------------------------------------------------------------


def test_issued_records_cannot_be_deleted_and_no_bulk_delete_is_offered(admin_client, acme, issued):
    counts = _counts()
    before = {key: _state(obj) for key, obj in issued.items()}

    for key, obj in issued.items():
        url = _delete_url(obj)
        assert admin_client.get(url).status_code == 403, (key, "GET")
        assert admin_client.post(url, {"post": "yes"}).status_code == 403, (key, "POST")

    for app, name in MODELS:
        changelist = f"/admin/{app}/{name}/"
        page = admin_client.get(changelist)
        assert page.status_code == 200, changelist
        action_form = page.context.get("action_form")
        if action_form is not None:
            choices = [value for value, _ in action_form.fields["action"].choices]
            assert "delete_selected" not in choices, changelist
        obj = next(o for o in issued.values() if o._meta.model_name == name)
        admin_client.post(
            changelist, {"action": "delete_selected", "_selected_action": [obj.pk], "post": "yes"}
        )

    assert _counts() == counts
    for key, obj in issued.items():
        assert _state(obj) == before[key], key


def test_draft_cannot_be_bulk_deleted(admin_client, acme):
    draft, line = _draft_with_line(acme)

    admin_client.post(
        "/admin/invoicing/invoice/",
        {"action": "delete_selected", "_selected_action": [draft.pk], "post": "yes"},
    )

    assert _invoicing().Invoice.objects.filter(pk=draft.pk).exists()
    assert _invoicing().LineItem.objects.filter(pk=line.pk).exists()


# --- Draft delete ---------------------------------------------------------------------------


def test_draft_with_a_line_is_deleted_from_its_delete_page(admin_client, acme):
    draft, line = _draft_with_line(acme)
    other, other_line = _draft_with_line(acme)
    url = _delete_url(draft)

    page = admin_client.get(url)
    assert page.status_code == 200
    # The draft's lines must not block the delete even though lines cannot be deleted alone.
    assert not page.context["perms_lacking"], page.context["perms_lacking"]
    assert not page.context["protected"]

    response = admin_client.post(url, {"post": "yes"})

    assert response.status_code == 302
    assert response.url == reverse("admin:invoicing_invoice_changelist")
    assert not _invoicing().Invoice.objects.filter(pk=draft.pk).exists()
    assert not _invoicing().LineItem.objects.filter(pk=line.pk).exists()
    assert _invoicing().Invoice.objects.filter(pk=other.pk).exists()
    assert _invoicing().LineItem.objects.filter(pk=other_line.pk).exists()


def test_single_draft_line_cannot_be_deleted(admin_client, acme):
    draft, first = _draft_with_line(acme)
    second = make_line(invoice=draft, quantity=3, unit_amount=250)
    draft.refresh_from_db()
    totals = {name: getattr(draft, name) for name in ("subtotal", "discount", "tax", "total")}
    url = _delete_url(first)

    assert admin_client.get(url).status_code == 403
    assert admin_client.post(url, {"post": "yes"}).status_code == 403

    lines = _invoicing().LineItem.objects.filter(invoice=draft)
    assert set(lines.values_list("pk", flat=True)) == {first.pk, second.pk}
    draft.refresh_from_db()
    assert {name: getattr(draft, name) for name in totals} == totals
    assert totals["total"] == sum(line.total for line in lines)
    assert_invoice_consistent(draft)


# --- The guarded delete ---------------------------------------------------------------------


def test_draft_delete_takes_the_write_lock_before_reading_the_status(admin_client, acme):
    draft, _ = _draft_with_line(acme)
    url = _delete_url(draft)

    with CaptureQueriesContext(connection) as ctx:
        response = admin_client.post(url, {"post": "yes"})

    assert response.status_code == 302
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    assert re.search(rf"= '?{draft.pk}'?$", block[0]), block[0]
    invoice_selects = [
        i
        for i, sql in enumerate(block)
        if sql.startswith("SELECT") and 'FROM "invoicing_invoice"' in sql
    ]
    assert invoice_selects and min(invoice_selects) > 0, block
    deletes = [
        i for i, sql in enumerate(block) if sql.startswith('DELETE FROM "invoicing_invoice"')
    ]
    assert deletes and min(deletes) > min(invoice_selects), block
    assert not _invoicing().Invoice.objects.filter(pk=draft.pk).exists()


def test_draft_delete_loses_to_a_finalize_that_commits_first(admin_client, acme, monkeypatch):
    services = require("invoicing.services")
    draft, line = _draft_with_line(acme)
    finalizer = make_membership(organization=acme, role="admin").user
    finalized = {}

    def hook(point, **context):
        if point == ADMIN_DELETE_POINT:
            finalized["invoice"] = services.finalize_invoice(
                draft, actor=finalizer, require_role="admin"
            )

    monkeypatch.setattr("tenancy.hooks.before_transaction", hook)

    response = admin_client.post(_delete_url(draft), {"post": "yes"})

    assert "invoice" in finalized, "the admin delete never reached its hook"
    assert response.status_code == 403
    left = finalized["invoice"]
    fresh = _invoicing().Invoice.objects.get(pk=draft.pk)
    assert fresh.status == "open"
    assert fresh.number == left.number and fresh.number == "INV-000001"
    assert (fresh.issued_at, fresh.due_at, fresh.total) == (left.issued_at, left.due_at, 1000)
    assert fresh.issued_at is not None and fresh.due_at is not None
    assert _invoicing().LineItem.objects.filter(pk=line.pk, invoice=draft).exists()
    assert (
        _audit_rows()
        .filter(action="invoice.finalized", object_type="invoice", object_id=draft.pk)
        .count()
        == 1
    )
    assert_invoice_consistent(fresh)


def test_draft_deleted_before_the_delete_redirects_to_the_admin_index(
    admin_client, acme, monkeypatch, root
):
    draft, _ = _draft_with_line(acme)
    other, other_line = _draft_with_line(acme)
    open_invoice = make_invoice(organization=acme, status="open", number="INV-000001")
    make_line(invoice=open_invoice)
    require("audit.models").AuditLog.objects.create(
        organization=acme, actor=root, action="invoice.finalized", object_type="invoice",
        object_id=open_invoice.pk, from_state="draft", to_state="open", data={},
    )  # fmt: skip
    called = []

    def hook(point, **context):
        if point == ADMIN_DELETE_POINT:
            called.append(context)
            _invoicing().Invoice.objects.filter(pk=draft.pk).delete()

    monkeypatch.setattr("tenancy.hooks.before_transaction", hook)
    invoices = set(_invoicing().Invoice.objects.exclude(pk=draft.pk).values_list("pk", flat=True))
    lines = set(_invoicing().LineItem.objects.exclude(invoice=draft).values_list("pk", flat=True))
    audit = list(_audit_rows().values_list("pk", flat=True))

    response = admin_client.post(_delete_url(draft), {"post": "yes"})

    assert called, "the admin delete never reached its hook"
    assert response.status_code == 302
    assert response.url == reverse("admin:index")
    assert set(_invoicing().Invoice.objects.values_list("pk", flat=True)) == invoices
    assert set(_invoicing().LineItem.objects.values_list("pk", flat=True)) == lines
    assert list(_audit_rows().values_list("pk", flat=True)) == audit
    assert _invoicing().LineItem.objects.filter(invoice=other, pk=other_line.pk).exists()


def test_delete_post_for_an_invoice_that_no_longer_exists_redirects_to_the_admin_index(
    admin_client, acme
):
    gone, _ = _draft_with_line(acme)
    gone_pk = gone.pk
    _invoicing().Invoice.objects.filter(pk=gone_pk).delete()
    other, other_line = _draft_with_line(acme)
    audit = _audit_rows().count()

    response = admin_client.post(_delete_url("invoicing/invoice", gone_pk), {"post": "yes"})

    assert response.status_code == 302
    assert response.url == reverse("admin:index")
    assert _invoicing().Invoice.objects.filter(pk=other.pk).exists()
    assert _invoicing().LineItem.objects.filter(pk=other_line.pk).exists()
    assert _audit_rows().count() == audit


def test_draft_delete_on_a_locked_database_answers_409_and_deletes_nothing(
    admin_client, acme, monkeypatch
):
    draft, line = _draft_with_line(acme)
    draft_before, line_before = _state(draft), _state(line)

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr("tenancy.locking.lock_row", locked)

    response = admin_client.post(_delete_url(draft), {"post": "yes"})

    assert response.status_code == 409
    assert LOCKED_MESSAGE in response.content.decode()
    assert LOCKED_TEMPLATE in [t.name for t in response.templates]
    assert require("invoicing.messages").INVOICE_LOCKED == LOCKED_MESSAGE
    assert _state(draft) == draft_before
    assert _state(line) == line_before
