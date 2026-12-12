"""`/api/orgs/<slug>/invoice-lines/`: adding, editing and removing lines of draft invoices."""

from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.models import ProtectedError
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import resolve

from tests.api import client_for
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

LINES_URL = "/api/orgs/acme/invoice-lines/"
NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
PUT_NOT_ALLOWED = {"detail": 'Method "PUT" not allowed.'}
DRAFT_ONLY = {"detail": "Only draft invoices can be changed."}
PRICE_INACTIVE = {"price": ["Price is not active."]}
PRICE_MISMATCH_EUR = {"price": ["Price currency must match the invoice currency (EUR)."]}
LINE_KEYS = {
    "id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate",
    "subtotal", "discount", "tax", "total",
}  # fmt: skip
LINE_FIELDS = (
    "invoice_id", "description", "quantity", "unit_amount", "price_id", "tax_rate",
    "subtotal", "discount", "tax", "total",
)  # fmt: skip


def _models():
    return require("invoicing.models")


def _invalid_pk(field, pk):
    return {field: [f'Invalid pk "{pk}" - object does not exist.']}


def _line_url(line, slug="acme"):
    return f"/api/orgs/{slug}/invoice-lines/{line.pk}/"


def _acme():
    return make_org(name="Acme", slug="acme")


def _beta():
    return make_org(name="Beta", slug="beta")


