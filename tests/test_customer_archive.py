from datetime import UTC, datetime

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import make_customer, make_membership, make_org
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
ALREADY = {"detail": "Customer is already archived."}
LOCKED = {"detail": "The customer is being changed by another request. Try again."}
FROZEN = datetime(2026, 3, 1, 12, 30, tzinfo=UTC)
LIST = "/api/orgs/acme/customers/"


def _customer_model():
    return require("customers.models").Customer


def _audit_log():
    return require("audit.models").AuditLog


def _archive_url(customer, slug="acme"):
    return f"/api/orgs/{slug}/customers/{customer.pk}/archive/"


def _setup(role="member"):
    org = make_org(name="Acme", slug="acme")
    customer = make_customer(organization=org, name="Buyer", email="buyer@example.com")
    membership = make_membership(organization=org, role=role)
    return org, customer, membership, client_for(membership.user)


def _archived_at(customer):
    return _customer_model().objects.get(pk=customer.pk).archived_at


def _install_hook(monkeypatch, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(point, **context):
        calls.append((point, context))
        if point == "customers.archive_customer":
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


# --- archiving --------------------------------------------------------------------------------


def test_member_archives_and_the_default_list_then_hides_the_customer(monkeypatch):
    _, customer, _, client = _setup()
    freeze(monkeypatch, FROZEN)

    response = client.post(_archive_url(customer))

    assert response.status_code == 200
    assert response.json() == {
        "id": customer.pk,
        "name": "Buyer",
        "email": "buyer@example.com",
        "archived_at": "2026-03-01T12:30:00Z",
    }
    assert _archived_at(customer) == FROZEN
    assert client.get(LIST).json()["count"] == 0
    listed = client.get(LIST, {"include_archived": "true"}).json()
    assert [row["id"] for row in listed["results"]] == [customer.pk]


def test_archive_twice_is_refused_and_keeps_the_first_time(monkeypatch):
    _, customer, _, client = _setup()
    freeze(monkeypatch, FROZEN)
    assert client.post(_archive_url(customer)).status_code == 200
    audit_before = _audit_log().objects.count()
    freeze(monkeypatch, datetime(2026, 4, 1, tzinfo=UTC))

    response = client.post(_archive_url(customer))

    assert response.status_code == 400
    assert response.json() == ALREADY
    assert _archived_at(customer) == FROZEN
    assert _audit_log().objects.count() == audit_before


def test_viewer_cannot_archive():
    _, customer, _, client = _setup(role="viewer")
    audit_before = _audit_log().objects.count()

    response = client.post(_archive_url(customer))

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _archived_at(customer) is None
    assert _audit_log().objects.count() == audit_before


def test_other_organizations_customer_is_not_found():
    _, _, _, client = _setup()
    beta_customer = make_customer(organization=make_org(name="Beta", slug="beta"))

    response = client.post(_archive_url(beta_customer))

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert _archived_at(beta_customer) is None


# --- audit row --------------------------------------------------------------------------------


def test_archive_writes_one_audit_row():
    org, customer, membership, client = _setup()
    before = set(_audit_log().objects.values_list("id", flat=True))

    assert client.post(_archive_url(customer)).status_code == 200

    new_rows = list(_audit_log().objects.exclude(id__in=before))
    assert len(new_rows) == 1
    row = new_rows[0]
    assert (
        row.organization_id,
        row.action,
        row.actor_id,
        row.object_type,
        row.object_id,
        row.from_state,
        row.to_state,
    ) == (org.pk, "customer.archived", membership.user_id, "customer", customer.pk, "active",
          "archived")


def test_audit_row_keeps_its_snapshot_after_a_rename():
    _, customer, _, client = _setup()
    assert client.post(_archive_url(customer)).status_code == 200
    captured = client.get(f"{LIST}{customer.pk}/").json()

    renamed = client.patch(f"{LIST}{customer.pk}/", {"name": "New Name"})

    assert renamed.status_code == 200
    row = _audit_log().objects.get(action="customer.archived", object_id=customer.pk)
    assert row.data == captured
    assert row.data["name"] == "Buyer"
    assert row.data["archived_at"] is not None


# --- fresh read, lock conflict --------------------------------------------------------------


def test_role_lowered_before_the_transaction_is_rechecked(monkeypatch):
    _, customer, membership, client = _setup()
    audit_before = _audit_log().objects.count()
    calls = _install_hook(
        monkeypatch,
        lambda: type(membership).objects.filter(pk=membership.pk).update(role="viewer"),
    )

    response = client.post(_archive_url(customer))

    assert calls == [("customers.archive_customer", {"customer_id": customer.pk})]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _archived_at(customer) is None
    assert _audit_log().objects.count() == audit_before


def test_customer_deleted_before_the_transaction_gets_404(monkeypatch):
    _, customer, _, client = _setup()
    audit_before = _audit_log().objects.count()
    _install_hook(
        monkeypatch, lambda: _customer_model().objects.filter(pk=customer.pk).delete()
    )

    response = client.post(_archive_url(customer))

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert _audit_log().objects.count() == audit_before


def test_archived_before_the_transaction_gets_400_and_writes_nothing(monkeypatch):
    _, customer, _, client = _setup()
    audit_before = _audit_log().objects.count()
    _install_hook(
        monkeypatch,
        lambda: _customer_model().objects.filter(pk=customer.pk).update(archived_at=FROZEN),
    )

    response = client.post(_archive_url(customer))

    assert response.status_code == 400
    assert response.json() == ALREADY
    assert _archived_at(customer) == FROZEN
    assert _audit_log().objects.count() == audit_before


def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    _, customer, _, client = _setup()
    audit_before = _audit_log().objects.count()
    locked_models = []

    def locked(model, pk):
        locked_models.append((model, pk))
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    response = client.post(_archive_url(customer))

    assert response.status_code == 409
    assert response.json() == LOCKED
    assert locked_models == [(_customer_model(), customer.pk)]
    assert _archived_at(customer) is None
    assert _audit_log().objects.count() == audit_before


def test_write_lock_on_the_customer_comes_before_the_re_reads():
    _, customer, _, client = _setup()

    with CaptureQueriesContext(connection) as ctx:
        response = client.post(_archive_url(customer))

    assert response.status_code == 200
    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith('UPDATE "customers_customer"'), block[:3]
    assert any(
        sql.startswith("SELECT") and '"tenancy_membership"' in sql for sql in block[1:]
    ), block
    assert any(
        sql.startswith("SELECT") and 'FROM "customers_customer"' in sql for sql in block[1:]
    ), block


# --- concurrency ------------------------------------------------------------------------------


def test_two_archives_at_the_same_time(tmp_path):
    result = run_scenario("customers.concurrent_archive", tmp_path)

    assert result["db_name"] == str(tmp_path / "db.sqlite3")
    responses = sorted(result["responses"], key=lambda r: r["status"])
    assert [r["status"] for r in responses] == [200, 400], result["responses"]
    assert responses[0]["body"]["archived_at"] is not None
    assert responses[1]["body"] == ALREADY
    assert result["archived_rows"] == 1
    assert result["archived_at_set"] is True
