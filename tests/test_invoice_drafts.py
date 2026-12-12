from decimal import Decimal

import pytest
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from tests.api import client_for
from tests.factories import make_customer, make_invoice, make_membership, make_org
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

URL = "/api/orgs/acme/invoices/"
NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
PUT_NOT_ALLOWED = {"detail": 'Method "PUT" not allowed.'}
DRAFT_ONLY = {"detail": "Only draft invoices can be changed."}
ARCHIVED = {"customer": ["Customer is archived."]}
CURRENCY_INVALID = {"currency": ["Currency must be a 3-letter code."]}

INVOICE_KEYS = {
    "id", "organization", "customer", "currency", "discount_percent", "number", "status",
    "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited", "amount_refunded",
    "amount_due", "issued_at", "due_at", "period_start", "period_end", "created_at",
    "updated_at", "lines", "subscription",
}  # fmt: skip
LINE_KEYS = {
    "id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate",
    "subtotal", "discount", "tax", "total",
}  # fmt: skip
AMOUNT_KEYS = (
    "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited", "amount_refunded",
    "amount_due",
)  # fmt: skip


def _models():
    return require("invoicing.models")


def _invoice_model():
    return _models().Invoice


def _invalid_pk(field, pk):
    return {field: [f'Invalid pk "{pk}" - object does not exist.']}


def _url(invoice, slug="acme"):
    return f"/api/orgs/{slug}/invoices/{invoice.pk}/"


def _acme():
    return make_org(name="Acme", slug="acme")


def _beta():
    return make_org(name="Beta", slug="beta")