def _client(org, role="member"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _draft(org, **kw):
    kw.setdefault("currency", "EUR")
    return make_invoice(organization=org, **kw)


def _price(org, **kw):
    kw.setdefault("currency", "EUR")
    kw.setdefault("unit_amount", 1999)
    return make_price(product=make_product(organization=org), **kw)


def _priced_line(draft, price, **kw):
    return make_line(invoice=draft, price=price, unit_amount=price.unit_amount, **kw)


def _payload(invoice, **kw):
    return {"invoice": invoice.pk, "description": "Consulting", "quantity": 1, **kw}


def _totals(invoice):
    fresh = _models().Invoice.objects.get(pk=invoice.pk)
    return (fresh.subtotal, fresh.discount, fresh.tax, fresh.total)


def _lines(invoice):
    return list(
        _models()
        .LineItem.objects.filter(invoice_id=invoice.pk)
        .order_by("pk")
        .values_list("pk", *LINE_FIELDS)
    )


def _line_state(line):
    return _models().LineItem.objects.filter(pk=line.pk).values_list(*LINE_FIELDS).first()


def _issue(invoice, status):
    _models().Invoice.objects.filter(pk=invoice.pk).update(
        status=status, number=f"INV-{invoice.pk:06d}"
    )


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


# --- wiring -------------------------------------------------------------------------------------


def test_route_and_messages():
    messages = require("invoicing.messages")

    assert resolve(LINES_URL).kwargs["org_slug"] == "acme"
    assert resolve("/api/orgs/acme/invoice-lines/7/").kwargs["pk"] == "7"
    assert messages.PRICE_INACTIVE == "Price is not active."
    assert (
        messages.PRICE_CURRENCY_MISMATCH.format(currency="EUR")
        == "Price currency must match the invoice currency (EUR)."
    )


# --- line create --------------------------------------------------------------------------------


def test_line_create_shows_line_keys_and_ignores_client_amounts():
    org = _acme()
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(
        LINES_URL,
        _payload(
            draft, quantity=2, unit_amount=1500, tax_rate="20",
            subtotal=1, discount=1, tax=1, total=1,
        ),
    )  # fmt: skip

    assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == LINE_KEYS
    assert body["invoice"] == draft.pk
    assert (body["description"], body["quantity"], body["unit_amount"]) == ("Consulting", 2, 1500)
    assert (body["price"], body["tax_rate"]) == (None, "20.00")
    assert (body["subtotal"], body["discount"], body["tax"], body["total"]) == (3000, 0, 600, 3600)
    assert _lines(draft) == [
        (body["id"], draft.pk, "Consulting", 2, 1500, None, Decimal("20"), 3000, 0, 600, 3600)
    ]
    assert _totals(draft) == (3000, 0, 600, 3600)
    assert_invoice_consistent(draft)


def test_tax_rate_defaults_to_zero():
    org = _acme()
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(
        LINES_URL,
        {"invoice": draft.pk, "description": "Setup", "quantity": 1, "unit_amount": 1000},
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["tax_rate"], body["tax"], body["total"]) == ("0.00", 0, 1000)
    assert_invoice_consistent(draft)


def test_tax_rate_of_100_is_accepted():
    org = _acme()
    draft = _draft(org)
    _, client = _client(org)

    response = client.post(LINES_URL, _payload(draft, unit_amount=1000, tax_rate="100"))

    assert response.status_code == 201, response.content
    assert (response.json()["tax"], response.json()["total"]) == (1000, 2000)


@pytest.mark.parametrize(
    ("change", "body"),
    [
        ({"description": None}, {"description": ["This field is required."]}),
        ({"description": ""}, {"description": ["This field may not be blank."]}),
        ({"quantity": 0}, {"quantity": ["Ensure this value is greater than or equal to 1."]}),
        (
            {"unit_amount": -1},
            {"unit_amount": ["Ensure this value is greater than or equal to 0."]},
        ),
        ({"tax_rate": "101"}, {"tax_rate": ["Ensure this value is less than or equal to 100."]}),
        ({"tax_rate": "-1"}, {"tax_rate": ["Ensure this value is greater than or equal to 0."]}),
        (
            {"tax_rate": "20.125"},
            {"tax_rate": ["Ensure that there are no more than 2 decimal places."]},
        ),
        ({"unit_amount": None}, {"unit_amount": ["This field is required."]}),
    ],
    ids=[
        "description-missing", "description-blank", "quantity-0", "unit-amount-negative",
        "tax-rate-101", "tax-rate-negative", "tax-rate-3-places", "no-price-no-unit-amount",
    ],
)  # fmt: skip
def test_line_create_validation(change, body):
    org = _acme()
    draft = _draft(org)
    make_line(invoice=draft)
    lines, totals = _lines(draft), _totals(draft)
    _, client = _client(org)
    payload = _payload(draft, unit_amount=1000, tax_rate="10")
    for key, value in change.items():
        if value is None:
            payload.pop(key)
        else:
            payload[key] = value

    response = client.post(LINES_URL, payload)

    assert response.status_code == 400, response.content
    assert response.json() == body
    assert _lines(draft) == lines
    assert _totals(draft) == totals


@pytest.mark.parametrize("which", ["beta", "unknown"])
def test_line_create_with_foreign_or_unknown_invoice_gets_invalid_pk(which):
    org = _acme()
    beta_draft = _draft(_beta())
    invoice_id = beta_draft.pk if which == "beta" else 999999
    _, client = _client(org)

    payload = {**_payload(beta_draft, unit_amount=100), "invoice": invoice_id}
    response = client.post(LINES_URL, payload)

    assert response.status_code == 400, response.content
    assert response.json() == _invalid_pk("invoice", invoice_id)
    assert not _models().LineItem.objects.exists()
    assert _totals(beta_draft) == (0, 0, 0, 0)


# --- price rules on create ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price_kw", "sent"),
    [
        ({}, {"unit_amount": 1}),
        ({}, {}),
        ({"type": "recurring", "interval": "month", "interval_count": 1}, {"unit_amount": 1}),
    ],
    ids=["client-amount-ignored", "no-client-amount", "recurring-price"],
)
def test_unit_amount_is_copied_from_the_linked_price(price_kw, sent):
    org = _acme()
    draft = _draft(org)
    price = _price(org, **price_kw)
    _, client = _client(org)

    response = client.post(LINES_URL, _payload(draft, price=price.pk, **sent))

    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["price"], body["unit_amount"], body["total"]) == (price.pk, 1999, 1999)
    line = _models().LineItem.objects.get(pk=body["id"])
    assert (line.price_id, line.unit_amount) == (price.pk, 1999)
    assert_invoice_consistent(draft)


