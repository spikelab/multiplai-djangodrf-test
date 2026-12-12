"""The webhook endpoint API: create with a one-time secret, read, PUT and PATCH, each write a
guarded change with its audit row, and edits that touch only future events."""

import json
import random

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.concurrency import run_scenario
from tests.factories import (
    make_invoice,
    make_membership,
    make_org,
    make_webhook_delivery,
    make_webhook_endpoint,
)
from tests.sql import block_statements
from tests.support import require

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
READ_FIELDS = {"id", "organization", "url", "event_types", "active", "created_at"}
STORED = ("organization_id", "url", "event_types", "active", "signing_secret")
NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
ORG_LOCKED = {"detail": "The organization is being changed by another request. Try again."}
ENDPOINT_LOCKED = {"detail": "The webhook endpoint is being changed by another request. Try again."}
EMPTY = {"event_types": ["Select at least one event type."]}


def _endpoint_model():
    return require("webhooks.models").WebhookEndpoint


def _delivery_model():
    return require("webhooks.models").WebhookDelivery


def _audit_model():
    return require("audit.models").AuditLog


def _list_url(slug="acme"):
    return f"/api/orgs/{slug}/webhook-endpoints/"


def _detail_url(endpoint, slug="acme"):
    return f"/api/orgs/{slug}/webhook-endpoints/{endpoint.pk}/"


def _stored(endpoint):
    return _endpoint_model().objects.filter(pk=endpoint.pk).values(*STORED).get()


def _rows(action, endpoint_id):
    return _audit_model().objects.filter(
        action=action, object_type="webhookendpoint", object_id=endpoint_id
    )


def _results(response):
    assert response.status_code == 200, response.content
    return response.json()["results"]


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def admin(acme):
    return make_membership(organization=acme, role="admin")


@pytest.fixture
def owner(acme):
    return make_membership(organization=acme, role="owner")


@pytest.fixture
def endpoint(acme):
    return make_webhook_endpoint(
        organization=acme, url="https://example.com/hook", event_types=["invoice.paid"]
    )


def _post(user, body):
    return client_for(user).post(_list_url(), body, format="json")


def _patch(user, endpoint, body):
    return client_for(user).patch(_detail_url(endpoint), body, format="json")


# --- messages and event type normalization ---------------------------------------------------


def test_messages_are_defined():
    messages = require("webhooks.messages")

    assert getattr(messages, "ENDPOINT_LOCKED", None) == ENDPOINT_LOCKED["detail"]
    assert getattr(messages, "EVENT_TYPES_NOT_LIST", None) == "Enter a list of event type names."
    assert getattr(messages, "EVENT_TYPES_EMPTY", None) == "Select at least one event type."
    assert getattr(messages, "UNKNOWN_EVENT_TYPE", None) == "Unknown event type: {name}."
    assert getattr(messages, "DUPLICATE_EVENT_TYPE", None) == "Duplicate event type: {name}."


def _normalize():
    events = require("webhooks.events")
    assert callable(getattr(events, "normalize_event_types", None)), (
        "Implement webhooks.events.normalize_event_types"
    )
    return events.normalize_event_types


def _refusal(value):
    with pytest.raises(ValidationError) as raised:
        _normalize()(value)
    return raised.value.messages


@pytest.mark.parametrize(
    "value", ["invoice.paid", ("invoice.paid",), None, {"invoice.paid": 1}, ["invoice.paid", 3]]
)
def test_normalize_refuses_anything_but_a_list_of_strings(value):
    assert _refusal(value) == ["Enter a list of event type names."]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([], "Select at least one event type."),
        (["invoice.deleted"], "Unknown event type: invoice.deleted."),
        (["invoice.paid", "invoice.paid"], "Duplicate event type: invoice.paid."),
        # The first problem in the order sent decides the message.
        (["invoice.deleted", "invoice.paid", "invoice.paid"],
         "Unknown event type: invoice.deleted."),
        (["invoice.paid", "invoice.paid", "invoice.deleted"],
         "Duplicate event type: invoice.paid."),
        (["payment.created", "x", "y"], "Unknown event type: x."),
        (["refund.created", "payment.created", "refund.created"],
         "Duplicate event type: refund.created."),
    ],
)  # fmt: skip
def test_normalize_names_the_first_problem(value, message):
    assert _refusal(value) == [message]


