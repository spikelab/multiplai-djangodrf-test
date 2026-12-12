"""The audit app: AuditLog and record_event."""

import datetime

import pytest
from django.conf import settings
from django.db import transaction
from django.db.models import ProtectedError

from tests.factories import make_membership, make_org, make_user
from tests.support import require

pytestmark = pytest.mark.django_db


def _audit_log():
    return require("audit.models").AuditLog


def _record_event():
    services = require("audit.services")
    assert callable(getattr(services, "record_event", None)), "Implement record_event"
    return services.record_event


def test_audit_app_is_installed_after_tenancy():
    apps = list(settings.INSTALLED_APPS)

    assert "audit" in apps
    assert apps.index("audit") > apps.index("tenancy")


def test_one_row_written_for_a_membership():
    record_event = _record_event()
    audit_log = _audit_log()
    membership = make_membership(role="viewer")
    actor = make_user()
    data = {"id": membership.pk, "username": membership.user.username, "role": "viewer"}

    with transaction.atomic():
        entry = record_event(
            membership.organization, actor, "membership.created", membership, None, "viewer", data
        )

    rows = list(audit_log.objects.all())
    assert len(rows) == 1
    row = rows[0]
    assert row.pk == entry.pk
    assert row.organization_id == membership.organization_id
    assert row.actor_id == actor.pk
    assert row.action == "membership.created"
    assert row.object_type == "membership"
    assert row.object_id == membership.pk
    assert row.from_state is None
    assert row.to_state == "viewer"
    assert row.data == data
    assert row.created_at is not None


def test_data_is_stored_as_rendered_json():
    record_event = _record_event()
    membership = make_membership()
    when = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.UTC)

    entry = record_event(
        membership.organization, None, "membership.updated", membership, "member", "admin",
        {"at": when, "nested": {"day": datetime.date(2026, 1, 2)}},
    )

    entry.refresh_from_db()
    assert entry.data == {"at": "2026-01-02T03:04:05Z", "nested": {"day": "2026-01-02"}}


def test_explicit_object_id_is_kept_for_a_deleted_object():
    record_event = _record_event()
    membership = make_membership(role="viewer")
    org, former_id = membership.organization, membership.pk
    membership.delete()

    entry = record_event(
        org, None, "membership.deleted", membership, "viewer", None, {"id": former_id},
        object_id=former_id,
    )

    entry.refresh_from_db()
    assert entry.object_type == "membership"
    assert entry.object_id == former_id


def test_caller_rollback_removes_the_row():
    record_event = _record_event()
    audit_log = _audit_log()
    membership = make_membership()

    with pytest.raises(RuntimeError), transaction.atomic():
        record_event(
            membership.organization, None, "membership.created", membership, None, "member", {}
        )
        raise RuntimeError("caller fails after recording")

    assert audit_log.objects.count() == 0


def test_row_with_no_actor():
    record_event = _record_event()
    membership = make_membership()

    entry = record_event(
        membership.organization, None, "membership.created", membership, None, "member", {}
    )

    entry.refresh_from_db()
    assert entry.actor_id is None
    assert entry.actor is None


def test_newest_rows_come_first():
    record_event = _record_event()
    audit_log = _audit_log()
    membership = make_membership()
    first = record_event(membership.organization, None, "a", membership, None, None, {})
    second = record_event(membership.organization, None, "b", membership, None, None, {})

    assert [row.pk for row in audit_log.objects.all()] == [second.pk, first.pk]


def test_user_who_is_only_an_audit_actor_cannot_be_deleted():
    record_event = _record_event()
    audit_log = _audit_log()
    membership = make_membership()
    actor = make_user()
    entry = record_event(membership.organization, actor, "x", membership, None, None, {})

    with pytest.raises(ProtectedError), transaction.atomic():
        actor.delete()

    assert type(actor).objects.filter(pk=actor.pk).exists()
    assert audit_log.objects.filter(pk=entry.pk, actor=actor).exists()


def test_organization_referenced_only_by_an_audit_row_cannot_be_deleted():
    record_event = _record_event()
    audit_log = _audit_log()
    org = make_org()
    membership = make_membership(organization=org)
    entry = record_event(org, None, "x", membership, None, None, {})
    membership.delete()

    with pytest.raises(ProtectedError), transaction.atomic():
        org.delete()

    assert type(org).objects.filter(pk=org.pk).exists()
    assert audit_log.objects.filter(pk=entry.pk).exists()