def _inactive_eur(org):
    return _price(org, active=False)


def _active_usd(org):
    return _price(org, currency="USD")


def _inactive_usd(org):
    return _price(org, currency="USD", active=False)


def _beta_eur(org):
    return _price(_beta())


REFUSED_PRICES = [
    pytest.param(_inactive_eur, lambda price: PRICE_INACTIVE, id="inactive"),
    pytest.param(_active_usd, lambda price: PRICE_MISMATCH_EUR, id="currency-mismatch"),
    # Active is checked before currency.
    pytest.param(_inactive_usd, lambda price: PRICE_INACTIVE, id="inactive-and-mismatched"),
    pytest.param(_beta_eur, lambda price: _invalid_pk("price", price.pk), id="other-org"),
]


@pytest.mark.parametrize(("build_price", "body"), REFUSED_PRICES)
def test_line_create_with_a_refused_price(build_price, body):
    org = _acme()
    draft = _draft(org)
    make_line(invoice=draft, tax_rate=Decimal("20"))
    price = build_price(org)
    lines, totals = _lines(draft), _totals(draft)
    _, client = _client(org)

    response = client.post(LINES_URL, _payload(draft, price=price.pk, unit_amount=5))

    assert response.status_code == 400, response.content
    assert response.json() == body(price)
    assert _lines(draft) == lines
    assert _totals(draft) == totals


def test_price_can_be_linked_to_a_draft_created_with_lower_case_currency():
    org = _acme()
    customer = make_customer(organization=org)
    price = _price(org)
    _, client = _client(org)

    created = client.post("/api/orgs/acme/invoices/", {"customer": customer.pk, "currency": "eur"})
    assert created.status_code == 201, created.content
    assert created.json()["currency"] == "EUR"

    response = client.post(
        LINES_URL,
        {"invoice": created.json()["id"], "description": "Plan", "quantity": 1, "price": price.pk},
    )

    assert response.status_code == 201, response.content
    assert (response.json()["price"], response.json()["unit_amount"]) == (price.pk, 1999)


# --- line edit ----------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["open-eur", "usd-draft", "beta-draft", "unknown"])
def test_invoice_sent_on_edit_is_ignored(target):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft, unit_amount=1000)
    others = {
        "open-eur": lambda: _draft(org),
        "usd-draft": lambda: _draft(org, currency="USD"),
        "beta-draft": lambda: _draft(_beta()),
    }
    other = others[target]() if target in others else None
    if other is not None:
        make_line(invoice=other, unit_amount=700)
        if target == "open-eur":
            _issue(other, "open")
    other_before = (_lines(other), _totals(other)) if other is not None else None
    _, client = _client(org)

    response = client.patch(
        _line_url(line), {"invoice": other.pk if other else 999999, "quantity": 3}
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["invoice"], body["quantity"], body["total"]) == (draft.pk, 3, 3000)
    assert _line_state(line)[0] == draft.pk
    assert _totals(draft) == (3000, 0, 0, 3000)
    if other is not None:
        assert (_lines(other), _totals(other)) == other_before
    assert_invoice_consistent(draft)


def test_unit_amount_alone_is_ignored_on_a_priced_line():
    org = _acme()
    draft = _draft(org)
    price = _price(org)
    line = _priced_line(draft, price)
    totals = _totals(draft)
    _, client = _client(org)

    response = client.patch(_line_url(line), {"unit_amount": 1})

    assert response.status_code == 200, response.content
    assert (response.json()["unit_amount"], response.json()["price"]) == (1999, price.pk)
    assert _line_state(line)[3:5] == (1999, price.pk)
    assert _totals(draft) == totals