def test_normalize_returns_any_valid_set_in_event_types_order():
    normalize = _normalize()
    rng = random.Random(20261212)

    for _ in range(200):
        names = rng.sample(EVENT_TYPES, rng.randint(1, len(EVENT_TYPES)))
        result = normalize(list(names))
        assert result == [name for name in EVENT_TYPES if name in names], names
        assert normalize(result) == result


# --- create ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_endpoint_is_created_in_the_callers_organization(acme, admin):
    beta = make_org(name="Beta", slug="beta")

    response = _post(
        admin.user,
        {
            "url": "https://example.com/hook",
            "event_types": ["invoice.paid"],
            "organization": beta.pk,
        },
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == READ_FIELDS | {"signing_secret"}
    assert body["organization"] == acme.pk
    assert body["active"] is True
    stored = _endpoint_model().objects.get(pk=body["id"])
    assert stored.organization_id == acme.pk
    assert stored.url == "https://example.com/hook"
    assert stored.event_types == ["invoice.paid"]
    assert stored.active is True
    assert not _endpoint_model().objects.filter(organization=beta).exists()


@pytest.mark.django_db
def test_invalid_url_is_refused(admin):
    response = _post(admin.user, {"url": "not a url", "event_types": ["invoice.paid"]})

    assert response.status_code == 400, response.content
    assert response.json() == {"url": ["Enter a valid URL."]}
    assert _endpoint_model().objects.count() == 0


@pytest.mark.django_db
def test_every_known_type_is_accepted(admin):
    response = _post(admin.user, {"url": "https://example.com/all", "event_types": EVENT_TYPES})

    assert response.status_code == 201, response.content
    assert response.json()["event_types"] == list(EVENT_TYPES)


# --- signing secret --------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_response_contains_the_stored_secret(admin):
    response = _post(admin.user, {"url": "https://example.com/h", "event_types": ["invoice.paid"]})

    assert response.status_code == 201, response.content
    secret = response.json()["signing_secret"]
    assert isinstance(secret, str) and secret
    assert _endpoint_model().objects.get(pk=response.json()["id"]).signing_secret == secret


@pytest.mark.django_db
def test_client_supplied_secret_is_ignored(admin):
    response = _post(
        admin.user,
        {
            "url": "https://example.com/h",
            "event_types": ["invoice.paid"],
            "signing_secret": "chosen-by-client",  # gitleaks:allow
        },
    )

    assert response.status_code == 201, response.content
    secret = response.json()["signing_secret"]
    assert secret and secret != "chosen-by-client"
    stored = _endpoint_model().objects.get(pk=response.json()["id"]).signing_secret
    assert stored == secret


@pytest.mark.django_db
def test_two_endpoints_get_different_secrets(admin):
    body = {"url": "https://example.com/h", "event_types": ["invoice.paid"]}

    first = _post(admin.user, body)
    second = _post(admin.user, body)

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["signing_secret"] != second.json()["signing_secret"]


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["admin", "owner"])
def test_later_reads_never_contain_the_secret(acme, endpoint, role):
    client = client_for(make_membership(organization=acme, role=role).user)
    make_webhook_endpoint(organization=acme)

    detail = client.get(_detail_url(endpoint))
    listing = client.get(_list_url())
    patch = client.patch(_detail_url(endpoint), {"url": "https://example.com/new"}, format="json")

    assert detail.status_code == 200, detail.content
    assert set(detail.json()) == READ_FIELDS
    items = _results(listing)
    assert len(items) == 2
    assert all(set(item) == READ_FIELDS for item in items)
    assert "signing_secret" not in listing.json()
    assert patch.status_code == 200, patch.content
    assert set(patch.json()) == READ_FIELDS
    assert patch.json()["url"] == "https://example.com/new"


