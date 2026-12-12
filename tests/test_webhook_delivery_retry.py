"""record_attempt: success, the 1/2/4/8/16-minute backoff, and the S6 refusal of finished
deliveries, checked against a fresh read taken after SQLite's write lock."""

import ast
import re
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.clock import freeze
from tests.concurrency import run_scenario
from tests.factories import make_org, make_webhook_delivery, make_webhook_endpoint
from tests.sql import block_statements
from tests.support import require

BASE_DIR = Path(__file__).resolve().parent.parent
T = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
FIELDS = ("status", "attempts", "next_attempt_at", "last_error")
READ_FIELDS = {
    "id",
    "endpoint",
    "event_type",
    "payload",
    "status",
    "attempts",
    "next_attempt_at",
    "last_error",
}
# Copied from the spec: the closed list, in stored order.
EVENT_TYPES = (
    "invoice.finalized",
    "invoice.paid",
    "invoice.voided",
    "invoice.marked_uncollectible",
    "payment.created",
    "refund.created",
    "credit_note.created",
    "subscription.created",
    "subscription.renewed",
    "subscription.canceled",
    "membership.created",
    "membership.updated",
    "membership.deleted",
)


def _not_pending(pk, status):
    return f"Delivery {pk} is {status}; only pending deliveries accept attempts."


NOT_PENDING_RE = re.compile(
    r"Delivery \d+ is succeeded; only pending deliveries accept attempts\."
)


def _services():
    services = require("webhooks.services")
    for name in ("record_attempt", "DeliveryNotPending", "MAX_ATTEMPTS"):
        assert hasattr(services, name), f"Implement webhooks.services.{name}"
    return services


def _record_attempt(delivery, **kwargs):
    return _services().record_attempt(delivery, **kwargs)


def _delivery_model():
    return require("webhooks.models").WebhookDelivery


def _audit_model():
    return require("audit.models").AuditLog


def _fields(delivery):
    fresh = _delivery_model().objects.get(pk=delivery.pk)
    return tuple(getattr(fresh, name) for name in FIELDS)


# --- success and backoff ----------------------------------------------------------------------


@pytest.mark.django_db
def test_success_on_first_attempt():
    delivery = make_webhook_delivery(status="pending", attempts=0)

    returned = _record_attempt(delivery, ok=True)

    assert _fields(delivery) == ("succeeded", 1, None, "")
    assert (returned.pk, returned.status, returned.attempts) == (delivery.pk, "succeeded", 1)


@pytest.mark.django_db
def test_success_after_earlier_failures():
    delivery = make_webhook_delivery(status="pending", attempts=2, last_error="timeout")

    _record_attempt(delivery, ok=True)

    status, attempts, next_attempt_at, _ = _fields(delivery)
    assert (status, attempts, next_attempt_at) == ("succeeded", 3, None)


@pytest.mark.django_db
def test_five_failures_follow_the_schedule(monkeypatch):
    freeze(monkeypatch, T)
    services = _services()
    assert services.MAX_ATTEMPTS == 5
    delivery = make_webhook_delivery(status="pending", attempts=0)

    seen = []
    for n in range(1, 6):
        services.record_attempt(delivery, ok=False, error=f"timeout {n}")
        seen.append(_fields(delivery))

    assert seen == [
        ("pending", 1, T + timedelta(minutes=1), "timeout 1"),
        ("pending", 2, T + timedelta(minutes=2), "timeout 2"),
        ("pending", 3, T + timedelta(minutes=4), "timeout 3"),
        ("pending", 4, T + timedelta(minutes=8), "timeout 4"),
        ("failed", 5, T + timedelta(minutes=16), "timeout 5"),
    ]


@pytest.mark.django_db
def test_failure_without_error_text_stores_an_empty_last_error(monkeypatch):
    freeze(monkeypatch, T)
    delivery = make_webhook_delivery(status="pending", attempts=0, last_error="old")

    _record_attempt(delivery, ok=False)

    assert _fields(delivery) == ("pending", 1, T + timedelta(minutes=1), "")