def test_patch_sending_the_current_since_deactivated_price_is_not_checked():
    org = _acme()
    draft = _draft(org)
    price = _price(org)
    line = _priced_line(draft, price)
    type(price).objects.filter(pk=price.pk).update(active=False)
    _, client = _client(org)

    response = client.patch(_line_url(line), {"price": price.pk, "quantity": 3, "unit_amount": 1})

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["price"], body["quantity"], body["unit_amount"], body["total"]) == (
        price.pk, 3, 1999, 5997,
    )  # fmt: skip
    fresh = _models().LineItem.objects.get(pk=line.pk)
    assert (fresh.price_id, fresh.quantity, fresh.unit_amount, fresh.total) == (
        price.pk, 3, 1999, 5997,
    )  # fmt: skip
    assert _totals(draft) == (5997, 0, 0, 5997)
    assert_invoice_consistent(draft)


def test_line_switched_to_another_price_copies_its_amount():
    org = _acme()
    draft = _draft(org)
    line = _priced_line(draft, _price(org))
    cheaper = _price(org, unit_amount=500)
    _, client = _client(org)

    response = client.patch(_line_url(line), {"price": cheaper.pk, "unit_amount": 1})

    assert response.status_code == 200, response.content
    assert (response.json()["price"], response.json()["unit_amount"]) == (cheaper.pk, 500)
    assert _line_state(line)[3:5] == (500, cheaper.pk)
    assert _totals(draft) == (500, 0, 0, 500)
    assert_invoice_consistent(draft)


@pytest.mark.parametrize(("build_price", "body"), REFUSED_PRICES)
def test_line_switched_to_a_refused_price(build_price, body):
    org = _acme()
    draft = _draft(org)
    line = _priced_line(draft, _price(org))
    price = build_price(org)
    before, totals = _line_state(line), _totals(draft)
    _, client = _client(org)

    response = client.patch(_line_url(line), {"price": price.pk, "quantity": 2})

    assert response.status_code == 400, response.content
    assert response.json() == body(price)
    assert _line_state(line) == before
    assert _totals(draft) == totals


def test_price_cleared_keeps_the_unit_amount():
    org = _acme()
    draft = _draft(org)
    line = _priced_line(draft, _price(org))
    _, client = _client(org)

    response = client.patch(_line_url(line), {"price": None})

    assert response.status_code == 200, response.content
    assert (response.json()["price"], response.json()["unit_amount"]) == (None, 1999)
    assert _line_state(line)[3:5] == (1999, None)
    assert_invoice_consistent(draft)


def test_price_cleared_with_a_new_unit_amount_then_unit_amount_applies():
    org = _acme()
    draft = _draft(org)
    line = _priced_line(draft, _price(org))
    _, client = _client(org)

    cleared = client.patch(_line_url(line), {"price": None, "unit_amount": 1200})
    assert cleared.status_code == 200, cleared.content
    assert (cleared.json()["price"], cleared.json()["unit_amount"]) == (None, 1200)

    response = client.patch(_line_url(line), {"unit_amount": 1300})

    assert response.status_code == 200, response.content
    assert (response.json()["unit_amount"], response.json()["total"]) == (1300, 1300)
    assert _line_state(line)[3:5] == (1300, None)
    assert _totals(draft) == (1300, 0, 0, 1300)
    assert_invoice_consistent(draft)


@pytest.mark.parametrize(
    ("payload", "body"),
    [
        ({"quantity": 0}, {"quantity": ["Ensure this value is greater than or equal to 1."]}),
        ({"description": ""}, {"description": ["This field may not be blank."]}),
        ({"tax_rate": "101"}, {"tax_rate": ["Ensure this value is less than or equal to 100."]}),
    ],
)
def test_line_edit_validation(payload, body):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    before = _line_state(line)
    _, client = _client(org)

    response = client.patch(_line_url(line), payload)

    assert response.status_code == 400, response.content
    assert response.json() == body
    assert _line_state(line) == before


