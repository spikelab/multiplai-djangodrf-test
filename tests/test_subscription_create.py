"""Subscription list, retrieve and create, with the finalized first-period invoice."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
)
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

NOW = datetime(2027, 1, 31, 9, 0, tzinfo=UTC)
LIST = "/api/orgs/acme/subscriptions/"
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
NOT_FOUND = {"detail": "Not found."}
LOCKED = {"detail": "The subscription is being changed by another request. Try again."}
READ_FIELDS = (
    "id", "organization", "customer", "price", "status", "current_period_start",
    "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at",
    "updated_at",
)  # fmt: skip
HOOK_POINT = "subscriptions.create_subscription"


def _subscription_model():
    return require("subscriptions.models").Subscription


def _invoice_model():
    return require("invoicing.models").Invoice


def _sequence_model():
    return require("invoicing.models").InvoiceSequence


def _audit():
    return require("audit.models").AuditLog


def _detail(pk):
    return f"{LIST}{pk}/"


def _invalid_pk(pk):
    return [f'Invalid pk "{pk}" - object does not exist.']


def _counts():
    return (_subscription_model().objects.count(), _invoice_model().objects.count())


def _sequence(org):
    return list(_sequence_model().objects.filter(organization=org).values("pk", "last_number"))


def _post(client, customer_id, price_id, **extra):
    return client.post(LIST, {"customer": customer_id, "price": price_id, **extra}, format="json")


def _recurring_price(org, *, product=None, **kw):
    kw.setdefault("type", "recurring")
    kw.setdefault("interval", "month")
    kw.setdefault("interval_count", 1)
    return make_price(product=product or make_product(organization=org), **kw)


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == HOOK_POINT:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    freeze(monkeypatch, NOW)


@pytest.fixture
def acme():
    org = make_org(name="Acme", slug="acme", payment_terms_days=14)
    _sequence_model().objects.create(organization=org, last_number=4)
    return org


@pytest.fixture
def customer(acme):
    return make_customer(organization=acme)


@pytest.fixture
def price(acme):
    product = make_product(organization=acme, name="Pro plan")
    return _recurring_price(acme, product=product, currency="EUR", unit_amount=1999)


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin").user


@pytest.fixture
def admin_client(admin):
    return client_for(admin)


def _client(org, role):
    return client_for(make_membership(organization=org, role=role).user)


# --- messages ----------------------------------------------------------------------------------


def test_messages():
    messages = require("subscriptions.messages")

    assert messages.CUSTOMER_ARCHIVED == "Customer is archived."
    assert messages.PRICE_INACTIVE == "Price is not active."
    assert messages.PRODUCT_INACTIVE == "Product is not active."
    assert messages.PRICE_NOT_RECURRING == "Price is not recurring."
    assert messages.INVALID_PK.format(pk=7) == 'Invalid pk "7" - object does not exist.'
    assert messages.SUBSCRIPTION_LOCKED == LOCKED["detail"]


# --- reads and roles ---------------------------------------------------------------------------


def test_viewer_lists_and_retrieves_subscriptions(acme, customer, price):
    sub = make_subscription(acme, customer, price)
    client = _client(acme, "viewer")

    listed = client.get(LIST)
    detail = client.get(_detail(sub.pk))

    assert listed.status_code == 200, listed.content
    assert [row["id"] for row in listed.json()["results"]] == [sub.pk]
    assert detail.status_code == 200, detail.content
    body = detail.json()
    assert tuple(body) == READ_FIELDS
    assert (body["id"], body["organization"], body["customer"], body["price"]) == (
        sub.pk,
        acme.pk,
        customer.pk,
        price.pk,
    )
    assert body["status"] == "active"


def test_non_member_gets_404_on_list_and_detail(acme, customer, price):
    sub = make_subscription(acme, customer, price)
    other_org = make_org()
    outsider = make_membership(organization=other_org, role="owner").user
    client = client_for(outsider)

    for url in (LIST, _detail(sub.pk)):
        response = client.get(url)
        assert response.status_code == 404, (url, response.content)
        assert response.json() == NOT_FOUND


def test_member_cannot_read_another_organizations_subscription_through_its_own_url(
    acme, customer, price
):
    own = make_subscription(acme, customer, price)
    beta = make_org(name="Beta", slug="beta")
    foreign = make_subscription(beta, make_customer(organization=beta), _recurring_price(beta))
    client = _client(acme, "member")

    listed = client.get(LIST)
    detail = client.get(_detail(foreign.pk))

    assert listed.status_code == 200, listed.content
    assert [row["id"] for row in listed.json()["results"]] == [own.pk]
    assert detail.status_code == 404, detail.content
    assert detail.json() == NOT_FOUND


def test_owner_delete_is_not_offered(acme, customer, price):
    sub = make_subscription(acme, customer, price)

    response = _client(acme, "owner").delete(_detail(sub.pk))

    assert response.status_code == 405, response.content
    assert response.json() == {"detail": 'Method "DELETE" not allowed.'}
    assert _subscription_model().objects.filter(pk=sub.pk).exists()


def test_member_and_viewer_cannot_create_but_admin_can(acme, customer, price, admin_client):
    before = _counts()
    audit_before = _audit().objects.count()

    for role in ("member", "viewer"):
        response = _post(_client(acme, role), customer.pk, price.pk)
        assert response.status_code == 403, (role, response.content)
        assert response.json() == FORBIDDEN
        assert _counts() == before, role
        assert _audit().objects.count() == audit_before, role

    response = _post(admin_client, customer.pk, price.pk)
    assert response.status_code == 201, response.content
    assert _subscription_model().objects.count() == before[0] + 1


# --- create ------------------------------------------------------------------------------------


def test_admin_creates_a_subscription_on_a_month_end_anchor(acme, customer, price, admin_client):
    response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 201, response.content
    body = response.json()
    assert tuple(body) == READ_FIELDS
    assert body["current_period_start"] == "2027-01-31T09:00:00Z"
    assert body["current_period_end"] == "2027-02-28T09:00:00Z"
    assert body["billing_anchor_day"] == 31
    assert body["status"] == "active"
    assert body["cancel_at_period_end"] is False
    assert (body["organization"], body["customer"], body["price"]) == (
        acme.pk,
        customer.pk,
        price.pk,
    )
    sub = _subscription_model().objects.get(pk=body["id"])
    assert (sub.current_period_start, sub.current_period_end) == (
        NOW,
        datetime(2027, 2, 28, 9, 0, tzinfo=UTC),
    )
    for value in (sub.current_period_start, sub.current_period_end):
        assert value.utcoffset() == timedelta(0)


def test_client_sent_server_fields_are_ignored(acme, customer, price, admin_client):
    other_org = make_org()

    response = _post(
        admin_client,
        customer.pk,
        price.pk,
        status="canceled",
        billing_anchor_day=5,
        current_period_start="2020-03-05T00:00:00Z",
        current_period_end="2020-04-05T00:00:00Z",
        cancel_at_period_end=True,
        organization=other_org.pk,
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["status"] == "active"
    assert body["billing_anchor_day"] == 31
    assert body["current_period_start"] == "2027-01-31T09:00:00Z"
    assert body["current_period_end"] == "2027-02-28T09:00:00Z"
    assert body["cancel_at_period_end"] is False
    assert body["organization"] == acme.pk
    stored = (
        _subscription_model()
        .objects.values("organization_id", "status", "billing_anchor_day", "current_period_start")
        .get(pk=body["id"])
    )
    assert stored == {
        "organization_id": acme.pk,
        "status": "active",
        "billing_anchor_day": 31,
        "current_period_start": NOW,
    }


# --- refusals ----------------------------------------------------------------------------------


def _archived_customer(acme, customer, price):
    customer.archived_at = NOW
    customer.save()
    return customer.pk, price.pk, {"customer": ["Customer is archived."]}


def _foreign_customer(acme, customer, price):
    other = make_customer(organization=make_org())
    return other.pk, price.pk, {"customer": _invalid_pk(other.pk)}


def _deactivated_price(acme, customer, price):
    price.active = False
    price.save()
    return customer.pk, price.pk, {"price": ["Price is not active."]}


def _inactive_product(acme, customer, price):
    product = make_product(organization=acme, active=False)
    active_price = _recurring_price(acme, product=product)
    return customer.pk, active_price.pk, {"price": ["Product is not active."]}


def _one_off_price(acme, customer, price):
    one_off = make_price(product=make_product(organization=acme), type="one_off")
    return customer.pk, one_off.pk, {"price": ["Price is not recurring."]}


def _foreign_price(acme, customer, price):
    other = _recurring_price(make_org())
    return customer.pk, other.pk, {"price": _invalid_pk(other.pk)}


def _archived_customer_and_inactive_price(acme, customer, price):
    customer.archived_at = NOW
    customer.save()
    price.active = False
    price.save()
    return customer.pk, price.pk, {"customer": ["Customer is archived."]}


def _inactive_price_of_inactive_product(acme, customer, price):
    product = make_product(organization=acme, active=False)
    inactive = _recurring_price(acme, product=product, active=False)
    return customer.pk, inactive.pk, {"price": ["Price is not active."]}


def _one_off_price_of_inactive_product(acme, customer, price):
    product = make_product(organization=acme, active=False)
    one_off = make_price(product=product, type="one_off")
    return customer.pk, one_off.pk, {"price": ["Product is not active."]}


@pytest.mark.parametrize(
    "setup",
    [
        _archived_customer,
        _foreign_customer,
        _deactivated_price,
        _inactive_product,
        _one_off_price,
        _foreign_price,
        # The checks run customer first, then price active, product active, recurring.
        _archived_customer_and_inactive_price,
        _inactive_price_of_inactive_product,
        _one_off_price_of_inactive_product,
    ],
    ids=lambda setup: setup.__name__.lstrip("_"),
)
def test_create_refuses_invalid_customers_and_prices(acme, customer, price, admin_client, setup):
    customer_id, price_id, expected = setup(acme, customer, price)
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()

    response = _post(admin_client, customer_id, price_id)

    assert response.status_code == 400, response.content
    assert response.json() == expected
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before


# --- first invoice -----------------------------------------------------------------------------


def test_create_finalizes_exactly_one_first_period_invoice(acme, customer, price, admin_client):
    response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 201, response.content
    sub = _subscription_model().objects.get(pk=response.json()["id"])
    invoices = list(_invoice_model().objects.filter(subscription=sub))
    assert len(invoices) == 1
    invoice = invoices[0]
    assert invoice.status == "open"
    assert invoice.number == "INV-000005"
    assert _sequence(acme)[0]["last_number"] == 5
    assert (invoice.period_start, invoice.period_end) == (
        sub.current_period_start,
        sub.current_period_end,
    )
    assert invoice.issued_at == invoice.period_start == NOW
    for value in (invoice.period_start, invoice.period_end, invoice.issued_at, invoice.due_at):
        assert value.utcoffset() == timedelta(0)

    read = _client(acme, "viewer").get(f"/api/orgs/acme/invoices/{invoice.pk}/")
    assert read.status_code == 200, read.content
    body = read.json()
    assert body["subscription"] == sub.pk
    assert body["period_start"] == "2027-01-31T09:00:00Z"
    assert body["period_end"] == "2027-02-28T09:00:00Z"


def test_first_invoice_line_and_totals(acme, customer, price, admin_client):
    response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 201, response.content
    invoice = _invoice_model().objects.get(subscription_id=response.json()["id"])
    assert invoice.customer_id == customer.pk
    assert invoice.currency == "EUR"
    assert invoice.discount_percent == Decimal("0")
    assert (invoice.subtotal, invoice.discount, invoice.tax, invoice.total) == (1999, 0, 0, 1999)
    assert invoice.due_at == invoice.issued_at + timedelta(days=14)
    lines = list(invoice.lines.all())
    assert len(lines) == 1
    line = lines[0]
    assert (line.quantity, line.unit_amount, line.tax_rate, line.price_id) == (
        1,
        1999,
        Decimal("0"),
        price.pk,
    )
    assert line.description == "Pro plan (2027-01-31 – 2027-02-28)"
    assert_invoice_consistent(invoice)


def test_finalize_failure_rolls_back_the_subscription(
    monkeypatch, acme, customer, price, admin_client
):
    invoicing_services = require("invoicing.services")

    def boom(*args, **kwargs):
        raise RuntimeError("finalize failed")

    monkeypatch.setattr(invoicing_services, "finalize_invoice", boom)
    before = _counts()
    audit_before = _audit().objects.count()

    with pytest.raises(RuntimeError, match="finalize failed"):
        _post(admin_client, customer.pk, price.pk)

    assert _counts() == before
    assert _audit().objects.count() == audit_before


# --- audit -------------------------------------------------------------------------------------


def test_create_is_audited_with_the_admin_as_actor(acme, customer, price, admin, admin_client):
    response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 201, response.content
    sub_id = response.json()["id"]
    created = list(
        _audit().objects.filter(
            action="subscription.created", object_type="subscription", object_id=sub_id
        )
    )
    assert len(created) == 1
    row = created[0]
    assert (row.organization_id, row.actor_id, row.from_state, row.to_state) == (
        acme.pk,
        admin.pk,
        None,
        "active",
    )
    assert row.data["id"] == sub_id
    assert row.data["status"] == "active"

    invoice = _invoice_model().objects.get(subscription_id=sub_id)
    finalized = list(
        _audit().objects.filter(
            action="invoice.finalized", object_type="invoice", object_id=invoice.pk
        )
    )
    assert len(finalized) == 1
    assert finalized[0].actor_id == admin.pk


# --- lock order and races ----------------------------------------------------------------------


def test_create_takes_the_organization_write_lock_before_its_re_reads(
    acme, customer, price, admin_client
):
    with CaptureQueriesContext(connection) as ctx:
        response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 201, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "tenancy_organization"'), block[:3]
    for table in ("tenancy_membership", "customers_customer", "catalog_price", "catalog_product"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )


def test_admin_demoted_before_the_transaction_gets_403(
    monkeypatch, acme, customer, price, admin, admin_client
):
    membership_model = require("tenancy.models").Membership
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()

    def demote():
        membership_model.objects.filter(organization=acme, user=admin).update(role="member")

    calls = _install_hook(monkeypatch, demote)

    response = _post(admin_client, customer.pk, price.pk)

    assert (HOOK_POINT, {
        "organization_id": acme.pk, "customer_id": customer.pk, "price_id": price.pk,
    }) in calls  # fmt: skip
    assert response.status_code == 403, response.content
    assert response.json() == FORBIDDEN
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before
    assert not _audit().objects.filter(action="invoice.finalized", actor=admin).exists()


def test_customer_archived_before_the_transaction_gets_400(
    monkeypatch, acme, customer, price, admin_client
):
    customer_model = type(customer)
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()

    def archive():
        customer_model.objects.filter(pk=customer.pk).update(archived_at=NOW)

    calls = _install_hook(monkeypatch, archive)

    response = _post(admin_client, customer.pk, price.pk)

    assert [point for point, _ in calls].count(HOOK_POINT) == 1
    assert response.status_code == 400, response.content
    assert response.json() == {"customer": ["Customer is archived."]}
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before


def test_price_deactivated_before_the_transaction_gets_400(
    monkeypatch, acme, customer, price, admin_client
):
    price_model = type(price)
    before = _counts()

    def deactivate():
        price_model.objects.filter(pk=price.pk).update(active=False)

    calls = _install_hook(monkeypatch, deactivate)

    response = _post(admin_client, customer.pk, price.pk)

    assert [point for point, _ in calls].count(HOOK_POINT) == 1
    assert response.status_code == 400, response.content
    assert response.json() == {"price": ["Price is not active."]}
    assert _counts() == before
    assert not _audit().objects.filter(action="subscription.created").exists()


def test_locked_database_inside_finalize_gets_409_and_changes_nothing(
    monkeypatch, acme, customer, price, admin_client
):
    invoicing_services = require("invoicing.services")

    def locked(organization_id):
        raise OperationalError("database is locked")

    monkeypatch.setattr(invoicing_services, "bump_sequence", locked)
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()

    response = _post(admin_client, customer.pk, price.pk)

    assert response.status_code == 409, response.content
    assert response.json() == LOCKED
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before


def test_unknown_customer_and_price_ids_get_invalid_pk(acme, customer, price, admin_client):
    missing = 999_999
    before = _counts()

    response = _post(admin_client, missing, price.pk)
    assert response.status_code == 400, response.content
    assert response.json() == {"customer": _invalid_pk(missing)}

    response = _post(admin_client, customer.pk, missing)
    assert response.status_code == 400, response.content
    assert response.json() == {"price": _invalid_pk(missing)}
    assert _counts() == before


# The serializer accepted these ids; the hook then moves or removes the row, so only the
# service's own re-read inside the transaction can refuse them.


def _move_customer_to_another_org(acme, customer, price):
    other = make_org()
    type(customer).objects.filter(pk=customer.pk).update(organization=other)
    return {"customer": _invalid_pk(customer.pk)}


def _delete_customer(acme, customer, price):
    type(customer).objects.filter(pk=customer.pk).delete()
    return {"customer": _invalid_pk(customer.pk)}


def _move_price_to_another_org(acme, customer, price):
    other = make_org()
    type(price).objects.filter(pk=price.pk).update(organization=other)
    return {"price": _invalid_pk(price.pk)}


def _delete_price(acme, customer, price):
    type(price).objects.filter(pk=price.pk).delete()
    return {"price": _invalid_pk(price.pk)}


@pytest.mark.parametrize(
    "change",
    [
        _move_customer_to_another_org,
        _delete_customer,
        _move_price_to_another_org,
        _delete_price,
    ],
    ids=lambda change: change.__name__.lstrip("_"),
)
def test_customer_or_price_gone_from_the_org_before_the_transaction_gets_invalid_pk(
    monkeypatch, acme, customer, price, admin_client, change
):
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()
    expected = []

    calls = _install_hook(monkeypatch, lambda: expected.append(change(acme, customer, price)))

    response = _post(admin_client, customer.pk, price.pk)

    assert [point for point, _ in calls].count(HOOK_POINT) == 1
    assert response.status_code == 400, response.content
    assert response.json() == expected[0]
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before


def test_admin_removed_before_the_transaction_gets_404(
    monkeypatch, acme, customer, price, admin, admin_client
):
    membership_model = require("tenancy.models").Membership
    before = _counts()
    sequence_before = _sequence(acme)
    audit_before = _audit().objects.count()

    def remove():
        membership_model.objects.filter(organization=acme, user=admin).delete()

    calls = _install_hook(monkeypatch, remove)

    response = _post(admin_client, customer.pk, price.pk)

    assert [point for point, _ in calls].count(HOOK_POINT) == 1
    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _counts() == before
    assert _sequence(acme) == sequence_before
    assert _audit().objects.count() == audit_before