# --- audit ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_final_attempt_outcomes_are_audited():
    audit = _audit_model().objects
    org = make_org()
    endpoint = make_webhook_endpoint(organization=org, event_types=list(EVENT_TYPES))
    winner = make_webhook_delivery(endpoint=endpoint, status="pending", attempts=0)
    loser = make_webhook_delivery(endpoint=endpoint, status="pending", attempts=0)
    deliveries_before = _delivery_model().objects.count()
    audit_before = audit.count()

    _record_attempt(winner, ok=True)
    for n in range(1, 5):
        _record_attempt(loser, ok=False, error="x")
        assert audit.count() == audit_before + 1, f"failure {n} wrote an audit row"
    _record_attempt(loser, ok=False, error="x")

    assert audit.count() == audit_before + 2
    succeeded = audit.filter(object_type="webhookdelivery", object_id=winner.pk)
    failed = audit.filter(object_type="webhookdelivery", object_id=loser.pk)
    assert list(succeeded.values_list("action", "from_state", "to_state", "actor")) == [
        ("webhook_delivery.succeeded", "pending", "succeeded", None)
    ]
    assert list(failed.values_list("action", "from_state", "to_state", "actor")) == [
        ("webhook_delivery.failed", "pending", "failed", None)
    ]
    assert succeeded.get().organization_id == org.pk
    assert failed.get().organization_id == org.pk

    # The audit data is the delivery read form after the change.
    data = succeeded.get().data
    assert set(data) == READ_FIELDS
    assert (data["id"], data["status"], data["attempts"]) == (winner.pk, "succeeded", 1)
    failed_data = failed.get().data
    assert set(failed_data) == READ_FIELDS
    assert (failed_data["status"], failed_data["attempts"]) == ("failed", 5)

    # Webhook audit actions are not event types: no fan-out.
    assert _delivery_model().objects.count() == deliveries_before


# --- S6 and stale reads -----------------------------------------------------------------------


def _assert_refused(delivery, status):
    services = _services()
    messages = require("webhooks.messages")
    assert messages.DELIVERY_NOT_PENDING == (
        "Delivery {id} is {status}; only pending deliveries accept attempts."
    )
    captured = _fields(delivery)
    audit_before = _audit_model().objects.count()

    for kwargs in ({"ok": True}, {"ok": False, "error": "x"}):
        with pytest.raises(services.DeliveryNotPending) as info:
            services.record_attempt(delivery, **kwargs)
        assert str(info.value) == _not_pending(delivery.pk, status)

    assert _fields(delivery) == captured
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_S6_record_attempt_on_succeeded_delivery():
    delivery = make_webhook_delivery(status="succeeded", attempts=1, next_attempt_at=None)

    _assert_refused(delivery, "succeeded")


@pytest.mark.django_db
def test_S6_record_attempt_on_failed_delivery():
    delivery = make_webhook_delivery(
        status="failed", attempts=5, next_attempt_at=T + timedelta(minutes=16), last_error="boom"
    )

    _assert_refused(delivery, "failed")


@pytest.mark.django_db
def test_stale_in_memory_instance_cannot_bypass_the_check():
    services = _services()
    delivery = make_webhook_delivery(status="pending", attempts=0)
    stale = _delivery_model().objects.get(pk=delivery.pk)
    _delivery_model().objects.filter(pk=delivery.pk).update(status="succeeded")
    captured = _fields(delivery)
    audit_before = _audit_model().objects.count()

    with pytest.raises(services.DeliveryNotPending) as info:
        services.record_attempt(stale, ok=True)

    assert str(info.value) == _not_pending(delivery.pk, "succeeded")
    assert captured[:2] == ("succeeded", 0)
    assert _fields(delivery) == captured
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_stale_attempts_count_is_not_used():
    # The new attempts value comes from the fresh row, not the passed instance.
    delivery = make_webhook_delivery(status="pending", attempts=0)
    stale = _delivery_model().objects.get(pk=delivery.pk)
    _delivery_model().objects.filter(pk=delivery.pk).update(attempts=3)

    _record_attempt(stale, ok=True)

    assert _fields(delivery)[:2] == ("succeeded", 4)