# --- draft rules --------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["open", "paid", "void", "uncollectible"])
@pytest.mark.parametrize("operation", ["add", "edit", "delete"])
def test_line_change_on_a_non_draft_is_refused(status, operation):
    org = _acme()
    invoice = _draft(org)
    line = make_line(invoice=invoice, tax_rate=Decimal("20"))
    _issue(invoice, status)
    lines, totals = _lines(invoice), _totals(invoice)
    _, client = _client(org)

    if operation == "add":
        response = client.post(LINES_URL, _payload(invoice, unit_amount=500))
    elif operation == "edit":
        response = client.patch(_line_url(line), {"quantity": 3})
    else:
        response = client.delete(_line_url(line))

    assert response.status_code == 409, response.content
    assert response.json() == DRAFT_ONLY
    assert _lines(invoice) == lines
    assert _totals(invoice) == totals


def test_deleting_one_of_two_lines_leaves_the_remaining_line_totals():
    org = _acme()
    draft = _draft(org, discount_percent=Decimal("10"))
    removed = make_line(invoice=draft, unit_amount=1000, tax_rate=Decimal("20"))
    kept = make_line(invoice=draft, quantity=3, unit_amount=255, tax_rate=Decimal("7"))
    _, client = _client(org)

    response = client.delete(_line_url(removed))

    assert response.status_code == 204, response.content
    assert not _models().LineItem.objects.filter(pk=removed.pk).exists()
    kept = _models().LineItem.objects.get(pk=kept.pk)
    assert _totals(draft) == (kept.subtotal, kept.discount, kept.tax, kept.total)
    assert _totals(draft) == (765, 77, 48, 736)
    assert_invoice_consistent(draft)


# --- reads --------------------------------------------------------------------------------------


def test_invoice_read_lists_lines_equal_to_line_details():
    org = _acme()
    draft = _draft(org)
    lines = [make_line(invoice=draft), _priced_line(draft, _price(org))]
    _, viewer = _client(org, role="viewer")
    _, member = _client(org)

    invoice_body = viewer.get(f"/api/orgs/acme/invoices/{draft.pk}/").json()
    details = [viewer.get(_line_url(line)) for line in lines]

    assert all(detail.status_code == 200 for detail in details)
    assert invoice_body["lines"] == [detail.json() for detail in details]

    response = member.patch(f"/api/orgs/acme/invoices/{draft.pk}/", {"lines": []})

    assert response.status_code == 200, response.content
    assert len(_lines(draft)) == 2


def test_viewer_lists_and_reads_only_the_organizations_lines():
    org = _acme()
    draft = _draft(org)
    lines = [make_line(invoice=draft), make_line(invoice=draft)]
    make_line(invoice=_draft(_beta()))
    _, viewer = _client(org, role="viewer")

    listed = viewer.get(LINES_URL)
    detail = viewer.get(_line_url(lines[0]))

    assert listed.status_code == 200, listed.content
    assert listed.json()["count"] == 2
    assert [item["id"] for item in listed.json()["results"]] == [line.pk for line in lines]
    assert detail.status_code == 200
    assert set(detail.json()) == LINE_KEYS
    assert detail.json()["id"] == lines[0].pk


# --- access -------------------------------------------------------------------------------------


def test_viewer_cannot_write_lines():
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    lines, totals = _lines(draft), _totals(draft)
    _, viewer = _client(org, role="viewer")
    full = {k: v for k, v in _payload(draft, unit_amount=10).items() if k != "invoice"}

    responses = [
        viewer.post(LINES_URL, _payload(draft, unit_amount=10)),
        viewer.patch(_line_url(line), {"quantity": 5}),
        viewer.delete(_line_url(line)),
        viewer.put(_line_url(line), full),
    ]

    for response in responses:
        assert response.status_code == 403, response.content
        assert response.json() == FORBIDDEN
    assert _lines(draft) == lines
    assert _totals(draft) == totals


