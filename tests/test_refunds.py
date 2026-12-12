"""`GET/POST …/refunds/` and detail: recording, the per-payment limit, unchanged status and
balance, access, PROTECT, audit, fresh-read checks and lock order."""

import itertools
from datetime import UTC, datetime

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError, Sum
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.factories import (
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_payment,
    make_refund,
)
from tests.sql import block_statements
from tests.support import assert_invoice_consistent, require

pytestmark = pytest.mark.django_db

FORBIDDEN = {"detail": "You do not have permission to perform this action."}
NOT_FOUND = {"detail": "Not found."}
READ_KEYS = {"id", "organization", "payment", "amount", "reason", "created_at"}
SNAPSHOT_FIELDS = (
    "status", "number", "total", "amount_paid", "amount_credited", "amount_refunded",
    "issued_at", "due_at",
)  # fmt: skip
FROZEN = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

_numbers = itertools.count(1)


def _refund_model():
    model = getattr(require("payments.models"), "Refund", None)
    assert model is not None, "Implement payments.models.Refund"
    return model


def _record_refund():
    services = require("payments.services")
    assert callable(getattr(services, "record_refund", None)), (
        "Implement payments.services.record_refund"
    )
    return services.record_refund


def _audit():
    return require("audit.models").AuditLog


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _paid(org, status="paid", *, total=3000, paid=3000):
    """A payment of `paid` on an invoice of `total`, the invoice put straight into `status`."""
    invoice = make_invoice(organization=org, currency="EUR")
    make_line(invoice=invoice, unit_amount=total)
    require("invoicing.models").Invoice.objects.filter(pk=invoice.pk).update(
        status="open", number=f"INV-{next(_numbers):06d}", issued_at=FROZEN, due_at=FROZEN
    )
    invoice.refresh_from_db()
    payment = make_payment(invoice=invoice, amount=paid)
    type(invoice).objects.filter(pk=invoice.pk).update(status=status)
    invoice.refresh_from_db()
    return payment


def _list_url(org):
    return f"/api/orgs/{org.slug}/refunds/"


def _detail_url(org, refund_id):
    return f"/api/orgs/{org.slug}/refunds/{refund_id}/"


def _invoice_url(invoice):
    return f"/api/orgs/{invoice.organization.slug}/invoices/{invoice.pk}/"


def _snapshot(payment):
    model = require("invoicing.models").Invoice
    return model.objects.filter(pk=payment.invoice_id).values(*SNAPSHOT_FIELDS).get()


def _counts():
    return _refund_model().objects.count(), _audit().objects.count()


def _refunded(payment):
    total = _refund_model().objects.filter(payment=payment).aggregate(s=Sum("amount"))["s"]
    return total or 0


def _refund(client, payment, amount, reason="Duplicate charge", **extra):
    payload = {"payment": payment.pk, "amount": amount, "reason": reason, **extra}
    return client.post(_list_url(payment.organization), payload)


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _assert_refused(response, status, body, payment, before, counts):
    assert response.status_code == status, response.content
    assert response.json() == body
    assert _snapshot(payment) == before
    assert _counts() == counts


# --- wiring ------------------------------------------------------------------------------------


def test_message_and_read_fields():
    messages = require("invoicing.messages")
    assert getattr(messages, "REFUND_EXCEEDS_PAYMENT", None) == (
        "Refunds would exceed the payment amount ({remaining} remaining)."
    )
    serializers = require("payments.serializers")
    assert serializers.RefundReadSerializer.Meta.fields == (
        "id", "organization", "payment", "amount", "reason", "created_at",
    )  # fmt: skip


def test_amount_below_1_is_refused_by_the_database():
    payment = _paid(_acme())
    refund_model = _refund_model()
    names = {c.name for c in refund_model._meta.constraints}
    assert "refund_amount_gte_1" in names

    with pytest.raises(IntegrityError), transaction.atomic():
        refund_model.objects.create(
            organization=payment.organization, payment=payment, amount=0, reason="x"
        )

    assert not refund_model.objects.exists()


def test_make_refund_builds_a_valid_refund_and_raises_amount_refunded():
    payment = _paid(_acme())

    refund = make_refund(payment=payment)

    refund.full_clean()
    assert (refund.amount, refund.reason) == (50, "Refund")
    assert refund.organization_id == payment.organization_id
    assert payment.invoice.amount_refunded == 50
    assert_invoice_consistent(payment.invoice)

    standalone = make_refund()
    standalone.full_clean()
    assert standalone.payment.amount >= standalone.amount
    assert_invoice_consistent(standalone.payment.invoice)


# --- recording ---------------------------------------------------------------------------------