def _client(org, role="member"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _state(invoice):
    fresh = _invoice_model().objects.get(pk=invoice.pk)
    return (
        fresh.customer_id,
        fresh.currency,
        fresh.discount_percent,
        fresh.status,
        fresh.number,
        fresh.total,
        fresh.issued_at,
    )


def _add_line(invoice, **kw):
    kw.setdefault("description", "Consulting")
    kw.setdefault("quantity", 1)
    kw.setdefault("unit_amount", 1000)
    kw.setdefault("subtotal", kw["quantity"] * kw["unit_amount"])
    kw.setdefault("total", kw["subtotal"])
    return _models().LineItem.objects.create(invoice=invoice, **kw)


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


# --- wiring, models, constants ----------------------------------------------------------------


def test_invoicing_is_installed_right_after_audit_and_routed():
    apps = list(settings.INSTALLED_APPS)

    assert "invoicing" in apps
    assert apps.index("invoicing") == apps.index("audit") + 1
    assert resolve(URL).kwargs["org_slug"] == "acme"
    assert resolve("/api/orgs/acme/invoices/7/").kwargs["pk"] == "7"


def test_status_values_and_messages():
    models = _models()
    messages = require("invoicing.messages")

    assert {s.value for s in models.InvoiceStatus} == {
        "draft", "open", "paid", "void", "uncollectible",
    }  # fmt: skip
    assert models.InvoiceStatus.DRAFT == "draft"
    assert models.InvoiceStatus.UNCOLLECTIBLE == "uncollectible"
    assert messages.CUSTOMER_ARCHIVED == "Customer is archived."
    assert messages.DRAFT_ONLY == "Only draft invoices can be changed."
    assert messages.INVOICE_LOCKED == "The invoice is being changed by another request. Try again."
    assert messages.INVALID_PK.format(pk=7) == 'Invalid pk "7" - object does not exist.'


def test_make_invoice_returns_a_valid_saved_draft():
    invoice = make_invoice()

    invoice.full_clean()
    fresh = _invoice_model().objects.get(pk=invoice.pk)
    assert (fresh.currency, fresh.status, fresh.number) == ("USD", "draft", None)
    assert fresh.customer.organization_id == fresh.organization_id
    assert fresh.discount_percent == Decimal("0")
    assert (fresh.period_start, fresh.period_end, fresh.issued_at, fresh.due_at) == (None,) * 4
    assert str(fresh)
    line = _add_line(fresh)
    line.full_clean()
    assert str(line)


def test_amount_due_is_total_less_paid_and_credited():
    invoice = make_invoice(status="open", total=10000, amount_paid=3000, amount_credited=2000)

    assert _invoice_model().objects.get(pk=invoice.pk).amount_due == 5000


def test_database_constraints_on_invoices_and_lines():
    org = _acme()
    make_invoice(organization=org, number="INV-000001")
    make_invoice(organization=org)
    make_invoice(organization=org)  # several drafts without a number do not clash
    make_invoice(organization=_beta(), number="INV-000001")

    with pytest.raises(IntegrityError), transaction.atomic():
        make_invoice(organization=org, number="INV-000001")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_invoice(organization=org, discount_percent=Decimal("100.01"))
    draft = make_invoice(organization=org)
    with pytest.raises(IntegrityError), transaction.atomic():
        _add_line(draft, quantity=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        _add_line(draft, tax_rate=Decimal("101"))

    assert _invoice_model().objects.filter(organization=org).count() == 4
    assert not draft.lines.exists()


def test_deleting_an_invoiced_customer_is_refused():
    invoice = make_invoice(status="open", number="INV-000001")

    with pytest.raises(ProtectedError), transaction.atomic():
        invoice.customer.delete()

    assert _invoice_model().objects.get(pk=invoice.pk).number == "INV-000001"
    assert type(invoice.customer).objects.filter(pk=invoice.customer_id).exists()


def test_deleting_a_draft_cascades_to_its_lines():
    draft = make_invoice()
    line = _add_line(draft)

    draft.delete()

    assert not _models().LineItem.objects.filter(pk=line.pk).exists()


def test_build_invoice_inserts_an_unchecked_draft():
    builders = require("invoicing.builders")
    org = _acme()
    customer = make_customer(organization=org, archived_at=timezone.now())

    invoice = builders.build_invoice(organization=org, customer=customer, currency="EUR")

    fresh = _invoice_model().objects.get(pk=invoice.pk)
    assert (fresh.organization_id, fresh.customer_id, fresh.currency) == (
        org.pk,
        customer.pk,
        "EUR",
    )
    assert (fresh.status, fresh.number, fresh.discount_percent) == ("draft", None, Decimal("0"))


def test_lock_invoice_rechecks_the_caller_and_re_reads_the_invoice():
    services = require("invoicing.services")
    org = _acme()
    draft = make_invoice(organization=org)
    member, _ = _client(org)
    viewer, _ = _client(org, role="viewer")
    missing = draft.pk + 1000

    with transaction.atomic():
        fresh = services.lock_invoice(draft.pk, not_found=NotFound())
        same = services.lock_invoice(
            draft.pk,
            not_found=NotFound(),
            actor=member.user,
            organization_id=org.pk,
            min_role="member",
        )
    assert isinstance(fresh, _invoice_model()) and fresh.pk == same.pk == draft.pk

    with pytest.raises(NotFound), transaction.atomic():
        services.lock_invoice(missing, not_found=NotFound())
    field_error = require("rest_framework.exceptions").ValidationError(_invalid_pk("invoice", 9))
    with pytest.raises(type(field_error)) as raised, transaction.atomic():
        services.lock_invoice(missing, not_found=field_error)
    assert raised.value.detail == {"invoice": ['Invalid pk "9" - object does not exist.']}
    with pytest.raises(PermissionDenied), transaction.atomic():
        services.lock_invoice(
            draft.pk,
            not_found=NotFound(),
            actor=viewer.user,
            organization_id=org.pk,
            min_role="member",
        )


# --- create -----------------------------------------------------------------------------------


def test_member_creates_a_draft():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(
        URL, {"customer": customer.pk, "currency": "EUR", "discount_percent": "10"}
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["organization"] == org.pk
    assert body["customer"] == customer.pk
    assert (body["status"], body["currency"], body["discount_percent"]) == ("draft", "EUR", "10.00")
    assert (body["number"], body["issued_at"], body["due_at"]) == (None, None, None)
    assert {key: body[key] for key in AMOUNT_KEYS} == dict.fromkeys(AMOUNT_KEYS, 0)
    assert body["lines"] == []
    fresh = _invoice_model().objects.get(pk=body["id"])
    assert (fresh.organization_id, fresh.status, fresh.discount_percent) == (
        org.pk, "draft", Decimal("10.00"),
    )  # fmt: skip


def test_currency_is_required():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(URL, {"customer": customer.pk})

    assert response.status_code == 400
    assert response.json() == {"currency": ["This field is required."]}
    assert not _invoice_model().objects.exists()


def test_lower_case_currency_is_stored_upper_case_and_discount_defaults_to_zero():
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(URL, {"customer": customer.pk, "currency": "eur"})

    assert response.status_code == 201, response.content
    assert response.json()["currency"] == "EUR"
    assert response.json()["discount_percent"] == "0.00"
    fresh = _invoice_model().objects.get(pk=response.json()["id"])
    assert (fresh.currency, fresh.discount_percent) == ("EUR", Decimal("0"))


@pytest.mark.parametrize("currency", ["EU1", "EURO", ""])
def test_bad_currency_is_refused(currency):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(URL, {"customer": customer.pk, "currency": currency})

    assert response.status_code == 400
    assert response.json() == CURRENCY_INVALID
    assert not _invoice_model().objects.exists()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("100.01", "Ensure this value is less than or equal to 100."),
        ("-1", "Ensure this value is greater than or equal to 0."),
        ("10.555", "Ensure that there are no more than 2 decimal places."),
    ],
)
def test_discount_percent_out_of_range_is_refused(value, message):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(
        URL, {"customer": customer.pk, "currency": "EUR", "discount_percent": value}
    )

    assert response.status_code == 400
    assert response.json() == {"discount_percent": [message]}
    assert not _invoice_model().objects.exists()


@pytest.mark.parametrize("value", ["0", "100", "99.99"])
def test_discount_percent_bounds_are_inclusive(value):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(
        URL, {"customer": customer.pk, "currency": "EUR", "discount_percent": value}
    )

    assert response.status_code == 201, response.content
    assert response.json()["discount_percent"] == f"{Decimal(value):.2f}"


def test_archived_customer_cannot_be_invoiced():
    org = _acme()
    customer = make_customer(organization=org, archived_at=timezone.now())
    _, client = _client(org)

    response = client.post(URL, {"customer": customer.pk, "currency": "EUR"})

    assert response.status_code == 400
    assert response.json() == ARCHIVED
    assert _invoice_model().objects.filter(organization=org).count() == 0


@pytest.mark.parametrize("which", ["foreign", "unknown"])
def test_foreign_or_unknown_customer_gets_invalid_pk(which):
    org = _acme()
    foreign = make_customer(organization=_beta())
    pk = foreign.pk if which == "foreign" else foreign.pk + 1000
    _, client = _client(org)

    response = client.post(URL, {"customer": pk, "currency": "EUR"})

    assert response.status_code == 400
    assert response.json() == _invalid_pk("customer", pk)
    assert not _invoice_model().objects.exists()


def test_client_values_for_server_set_fields_are_ignored_on_create():
    org = _acme()
    beta = _beta()
    customer = make_customer(organization=org)
    _, client = _client(org)

    response = client.post(
        URL,
        {
            "customer": customer.pk,
            "currency": "EUR",
            "organization": beta.pk,
            "number": "INV-999999",
            "status": "paid",
            "total": 1,
            "amount_due": 0,
            "issued_at": "2020-01-01T00:00:00Z",
            "period_start": "2020-01-01T00:00:00Z",
            "lines": [{"description": "x", "quantity": 1, "unit_amount": 5}],
        },
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["organization"], body["number"], body["status"]) == (org.pk, None, "draft")
    assert (body["total"], body["amount_due"], body["issued_at"]) == (0, 0, None)
    assert (body["period_start"], body["lines"]) == (None, [])
    fresh = _invoice_model().objects.get(pk=body["id"])
    assert (fresh.organization_id, fresh.number, fresh.status) == (org.pk, None, "draft")
    assert (fresh.total, fresh.amount_due, fresh.issued_at, fresh.period_start) == (
        0,
        0,
        None,
        None,
    )
    assert not fresh.lines.exists()


def test_invoice_read_keys_on_create_detail_and_list():
    org = _acme()
    customer = make_customer(organization=org)
    _, member = _client(org)
    _, viewer = _client(org, role="viewer")

    created = member.post(URL, {"customer": customer.pk, "currency": "EUR"})
    assert created.status_code == 201, created.content
    pk = created.json()["id"]
    detail = viewer.get(f"{URL}{pk}/")
    listed = viewer.get(URL)

    assert detail.status_code == 200
    assert listed.status_code == 200
    items = [item for item in listed.json()["results"] if item["id"] == pk]
    assert len(items) == 1
    for body in (created.json(), detail.json(), items[0]):
        assert set(body) == INVOICE_KEYS
        assert (body["organization"], body["customer"]) == (org.pk, customer.pk)
        assert (body["period_start"], body["period_end"]) == (None, None)
    assert list(require("invoicing.serializers").InvoiceReadSerializer.Meta.fields) == [
        "id", "organization", "customer", "currency", "discount_percent", "number", "status",
        "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited",
        "amount_refunded", "amount_due", "issued_at", "due_at", "period_start", "period_end",
        "created_at", "updated_at", "lines", "subscription",
    ]  # fmt: skip


def test_invoice_read_embeds_its_lines_in_line_read_form():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    first = _add_line(draft, description="Setup", quantity=2, unit_amount=1500)
    second = _add_line(draft, description="Support", tax_rate=Decimal("20"), tax=200, total=1200)
    _, viewer = _client(org, role="viewer")

    response = viewer.get(_url(draft))

    assert response.status_code == 200
    lines = response.json()["lines"]
    assert [line["id"] for line in lines] == [first.pk, second.pk]
    assert all(set(line) == LINE_KEYS for line in lines)
    assert lines[0] == {
        "id": first.pk, "invoice": draft.pk, "description": "Setup", "quantity": 2,
        "unit_amount": 1500, "price": None, "tax_rate": "0.00", "subtotal": 3000,
        "discount": 0, "tax": 0, "total": 3000,
    }  # fmt: skip
    assert lines[1]["tax_rate"] == "20.00"


def test_list_shows_only_the_organizations_invoices_newest_first():
    org = _acme()
    older = make_invoice(organization=org)
    newer = make_invoice(organization=org)
    make_invoice(organization=_beta())
    _, viewer = _client(org, role="viewer")

    response = viewer.get(URL)

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert [item["id"] for item in body["results"]] == [newer.pk, older.pk]


# --- PATCH --------------------------------------------------------------------------------------


def test_currency_is_fixed_after_creation():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    _, client = _client(org)

    response = client.patch(_url(draft), {"currency": "USD"})

    assert response.status_code == 200, response.content
    assert response.json()["currency"] == "EUR"
    assert _invoice_model().objects.get(pk=draft.pk).currency == "EUR"


def test_patch_changes_customer_and_discount():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    other = make_customer(organization=org)
    _, client = _client(org)

    response = client.patch(_url(draft), {"customer": other.pk, "discount_percent": "50"})

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["customer"], body["discount_percent"]) == (other.pk, "50.00")
    assert set(body) == INVOICE_KEYS
    fresh = _invoice_model().objects.get(pk=draft.pk)
    assert (fresh.customer_id, fresh.discount_percent) == (other.pk, Decimal("50.00"))