@pytest.mark.parametrize("role", ["member", "owner"])
def test_put_is_not_offered_on_lines(role):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    before = _line_state(line)
    _, client = _client(org, role=role)

    response = client.put(
        _line_url(line),
        {"description": "New", "quantity": 4, "unit_amount": 10, "price": None, "tax_rate": "5"},
    )

    assert response.status_code == 405, response.content
    assert response.json() == PUT_NOT_ALLOWED
    assert _line_state(line) == before


def test_other_organizations_owner_gets_404_on_a_line():
    org = _acme()
    beta = _beta()
    draft = _draft(org)
    line = make_line(invoice=draft)
    before, totals = _line_state(line), _totals(draft)
    _, beta_owner = _client(beta, role="owner")

    responses = [
        call(_line_url(line, slug=slug), *args)
        for slug in ("acme", "beta")
        for call, args in (
            (beta_owner.get, ()),
            (beta_owner.patch, ({"quantity": 5},)),
            (beta_owner.delete, ()),
        )
    ]

    for response in responses:
        assert response.status_code == 404, response.content
        assert response.json() == NOT_FOUND
    assert _line_state(line) == before
    assert _totals(draft) == totals


def test_deleting_a_price_linked_by_a_line_is_refused():
    org = _acme()
    draft = _draft(org)
    price = _price(org)
    line = _priced_line(draft, price)

    with pytest.raises(ProtectedError), transaction.atomic():
        price.delete()

    assert type(price).objects.filter(pk=price.pk).exists()
    assert _line_state(line)[4] == price.pk


# --- write lock first ---------------------------------------------------------------------------


def _spy_select_for_update(monkeypatch, holder):
    calls = []
    original = QuerySet.select_for_update

    def spy(self, *args, **kwargs):
        ctx = holder[0]
        seen = [q["sql"] for q in ctx.captured_queries] if ctx else []
        calls.append((self.model, transaction.get_connection().in_atomic_block, seen))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy)
    return calls


@pytest.mark.parametrize("operation", ["create", "edit", "delete"])
def test_line_writes_take_the_invoice_write_lock_first(monkeypatch, operation):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    price = _price(org)
    _, client = _client(org)
    holder = [None]
    calls = _spy_select_for_update(monkeypatch, holder)

    with CaptureQueriesContext(connection) as ctx:
        holder[0] = ctx
        if operation == "create":
            response = client.post(LINES_URL, _payload(draft, price=price.pk))
        elif operation == "edit":
            response = client.patch(_line_url(line), {"price": price.pk, "quantity": 2})
        else:
            response = client.delete(_line_url(line))

    assert response.status_code == {"create": 201, "edit": 200, "delete": 204}[operation], (
        response.content
    )
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    reads = ["tenancy_membership", "invoicing_invoice"]
    reads += ["catalog_price"] if operation != "delete" else []
    reads += ["invoicing_lineitem"] if operation != "create" else []
    for table in reads:
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    spied = [_models().Invoice] + ([_models().LineItem] if operation != "create" else [])
    for model in spied:
        locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is model]
        assert locked, (model, calls)
        assert all(in_atomic for in_atomic, _ in locked)
        assert all(
            any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
        )
    assert_invoice_consistent(draft)


# --- races injected before the transaction ------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "point"),
    [("edit", "invoicing.update_line"), ("delete", "invoicing.delete_line")],
)
def test_draft_deleted_before_a_line_change_gets_404(monkeypatch, operation, point):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    _, client = _client(org)
    calls = _install_hook(
        monkeypatch, point, lambda: _models().Invoice.objects.filter(pk=draft.pk).delete()
    )

    if operation == "edit":
        response = client.patch(_line_url(line), {"quantity": 2})
    else:
        response = client.delete(_line_url(line))

    assert point in calls
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert not _models().LineItem.objects.filter(invoice_id=draft.pk).exists()