# --- event types -----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("event_types", "expected"),
    [
        (["invoice.deleted"], {"event_types": ["Unknown event type: invoice.deleted."]}),
        (
            ["webhook_endpoint.updated"],
            {"event_types": ["Unknown event type: webhook_endpoint.updated."]},
        ),
        ([], EMPTY),
        (
            ["invoice.paid", "invoice.paid"],
            {"event_types": ["Duplicate event type: invoice.paid."]},
        ),
    ],
)
def test_create_refuses_bad_event_types(admin, event_types, expected):
    response = _post(admin.user, {"url": "https://example.com/h", "event_types": event_types})

    assert response.status_code == 400, response.content
    assert response.json() == expected
    assert _endpoint_model().objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("event_types", "expected"),
    [
        (["invoice.deleted"], {"event_types": ["Unknown event type: invoice.deleted."]}),
        (
            ["webhook_endpoint.updated"],
            {"event_types": ["Unknown event type: webhook_endpoint.updated."]},
        ),
        ([], EMPTY),
    ],
)
def test_patch_refuses_bad_event_types(admin, endpoint, event_types, expected):
    before = _stored(endpoint)
    audit_before = _audit_model().objects.count()

    response = _patch(admin.user, endpoint, {"event_types": event_types})

    assert response.status_code == 400, response.content
    assert response.json() == expected
    assert _stored(endpoint) == before
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_put_refuses_an_empty_event_type_list(admin, endpoint):
    before = _stored(endpoint)

    response = client_for(admin.user).put(
        _detail_url(endpoint),
        {"url": "https://example.com/other", "event_types": []},
        format="json",
    )

    assert response.status_code == 400, response.content
    assert response.json() == EMPTY
    assert _stored(endpoint) == before


@pytest.mark.django_db
def test_event_types_are_stored_in_list_order(admin):
    client = client_for(admin.user)

    response = client.post(
        _list_url(),
        {"url": "https://example.com/h", "event_types": ["payment.created", "invoice.paid"]},
        format="json",
    )

    assert response.status_code == 201, response.content
    assert response.json()["event_types"] == ["invoice.paid", "payment.created"]
    later = client.get(f"{_list_url()}{response.json()['id']}/")
    assert later.status_code == 200, later.content
    assert later.json()["event_types"] == ["invoice.paid", "payment.created"]


# --- edits -----------------------------------------------------------------------------------


def _listed_deliveries(client, endpoint):
    items = _results(client.get("/api/orgs/acme/webhook-deliveries/"))
    return {
        item["id"]: (item["status"], item["attempts"])
        for item in items
        if item["endpoint"] == endpoint.pk
    }


@pytest.mark.django_db
def test_deactivating_keeps_existing_deliveries(admin, endpoint):
    make_webhook_delivery(endpoint=endpoint, status="pending", attempts=2)
    make_webhook_delivery(endpoint=endpoint, status="failed", attempts=5, last_error="t")
    make_webhook_delivery(endpoint=endpoint, status="succeeded", attempts=1, next_attempt_at=None)
    client = client_for(admin.user)
    before = _listed_deliveries(client, endpoint)
    assert len(before) == 3

    response = client.patch(_detail_url(endpoint), {"active": False}, format="json")

    assert response.status_code == 200, response.content
    assert response.json()["active"] is False
    assert _listed_deliveries(client, endpoint) == before


@pytest.mark.django_db
def test_changing_event_types_keeps_existing_deliveries(acme, admin, endpoint):
    record_event = require("audit.services").record_event
    delivery = make_webhook_delivery(endpoint=endpoint, event_type="invoice.paid")
    control = make_webhook_endpoint(organization=acme, event_types=["invoice.paid"])
    client = client_for(admin.user)

    response = client.patch(
        _detail_url(endpoint), {"event_types": ["payment.created"]}, format="json"
    )

    assert response.status_code == 200, response.content
    assert response.json()["event_types"] == ["payment.created"]
    assert delivery.pk in _listed_deliveries(client, endpoint)

    record_event(acme, None, "invoice.paid", make_invoice(organization=acme), "open", "paid", {})

    assert list(_delivery_model().objects.filter(endpoint=endpoint)) == [delivery]
    fanned_out = _delivery_model().objects.filter(endpoint=control, event_type="invoice.paid")
    assert fanned_out.count() == 1


@pytest.mark.django_db
def test_reordered_event_types_change_nothing(acme, admin):
    endpoint = make_webhook_endpoint(
        organization=acme, event_types=["invoice.paid", "payment.created"]
    )
    audit_before = _audit_model().objects.count()

    response = _patch(admin.user, endpoint, {"event_types": ["payment.created", "invoice.paid"]})

    assert response.status_code == 200, response.content
    assert response.json()["event_types"] == ["invoice.paid", "payment.created"]
    assert _audit_model().objects.count() == audit_before
    assert _stored(endpoint)["event_types"] == ["invoice.paid", "payment.created"]