def test_patch_ignores_server_set_fields_and_lines():
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    line = _add_line(draft)
    _, client = _client(org)

    response = client.patch(
        _url(draft),
        {
            "organization": _beta().pk,
            "number": "INV-999999",
            "status": "paid",
            "total": 1,
            "amount_paid": 5,
            "issued_at": "2020-01-01T00:00:00Z",
            "lines": [],
        },
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["organization"], body["number"], body["status"]) == (org.pk, None, "draft")
    assert (body["amount_paid"], body["issued_at"]) == (0, None)
    assert [item["id"] for item in body["lines"]] == [line.pk]
    fresh = _invoice_model().objects.get(pk=draft.pk)
    assert (fresh.organization_id, fresh.number, fresh.status) == (org.pk, None, "draft")
    assert (fresh.amount_paid, fresh.issued_at) == (0, None)
    assert fresh.lines.count() == 1


def test_patch_to_an_archived_customer_is_refused():
    org = _acme()
    draft = make_invoice(organization=org)
    archived = make_customer(organization=org, archived_at=timezone.now())
    _, client = _client(org)

    response = client.patch(_url(draft), {"customer": archived.pk})

    assert response.status_code == 400
    assert response.json() == ARCHIVED
    assert _invoice_model().objects.get(pk=draft.pk).customer_id == draft.customer_id