# --- lock order and locked database -----------------------------------------------------------


@pytest.mark.django_db
def test_record_attempt_takes_the_write_lock_first():
    delivery = make_webhook_delivery(status="pending", attempts=0)
    table = '"webhooks_webhookdelivery"'

    with CaptureQueriesContext(connection) as ctx:
        _record_attempt(delivery, ok=True)

    block = block_statements(ctx)
    assert block, [q["sql"] for q in ctx.captured_queries]
    assert block[0].startswith(f"UPDATE {table}"), block[:3]
    selects = [i for i, sql in enumerate(block) if sql.startswith("SELECT") and table in sql]
    assert selects, block
    assert all(i > 0 for i in selects), block


@pytest.mark.django_db
def test_write_lock_not_taken_in_time(monkeypatch):
    services = _services()
    delivery = make_webhook_delivery(status="pending", attempts=0)
    captured = _fields(delivery)
    audit_before = _audit_model().objects.count()

    def raiser(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr("tenancy.locking.lock_row", raiser)

    with pytest.raises(OperationalError) as info:
        services.record_attempt(delivery, ok=True)

    assert type(info.value) is OperationalError
    assert "database is locked" in str(info.value)
    assert _fields(delivery) == captured
    assert _audit_model().objects.count() == audit_before


# --- concurrency on a file database -----------------------------------------------------------


def test_S6_concurrent_final_attempts(tmp_path):
    result = run_scenario("webhooks.concurrent_final_attempts", tmp_path)

    results = result["results"]
    assert len(results) == 2
    assert not any(r["error_type"] == "OperationalError" for r in results), results
    returned = [r for r in results if r["returned"]]
    refused = [r for r in results if not r["returned"]]
    assert len(returned) == 1, results
    assert len(refused) == 1, results
    assert refused[0]["error_type"] == "DeliveryNotPending", results
    assert NOT_PENDING_RE.fullmatch(refused[0]["error"]), results
    assert (result["status"], result["attempts"]) == ("succeeded", 1)
    assert result["succeeded_rows"] == 1


def test_S6_concurrent_failures_both_count(tmp_path):
    result = run_scenario("webhooks.concurrent_failures", tmp_path)

    results = result["results"]
    assert len(results) == 2
    assert all(r == {"returned": True, "error_type": None, "error": None} for r in results), (
        results
    )
    assert (result["status"], result["attempts"]) == ("pending", 2)


# --- nothing is sent --------------------------------------------------------------------------


@pytest.mark.django_db
def test_fan_out_and_attempts_with_network_blocked(monkeypatch):
    record_event = require("audit.services").record_event
    calls = []

    def recorder(self, *args, **kwargs):
        calls.append(args)
        raise OSError("network is blocked in this test")

    monkeypatch.setattr(socket.socket, "connect", recorder)
    org = make_org()
    endpoint = make_webhook_endpoint(organization=org, event_types=list(EVENT_TYPES))

    for event_type in EVENT_TYPES:
        record_event(org, None, event_type, org, None, None, {})
    deliveries = list(_delivery_model().objects.filter(endpoint=endpoint).order_by("id"))
    assert [d.event_type for d in deliveries] == list(EVENT_TYPES)

    _record_attempt(deliveries[0], ok=True)
    _record_attempt(deliveries[1], ok=False, error="x")

    assert calls == []
    assert _delivery_model().objects.filter(endpoint=endpoint).count() == 13
    assert _fields(deliveries[0])[:2] == ("succeeded", 1)
    assert _fields(deliveries[1])[:2] == ("pending", 1)


NETWORK_MODULES = {"socket", "urllib", "http", "requests"}


def test_no_webhooks_module_imports_a_network_library():
    found = []
    for path in sorted((BASE_DIR / "webhooks").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                if name.split(".")[0] in NETWORK_MODULES or name == "http.client":
                    found.append((str(path.relative_to(BASE_DIR)), name))

    assert found == []