@pytest.mark.django_db
def test_put_changes_the_url_and_a_repeat_writes_nothing(admin, endpoint):
    client = client_for(admin.user)
    body = {"url": "https://example.com/moved", "event_types": ["invoice.paid"], "active": True}

    response = client.put(_detail_url(endpoint), body, format="json")

    assert response.status_code == 200, response.content
    assert set(response.json()) == READ_FIELDS
    assert response.json()["url"] == "https://example.com/moved"
    assert _stored(endpoint)["url"] == "https://example.com/moved"
    (row,) = _rows("webhook_endpoint.updated", endpoint.pk)
    assert (row.from_state, row.to_state) == ("active", "active")
    audit_before = _audit_model().objects.count()

    repeat = client.put(_detail_url(endpoint), body, format="json")

    assert repeat.status_code == 200, repeat.content
    assert repeat.json()["url"] == "https://example.com/moved"
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_put_requires_the_full_body(admin, endpoint):
    before = _stored(endpoint)

    response = client_for(admin.user).put(
        _detail_url(endpoint), {"url": "https://example.com/moved"}, format="json"
    )

    assert response.status_code == 400, response.content
    assert response.json() == {"event_types": ["This field is required."]}
    assert _stored(endpoint) == before


@pytest.mark.django_db
def test_delete_is_not_offered(owner, endpoint):
    response = client_for(owner.user).delete(_detail_url(endpoint))

    assert response.status_code == 405, response.content
    assert response.json() == {"detail": 'Method "DELETE" not allowed.'}
    assert _endpoint_model().objects.filter(pk=endpoint.pk).exists()


# --- audit -----------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(("active", "to_state"), [(None, "active"), (False, "inactive")])
def test_endpoint_creation_is_audited_with_its_states(admin, active, to_state):
    body = {"url": "https://example.com/h", "event_types": ["invoice.paid"]}
    if active is not None:
        body["active"] = active

    response = _post(admin.user, body)

    assert response.status_code == 201, response.content
    created = response.json()
    (row,) = _rows("webhook_endpoint.created", created["id"])
    assert row.actor_id == admin.user.pk
    assert row.organization_id == admin.organization_id
    assert row.from_state is None
    assert row.to_state == to_state
    assert set(row.data) == READ_FIELDS
    assert row.data["id"] == created["id"]
    assert created["signing_secret"] not in json.dumps(row.data)


@pytest.mark.django_db
def test_deactivating_an_endpoint_is_audited(admin, endpoint):
    make_webhook_delivery(endpoint=endpoint)
    deliveries_before = _delivery_model().objects.count()

    response = _patch(admin.user, endpoint, {"active": False})

    assert response.status_code == 200, response.content
    (row,) = _rows("webhook_endpoint.updated", endpoint.pk)
    assert row.actor_id == admin.user.pk
    assert (row.from_state, row.to_state) == ("active", "inactive")
    assert "signing_secret" not in row.data
    assert endpoint.signing_secret not in json.dumps(row.data)
    assert row.data["active"] is False
    assert _stored(endpoint)["active"] is False
    assert _delivery_model().objects.count() == deliveries_before


@pytest.mark.django_db
def test_url_change_keeps_the_same_states(owner, endpoint):
    response = _patch(owner.user, endpoint, {"url": "https://example.com/new"})

    assert response.status_code == 200, response.content
    (row,) = _rows("webhook_endpoint.updated", endpoint.pk)
    assert row.actor_id == owner.user.pk
    assert (row.from_state, row.to_state) == ("active", "active")
    assert row.data["url"] == "https://example.com/new"


@pytest.mark.django_db
def test_patch_that_changes_nothing_writes_no_row(admin, endpoint):
    audit_before = _audit_model().objects.count()

    response = _patch(
        admin.user, endpoint, {"url": endpoint.url, "event_types": list(endpoint.event_types)}
    )

    assert response.status_code == 200, response.content
    assert response.json()["url"] == endpoint.url
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_update_service_compares_with_the_fresh_row(acme, admin):
    services = require("webhooks.services")
    assert callable(getattr(services, "update_endpoint", None)), (
        "Implement webhooks.services.update_endpoint"
    )
    stale = make_webhook_endpoint(organization=acme, active=True)
    _endpoint_model().objects.filter(pk=stale.pk).update(active=False)

    unchanged = services.update_endpoint(endpoint=stale, actor=admin.user, data={"active": False})

    assert unchanged.active is False
    assert not _rows("webhook_endpoint.updated", stale.pk).exists()

    services.update_endpoint(endpoint=stale, actor=admin.user, data={"active": True})

    (row,) = _rows("webhook_endpoint.updated", stale.pk)
    assert (row.from_state, row.to_state) == ("inactive", "active")
    assert _stored(stale)["active"] is True