def test_patch_to_a_foreign_customer_is_refused():
    org = _acme()
    draft = make_invoice(organization=org)
    foreign = make_customer(organization=_beta())
    _, client = _client(org)

    response = client.patch(_url(draft), {"customer": foreign.pk})

    assert response.status_code == 400
    assert response.json() == _invalid_pk("customer", foreign.pk)
    assert _invoice_model().objects.get(pk=draft.pk).customer_id == draft.customer_id


def test_patch_sending_the_current_since_archived_customer_is_not_checked():
    org = _acme()
    draft = make_invoice(organization=org)
    type(draft.customer).objects.filter(pk=draft.customer_id).update(archived_at=timezone.now())
    _, client = _client(org)

    response = client.patch(_url(draft), {"customer": draft.customer_id, "discount_percent": "10"})

    assert response.status_code == 200, response.content
    assert (response.json()["customer"], response.json()["discount_percent"]) == (
        draft.customer_id, "10.00",
    )  # fmt: skip
    fresh = _invoice_model().objects.get(pk=draft.pk)
    assert (fresh.customer_id, fresh.discount_percent) == (draft.customer_id, Decimal("10.00"))


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("100.01", "Ensure this value is less than or equal to 100."),
        ("10.555", "Ensure that there are no more than 2 decimal places."),
    ],
)
def test_patch_validates_discount_percent(value, message):
    org = _acme()
    draft = make_invoice(organization=org, discount_percent=Decimal("5"))
    _, client = _client(org)

    response = client.patch(_url(draft), {"discount_percent": value})

    assert response.status_code == 400
    assert response.json() == {"discount_percent": [message]}
    assert _invoice_model().objects.get(pk=draft.pk).discount_percent == Decimal("5")