def test_refund_on_a_paid_invoice_raises_amount_refunded_and_keeps_it_paid():
    org = _acme()
    payment = _paid(org)
    _, admin = _client(org)

    response = _refund(admin, payment, 500)

    assert response.status_code == 201, response.content
    assert response.json()["amount"] == 500
    fresh = _snapshot(payment)
    assert (fresh["status"], fresh["amount_paid"], fresh["amount_refunded"]) == (
        "paid",
        3000,
        500,
    )
    read = admin.get(_invoice_url(payment.invoice)).json()
    assert (read["status"], read["amount_due"], read["amount_refunded"]) == ("paid", 0, 500)
    assert _refunded(payment) == 500
    assert_invoice_consistent(payment.invoice)


def test_refund_read_keys_ignored_client_values_and_audit_row(monkeypatch):
    freeze(monkeypatch, FROZEN)
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    payment = _paid(org)
    admin_membership, admin = _client(org)
    _, viewer = _client(org, "viewer")

    response = _refund(admin, payment, 500, organization=beta.pk, created_at="2020-01-01T00:00:00Z")

    assert response.status_code == 201, response.content
    created = response.json()
    assert set(created) == READ_KEYS
    assert (created["organization"], created["payment"]) == (org.pk, payment.pk)
    assert (created["amount"], created["reason"]) == (500, "Duplicate charge")
    assert _dt(created["created_at"]) == FROZEN
    detail = viewer.get(_detail_url(org, created["id"]))
    assert detail.status_code == 200, detail.content
    assert detail.json() == created
    listed = viewer.get(_list_url(org)).json()
    assert [item for item in listed["results"] if item["id"] == created["id"]] == [created]
    stored = _refund_model().objects.get(pk=created["id"])
    assert (stored.organization_id, stored.created_at) == (org.pk, FROZEN)
    rows = list(
        _audit().objects.filter(action="refund.created", object_type="refund", object_id=stored.pk)
    )
    assert len(rows) == 1
    assert (rows[0].from_state, rows[0].to_state) == (None, None)
    assert rows[0].actor_id == admin_membership.user.pk
    assert rows[0].organization_id == org.pk
    assert rows[0].data == detail.json()
    assert _audit().objects.filter(organization=org).count() == 1