# --- lock order and races --------------------------------------------------------------------


def _assert_locked_first(block, table, checked):
    assert block, "no transaction block captured"
    assert block[0].startswith(f'UPDATE "{table}"'), block[:3]
    for name in checked:
        selects = [
            i for i, sql in enumerate(block) if sql.startswith("SELECT") and f'"{name}"' in sql
        ]
        assert selects, (name, block)
        assert min(selects) > 0, (name, block)
    for i, sql in enumerate(block):
        if sql.startswith("SELECT") and '"webhooks_webhookendpoint"' in sql:
            assert i > 0, block


@pytest.mark.django_db
def test_endpoint_writes_take_the_write_lock_first(admin, endpoint):
    client = client_for(admin.user)

    with CaptureQueriesContext(connection) as create_ctx:
        create = client.post(
            _list_url(), {"url": "https://example.com/h", "event_types": ["invoice.paid"]},
            format="json",
        )  # fmt: skip
    with CaptureQueriesContext(connection) as patch_ctx:
        patch = client.patch(_detail_url(endpoint), {"active": False}, format="json")

    assert create.status_code == 201, create.content
    assert patch.status_code == 200, patch.content
    _assert_locked_first(
        block_statements(create_ctx), "tenancy_organization", ["tenancy_membership"]
    )
    _assert_locked_first(
        block_statements(patch_ctx),
        "webhooks_webhookendpoint",
        ["tenancy_membership", "webhooks_webhookendpoint"],
    )


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    seen = []

    def hook(name, **context):
        seen.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return seen


@pytest.mark.django_db
def test_caller_demoted_before_the_patch_gets_403(monkeypatch, admin, endpoint):
    membership_model = require("tenancy.models").Membership
    audit_before = _audit_model().objects.count()
    seen = _install_hook(
        monkeypatch,
        "webhooks.update_endpoint",
        lambda: membership_model.objects.filter(pk=admin.pk).update(role="member"),
    )

    response = _patch(admin.user, endpoint, {"active": False})

    assert "webhooks.update_endpoint" in seen
    assert (response.status_code, response.json()) == (403, FORBIDDEN)
    assert _stored(endpoint)["active"] is True
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_caller_removed_before_the_create_gets_404(monkeypatch, admin, endpoint):
    membership_model = require("tenancy.models").Membership
    audit_before = _audit_model().objects.count()
    count_before = _endpoint_model().objects.count()
    seen = _install_hook(
        monkeypatch,
        "webhooks.create_endpoint",
        lambda: membership_model.objects.filter(pk=admin.pk).delete(),
    )

    response = _post(admin.user, {"url": "https://example.com/h", "event_types": ["invoice.paid"]})

    assert "webhooks.create_endpoint" in seen
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert _endpoint_model().objects.count() == count_before
    assert _stored(endpoint)["active"] is True
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_endpoint_removed_before_the_patch_gets_404(monkeypatch, admin, endpoint):
    audit_before = _audit_model().objects.count()
    seen = _install_hook(
        monkeypatch,
        "webhooks.update_endpoint",
        lambda: _endpoint_model().objects.filter(pk=endpoint.pk).delete(),
    )

    response = _patch(admin.user, endpoint, {"active": False})

    assert "webhooks.update_endpoint" in seen
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert _audit_model().objects.count() == audit_before


@pytest.mark.django_db
def test_write_lock_not_taken_in_time_gets_409(monkeypatch, admin, endpoint):
    locking = require("tenancy.locking")

    def lock_row(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", lock_row)
    count_before = _endpoint_model().objects.count()
    before = _stored(endpoint)
    audit_before = _audit_model().objects.count()

    create = _post(admin.user, {"url": "https://example.com/h", "event_types": ["invoice.paid"]})
    patch = _patch(admin.user, endpoint, {"active": False})

    assert (create.status_code, create.json()) == (409, ORG_LOCKED)
    assert (patch.status_code, patch.json()) == (409, ENDPOINT_LOCKED)
    assert _endpoint_model().objects.count() == count_before
    assert _stored(endpoint) == before
    assert _audit_model().objects.count() == audit_before


def test_two_deactivations_at_the_same_time(tmp_path):
    result = run_scenario("webhooks.concurrent_endpoint_deactivations", tmp_path)

    assert result["statuses"] == [200, 200], result
    assert all(body["active"] is False for body in result["bodies"]), result
    assert result["active"] is False
    assert result["updated_rows"] == [["active", "inactive"]]