# --- draft-only rule and delete -----------------------------------------------------------------


def test_open_invoice_cannot_be_edited_or_deleted():
    org = _acme()
    invoice = make_invoice(
        organization=org,
        status="open",
        number="INV-000001",
        discount_percent=Decimal("10"),
        subtotal=1000,
        discount=100,
        total=900,
    )
    _add_line(invoice)
    before = _state(invoice)
    _, client = _client(org)

    patched = client.patch(_url(invoice), {"discount_percent": "50"})
    deleted = client.delete(_url(invoice))

    for response in (patched, deleted):
        assert response.status_code == 409, response.content
        assert response.json() == DRAFT_ONLY
    assert _state(invoice) == before
    assert _invoice_model().objects.get(pk=invoice.pk).lines.count() == 1


def test_member_deletes_a_draft_with_its_lines():
    org = _acme()
    draft = make_invoice(organization=org)
    lines = [_add_line(draft), _add_line(draft)]
    _, client = _client(org)

    response = client.delete(_url(draft))

    assert response.status_code == 204
    assert not _invoice_model().objects.filter(pk=draft.pk).exists()
    assert not _models().LineItem.objects.filter(pk__in=[line.pk for line in lines]).exists()


# --- roles, methods, tenancy --------------------------------------------------------------------


@pytest.mark.parametrize("role", ["member", "admin", "owner"])
def test_put_is_not_offered(role):
    org = _acme()
    draft = make_invoice(organization=org, currency="EUR")
    before = _state(draft)
    _, client = _client(org, role=role)

    response = client.put(
        _url(draft), {"customer": draft.customer_id, "currency": "USD", "discount_percent": "5"}
    )

    assert response.status_code == 405
    assert response.json() == PUT_NOT_ALLOWED
    assert _state(draft) == before