def test_amount_0_is_refused():
    org = _acme()
    payment = _paid(org)
    _, admin = _client(org)
    before, counts = _snapshot(payment), _counts()

    response = _refund(admin, payment, 0)

    _assert_refused(
        response,
        400,
        {"amount": ["Ensure this value is greater than or equal to 1."]},
        payment,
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
    payment = _paid(org)
    _, admin = _client(org)
    before, counts = _snapshot(payment), _counts()
    payload = {"payment": payment.pk, "amount": 100}
    if reason is not None:
        payload["reason"] = reason

    response = admin.post(_list_url(org), payload)

    _assert_refused(response, 400, {"reason": [message]}, payment, before, counts)


def test_service_returns_the_saved_refund_and_refuses_over_refund():
    from rest_framework.exceptions import ValidationError

    record_refund = _record_refund()
    org = _acme()
    payment = _paid(org, total=1000, paid=1000)
    admin, _ = _client(org)

    refund = record_refund(payment=payment, amount=400, reason="Partial", actor=admin.user)

    assert isinstance(refund, _refund_model())
    stored = _refund_model().objects.get(pk=refund.pk)
    assert (stored.payment_id, stored.organization_id, stored.amount, stored.reason) == (
        payment.pk,
        org.pk,
        400,
        "Partial",
    )
    with pytest.raises(ValidationError) as caught:
        record_refund(payment=payment, amount=601, reason="Too much", actor=admin.user)
    assert caught.value.detail == {
        "amount": ["Refunds would exceed the payment amount (600 remaining)."]
    }
    assert _refunded(payment) == 400
    assert _snapshot(payment)["amount_refunded"] == 400
    assert_invoice_consistent(payment.invoice)


# --- limit -------------------------------------------------------------------------------------


def test_over_refund_is_refused():
    org = _acme()
    payment = _paid(org)
    make_refund(payment=payment, amount=2000)
    make_refund(payment=payment, amount=500)
    _, admin = _client(org)
    before, counts = _snapshot(payment), _counts()

    response = _refund(admin, payment, 501)

    _assert_refused(
        response,
        400,
        {"amount": ["Refunds would exceed the payment amount (500 remaining)."]},
        payment,
        before,
        counts,
    )
    assert _refunded(payment) == 2500
    assert_invoice_consistent(payment.invoice)


def test_refund_of_the_exact_remainder_is_accepted():
    org = _acme()
    payment = _paid(org)
    make_refund(payment=payment, amount=2500)
    _, admin = _client(org)

    response = _refund(admin, payment, 500)

    assert response.status_code == 201, response.content
    assert _refunded(payment) == 3000
    assert _snapshot(payment)["amount_refunded"] == 3000
    assert_invoice_consistent(payment.invoice)


def test_limit_counts_only_the_refunds_of_that_payment():
    org = _acme()
    first = _paid(org, "paid", total=2000, paid=1000)
    second = make_payment(invoice=first.invoice, amount=1000)
    make_refund(payment=first, amount=1000)
    _, admin = _client(org)

    response = _refund(admin, second, 1000)

    assert response.status_code == 201, response.content
    assert (_refunded(first), _refunded(second)) == (1000, 1000)
    assert _snapshot(first)["amount_refunded"] == 2000
    assert_invoice_consistent(first.invoice)


# --- status and balance unchanged --------------------------------------------------------------


def test_refund_on_a_void_invoice_keeps_it_void_and_the_balance():
    org = _acme()
    payment = _paid(org, "void", total=10000, paid=3000)
    _, admin = _client(org)
    before = _snapshot(payment)

    response = _refund(admin, payment, 1000)

    assert response.status_code == 201, response.content
    after = _snapshot(payment)
    assert after["status"] == "void"
    assert after["amount_paid"] == before["amount_paid"] == 3000
    assert after["amount_refunded"] == 1000
    read = admin.get(_invoice_url(payment.invoice)).json()
    assert (read["status"], read["amount_due"], read["amount_refunded"]) == ("void", 7000, 1000)
    assert_invoice_consistent(payment.invoice)


@pytest.mark.parametrize("status", ["open", "uncollectible"])
def test_refund_on_an_open_or_uncollectible_invoice_keeps_status_and_amount_due(status):
    org = _acme()
    payment = _paid(org, status, total=10000, paid=3000)
    _, admin = _client(org)
    before = admin.get(_invoice_url(payment.invoice)).json()

    response = _refund(admin, payment, 1000)

    assert response.status_code == 201, response.content
    after = admin.get(_invoice_url(payment.invoice)).json()
    assert (after["status"], after["amount_due"], after["amount_paid"]) == (
        before["status"],
        before["amount_due"],
        before["amount_paid"],
    )
    assert (after["status"], after["amount_due"]) == (status, 7000)
    assert after["amount_refunded"] == 1000
    assert _audit().objects.filter(action="invoice.paid").count() == 0
    assert_invoice_consistent(payment.invoice)


# --- roles and access --------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_cannot_refund(role):
    org = _acme()
    payment = _paid(org)
    _, client = _client(org, role)
    before, counts = _snapshot(payment), _counts()

    response = _refund(client, payment, 100)

    _assert_refused(response, 403, FORBIDDEN, payment, before, counts)


def test_owner_can_refund():
    org = _acme()
    payment = _paid(org)
    _, owner = _client(org, "owner")

    response = _refund(owner, payment, 100)

    assert response.status_code == 201, response.content
    assert _snapshot(payment)["amount_refunded"] == 100


def test_viewer_lists_and_reads_refunds():
    org = _acme()
    refund = make_refund(payment=_paid(org))
    _, viewer = _client(org, "viewer")

    listed = viewer.get(_list_url(org))
    detail = viewer.get(_detail_url(org, refund.pk))

    assert listed.status_code == 200, listed.content
    body = listed.json()
    assert (body["count"], body["next"], body["previous"]) == (1, None, None)
    assert [item["id"] for item in body["results"]] == [refund.pk]
    assert detail.status_code == 200, detail.content
    assert detail.json() == body["results"][0]
    assert (detail.json()["payment"], detail.json()["amount"]) == (refund.payment_id, 50)


def test_list_shows_only_the_organizations_refunds():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    own = make_refund(payment=_paid(org))
    make_refund(payment=_paid(beta))
    _, viewer = _client(org, "viewer")

    body = viewer.get(_list_url(org)).json()

    assert [item["id"] for item in body["results"]] == [own.pk]


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_refunds_are_immutable(method):
    org = _acme()
    payment = _paid(org)
    refund = make_refund(payment=payment, amount=100)
    _, owner = _client(org, "owner")
    before = _refund_model().objects.filter(pk=refund.pk).values().get()
    payload = {"payment": payment.pk, "amount": 900, "reason": "Changed"}

    url = _detail_url(org, refund.pk)
    call = getattr(owner, method.lower())
    response = call(url) if method == "DELETE" else call(url, payload)

    assert response.status_code == 405, response.content
    assert response.json() == {"detail": f'Method "{method}" not allowed.'}
    assert _refund_model().objects.filter(pk=refund.pk).values().get() == before


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_owner_of_another_organization_gets_404(method):
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    refund = make_refund(payment=_paid(org))
    _, outsider = _client(beta, "owner")
    before = _refund_model().objects.filter(pk=refund.pk).values().get()

    response = getattr(outsider, method)(_detail_url(org, refund.pk))

    assert response.status_code == 404, response.content
    assert response.json() == NOT_FOUND
    assert _refund_model().objects.filter(pk=refund.pk).values().get() == before


def test_payment_of_another_organization_or_unknown_id_gets_invalid_pk():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    beta_payment = _paid(beta)
    _, admin = _client(org)
    before, counts = _snapshot(beta_payment), _counts()
    unknown = beta_payment.pk + 1000

    foreign = admin.post(_list_url(org), {"payment": beta_payment.pk, "amount": 100, "reason": "x"})
    missing = admin.post(_list_url(org), {"payment": unknown, "amount": 100, "reason": "x"})

    assert foreign.status_code == 400, foreign.content
    assert foreign.json() == {
        "payment": [f'Invalid pk "{beta_payment.pk}" - object does not exist.']
    }
    assert missing.status_code == 400, missing.content
    assert missing.json() == {"payment": [f'Invalid pk "{unknown}" - object does not exist.']}
    assert _snapshot(beta_payment) == before
    assert _counts() == counts


def test_payment_with_a_refund_cannot_be_deleted():
    payment = _paid(_acme())
    refund = make_refund(payment=payment, amount=100)
    payment_model = type(payment)
    before = _snapshot(payment)

    with pytest.raises(ProtectedError), transaction.atomic():
        payment.delete()

    assert payment_model.objects.filter(pk=payment.pk).exists()
    assert _refund_model().objects.filter(pk=refund.pk).exists()
    assert _snapshot(payment) == before


# --- fresh reads and lock order ----------------------------------------------------------------


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == "payments.record_refund":
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def test_limit_is_checked_against_refunds_committed_before_the_transaction(monkeypatch):
    org = _acme()
    payment = _paid(org)
    _, admin = _client(org)
    calls = _install_hook(monkeypatch, lambda: make_refund(payment=payment, amount=2600))

    response = _refund(admin, payment, 500)

    assert "payments.record_refund" in calls
    assert response.status_code == 400, response.content
    assert response.json() == {
        "amount": ["Refunds would exceed the payment amount (400 remaining)."]
    }
    assert _refunded(payment) == 2600
    assert _snapshot(payment)["amount_refunded"] == 2600
    assert not _audit().objects.filter(action="refund.created").exists()


def test_admin_demoted_before_the_transaction_gets_403(monkeypatch):
    org = _acme()
    payment = _paid(org)
    admin_membership, admin = _client(org)
    before, counts = _snapshot(payment), _counts()
    membership_model = type(admin_membership)
    calls = _install_hook(
        monkeypatch,
        lambda: membership_model.objects.filter(pk=admin_membership.pk).update(role="member"),
    )

    response = _refund(admin, payment, 100)

    assert "payments.record_refund" in calls
    _assert_refused(response, 403, FORBIDDEN, payment, before, counts)


def test_payment_deleted_before_the_transaction_gets_invalid_pk(monkeypatch):
    org = _acme()
    payment = _paid(org)
    payment_model = type(payment)
    _, admin = _client(org)
    counts = _counts()
    _install_hook(monkeypatch, lambda: payment_model.objects.filter(pk=payment.pk).delete())

    response = _refund(admin, payment, 100)

    assert response.status_code == 400, response.content
    assert response.json() == {"payment": [f'Invalid pk "{payment.pk}" - object does not exist.']}
    assert _counts() == counts
    assert _snapshot(payment)["amount_refunded"] == 0


def test_takes_the_invoice_write_lock_first_and_re_reads_inside_the_block(monkeypatch):
    org = _acme()
    payment = _paid(org)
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
        response = _refund(admin, payment, 100)

    assert response.status_code == 201, response.content
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "invoicing_invoice"'), block[:3]
    assert block[0].endswith(f"= {payment.invoice_id}"), block[0]
    for table in ("tenancy_membership", "invoicing_invoice", "payments_payment", "payments_refund"):
        assert any(sql.startswith("SELECT") and f'"{table}"' in sql for sql in block[1:]), (
            table,
            block,
        )
    invoice_model = require("invoicing.models").Invoice
    for model in (invoice_model, type(payment)):
        locked = [(in_atomic, seen) for m, in_atomic, seen in calls if m is model]
        assert locked, (model, calls)
        assert all(in_atomic for in_atomic, _ in locked)
        assert all(
            any(sql.startswith('UPDATE "invoicing_invoice"') for sql in seen) for _, seen in locked
        )