def test_draft_deleted_before_a_line_create_gets_invalid_pk(monkeypatch):
    org = _acme()
    draft = _draft(org)
    _, client = _client(org)
    calls = _install_hook(
        monkeypatch,
        "invoicing.add_line",
        lambda: _models().Invoice.objects.filter(pk=draft.pk).delete(),
    )

    response = client.post(LINES_URL, _payload(draft, unit_amount=500))

    assert "invoicing.add_line" in calls
    assert response.status_code == 400, response.content
    assert response.json() == _invalid_pk("invoice", draft.pk)
    assert not _models().LineItem.objects.filter(invoice_id=draft.pk).exists()


@pytest.mark.parametrize(
    ("operation", "point"),
    [
        ("add", "invoicing.add_line"),
        ("edit", "invoicing.update_line"),
        ("delete", "invoicing.delete_line"),
    ],
)
def test_draft_issued_before_a_line_change_is_refused(monkeypatch, operation, point):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft, unit_amount=1000)
    _, client = _client(org)
    calls = _install_hook(monkeypatch, point, lambda: _issue(draft, "open"))

    if operation == "add":
        response = client.post(LINES_URL, _payload(draft, unit_amount=500))
    elif operation == "edit":
        response = client.patch(_line_url(line), {"quantity": 3})
    else:
        response = client.delete(_line_url(line))

    assert point in calls
    assert response.status_code == 409, response.content
    assert response.json() == DRAFT_ONLY
    assert [row[0] for row in _lines(draft)] == [line.pk]
    assert _totals(draft) == (1000, 0, 0, 1000)
    assert _line_state(line)[2] == 1


@pytest.mark.parametrize(
    ("operation", "point"),
    [("add", "invoicing.add_line"), ("edit", "invoicing.update_line")],
)
def test_price_deactivated_before_the_transaction_is_refused(monkeypatch, operation, point):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft, unit_amount=1000)
    price = _price(org)
    before, totals = _lines(draft), _totals(draft)
    _, client = _client(org)
    _install_hook(
        monkeypatch, point, lambda: type(price).objects.filter(pk=price.pk).update(active=False)
    )

    if operation == "add":
        response = client.post(LINES_URL, _payload(draft, price=price.pk))
    else:
        response = client.patch(_line_url(line), {"price": price.pk})

    assert response.status_code == 400, response.content
    assert response.json() == PRICE_INACTIVE
    assert _lines(draft) == before
    assert _totals(draft) == totals


@pytest.mark.parametrize(
    ("operation", "point"),
    [
        ("add", "invoicing.add_line"),
        ("edit", "invoicing.update_line"),
        ("delete", "invoicing.delete_line"),
    ],
)
@pytest.mark.parametrize(
    ("change", "status", "body"), [("demote", 403, FORBIDDEN), ("remove", 404, NOT_FOUND)]
)
def test_caller_is_rechecked_inside_the_line_transaction(
    monkeypatch, operation, point, change, status, body
):
    org = _acme()
    draft = _draft(org)
    line = make_line(invoice=draft)
    lines, totals = _lines(draft), _totals(draft)
    membership, client = _client(org)

    def act():
        rows = type(membership).objects.filter(pk=membership.pk)
        if change == "demote":
            rows.update(role="viewer")
        else:
            rows.delete()

    _install_hook(monkeypatch, point, act)

    if operation == "add":
        response = client.post(LINES_URL, _payload(draft, unit_amount=500))
    elif operation == "edit":
        response = client.patch(_line_url(line), {"quantity": 3})
    else:
        response = client.delete(_line_url(line))

    assert response.status_code == status, response.content
    assert response.json() == body
    assert _lines(draft) == lines
    assert _totals(draft) == totals