def test_viewer_reads_but_cannot_write():
    org = _acme()
    customer = make_customer(organization=org)
    draft = make_invoice(organization=org, customer=customer, currency="EUR")
    before = _state(draft)
    _, viewer = _client(org, role="viewer")

    assert viewer.get(URL).status_code == 200
    assert viewer.get(_url(draft)).status_code == 200
    responses = [
        viewer.post(URL, {"customer": customer.pk, "currency": "EUR"}),
        viewer.patch(_url(draft), {"discount_percent": "50"}),
        viewer.delete(_url(draft)),
        viewer.put(_url(draft), {"customer": customer.pk, "discount_percent": "50"}),
    ]

    for response in responses:
        assert response.status_code == 403, response.content
        assert response.json() == FORBIDDEN
    assert _invoice_model().objects.count() == 1
    assert _state(draft) == before


def test_other_organizations_owner_gets_404():
    org = _acme()
    beta = _beta()
    draft = make_invoice(organization=org, currency="EUR")
    before = _state(draft)
    _, beta_owner = _client(beta, role="owner")

    responses = [
        beta_owner.get(_url(draft)),
        beta_owner.patch(_url(draft), {"discount_percent": "50"}),
        beta_owner.delete(_url(draft)),
        beta_owner.get(_url(draft, slug="beta")),
        beta_owner.patch(_url(draft, slug="beta"), {"discount_percent": "50"}),
        beta_owner.delete(_url(draft, slug="beta")),
    ]

    for response in responses:
        assert response.status_code == 404, response.content
        assert response.json() == NOT_FOUND
    assert _state(draft) == before


# --- write lock first ---------------------------------------------------------------------------


def _spy_select_for_update(monkeypatch, ctx_holder):
    calls = []
    original = QuerySet.select_for_update

    def spy(self, *args, **kwargs):
        ctx = ctx_holder[0]
        calls.append(
            (
                self.model,
                transaction.get_connection().in_atomic_block,
                [q["sql"] for q in ctx.captured_queries] if ctx else [],
            )
        )
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy)
    return calls


def _assert_lock_first(ctx, calls, lock_table, model, reads):
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith(f'UPDATE "{lock_table}"'), block[:3]
    for table in reads:
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    locked = [(in_atomic, seen) for spied_model, in_atomic, seen in calls if spied_model is model]
    assert locked, calls
    assert all(in_atomic for in_atomic, _ in locked)
    # Each spied re-read is made once the lock UPDATE has run.
    assert all(any(sql.startswith(f'UPDATE "{lock_table}"') for sql in seen) for _, seen in locked)


def test_create_takes_the_customer_write_lock_first(monkeypatch):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)
    holder = [None]
    calls = _spy_select_for_update(monkeypatch, holder)

    with CaptureQueriesContext(connection) as ctx:
        holder[0] = ctx
        response = client.post(URL, {"customer": customer.pk, "currency": "EUR"})

    assert response.status_code == 201, response.content
    _assert_lock_first(
        ctx,
        calls,
        "customers_customer",
        type(customer),
        ["tenancy_membership", "customers_customer"],
    )
    block = block_statements(ctx)
    assert any(sql.startswith('INSERT INTO "invoicing_invoice"') for sql in block), block


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_patch_and_delete_take_the_invoice_write_lock_first(monkeypatch, method):
    org = _acme()
    draft = make_invoice(organization=org)
    _add_line(draft)
    _, client = _client(org)
    holder = [None]
    calls = _spy_select_for_update(monkeypatch, holder)

    with CaptureQueriesContext(connection) as ctx:
        holder[0] = ctx
        if method == "patch":
            response = client.patch(_url(draft), {"discount_percent": "50"})
        else:
            response = client.delete(_url(draft))

    assert response.status_code == (200 if method == "patch" else 204), response.content
    _assert_lock_first(
        ctx,
        calls,
        "invoicing_invoice",
        _invoice_model(),
        ["tenancy_membership", "invoicing_invoice"],
    )


# --- races injected before the transaction ------------------------------------------------------


def test_customer_archived_before_create_transaction_is_refused(monkeypatch):
    org = _acme()
    customer = make_customer(organization=org)
    make_invoice(organization=org)
    count_before = _invoice_model().objects.filter(organization=org).count()
    _, client = _client(org)
    calls = _install_hook(
        monkeypatch,
        "invoicing.create_invoice",
        lambda: type(customer).objects.filter(pk=customer.pk).update(archived_at=timezone.now()),
    )

    response = client.post(URL, {"customer": customer.pk, "currency": "EUR"})

    assert calls == ["invoicing.create_invoice"]
    assert response.status_code == 400
    assert response.json() == ARCHIVED
    assert _invoice_model().objects.filter(organization=org).count() == count_before


def test_customer_deleted_before_create_transaction_gets_invalid_pk(monkeypatch):
    org = _acme()
    customer = make_customer(organization=org)
    _, client = _client(org)
    _install_hook(
        monkeypatch,
        "invoicing.create_invoice",
        lambda: type(customer).objects.filter(pk=customer.pk).delete(),
    )

    response = client.post(URL, {"customer": customer.pk, "currency": "EUR"})

    assert response.status_code == 400
    assert response.json() == _invalid_pk("customer", customer.pk)
    assert not _invoice_model().objects.exists()


@pytest.mark.parametrize(
    ("method", "point"), [("patch", "invoicing.update_draft"), ("delete", "invoicing.delete_draft")]
)
def test_draft_issued_before_the_transaction_is_refused(monkeypatch, method, point):
    org = _acme()
    draft = make_invoice(organization=org)
    _, client = _client(org)
    calls = _install_hook(
        monkeypatch,
        point,
        lambda: (
            _invoice_model().objects.filter(pk=draft.pk).update(status="open", number="INV-000001")
        ),
    )

    response = getattr(client, method)(_url(draft), {"discount_percent": "50"})

    assert calls == [point]
    assert response.status_code == 409, response.content
    assert response.json() == DRAFT_ONLY
    fresh = _invoice_model().objects.get(pk=draft.pk)
    assert (fresh.status, fresh.number, fresh.discount_percent) == ("open", "INV-000001", 0)


@pytest.mark.parametrize(
    ("method", "point"), [("patch", "invoicing.update_draft"), ("delete", "invoicing.delete_draft")]
)
def test_draft_deleted_before_the_transaction_gets_404(monkeypatch, method, point):
    org = _acme()
    draft = make_invoice(organization=org)
    _, client = _client(org)
    _install_hook(monkeypatch, point, lambda: _invoice_model().objects.filter(pk=draft.pk).delete())

    response = getattr(client, method)(_url(draft), {"discount_percent": "50"})

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND


@pytest.mark.parametrize(
    ("method", "point"),
    [
        ("post", "invoicing.create_invoice"),
        ("patch", "invoicing.update_draft"),
        ("delete", "invoicing.delete_draft"),
    ],
)
@pytest.mark.parametrize(
    ("change", "status", "body"), [("demote", 403, FORBIDDEN), ("remove", 404, NOT_FOUND)]
)
def test_caller_is_rechecked_inside_the_transaction(
    monkeypatch, method, point, change, status, body
):
    org = _acme()
    customer = make_customer(organization=org)
    draft = make_invoice(organization=org, customer=customer)
    before = _state(draft)
    membership, client = _client(org)

    def act():
        rows = type(membership).objects.filter(pk=membership.pk)
        if change == "demote":
            rows.update(role="viewer")
        else:
            rows.delete()

    _install_hook(monkeypatch, point, act)

    if method == "post":
        response = client.post(URL, {"customer": customer.pk, "currency": "EUR"})
    else:
        response = getattr(client, method)(_url(draft), {"discount_percent": "50"})

    assert response.status_code == status, response.content
    assert response.json() == body
    assert _invoice_model().objects.count() == 1
    assert _state(draft) == before
