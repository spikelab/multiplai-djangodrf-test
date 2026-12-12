"""Concurrency scenarios for organization settings."""

from django.conf import settings

from tests.api import client_for
from tests.concurrent_scenarios import race
from tests.factories import make_membership, make_org
from tests.support import require


def identical_settings_patch() -> dict:
    audit_log = require("audit.models").AuditLog
    org = make_org(name="Acme", slug="acme", payment_terms_days=30)
    clients = [client_for(make_membership(organization=org, role="owner").user) for _ in range(2)]
    before = audit_log.objects.filter(action="organization.updated").count()

    responses = race(
        *(
            (lambda c=c: c.patch("/api/orgs/acme/", {"payment_terms_days": 14}, format="json"))
            for c in clients
        )
    )

    org.refresh_from_db()
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "new_audit_rows": audit_log.objects.filter(action="organization.updated").count()
        - before,
        "payment_terms_days": org.payment_terms_days,
    }


# --- membership changes ---------------------------------------------------------------------

_MEMBERSHIP_ACTIONS = ("membership.updated", "membership.deleted")


def _two_owners():
    org = make_org(name="Acme", slug="acme")
    owners = [make_membership(organization=org, role="owner") for _ in range(2)]
    return org, owners, [client_for(m.user) for m in owners]


def _membership_rows():
    audit_log = require("audit.models").AuditLog
    return {
        action: list(
            audit_log.objects.filter(action=action)
            .order_by("id")
            .values("object_id", "from_state", "to_state")
        )
        for action in _MEMBERSHIP_ACTIONS
    }


def _new_rows(before: dict) -> dict:
    after = _membership_rows()
    return {action: after[action][len(before[action]) :] for action in _MEMBERSHIP_ACTIONS}


def _outcome(org, responses, before) -> dict:
    membership = require("tenancy.models").Membership
    return {
        "db_name": str(settings.DATABASES["default"]["NAME"]),
        "responses": responses,
        "owner_count": membership.objects.filter(organization=org, role="owner").count(),
        "new_rows": _new_rows(before),
    }


def _url(membership) -> str:
    return f"/api/orgs/acme/memberships/{membership.pk}/"


def owners_demote_themselves() -> dict:
    org, owners, clients = _two_owners()
    before = _membership_rows()

    responses = race(
        *(
            (lambda c=c, m=m: c.patch(_url(m), {"role": "admin"}, format="json"))
            for c, m in zip(clients, owners, strict=True)
        )
    )
    return _outcome(org, responses, before)


def owners_remove_each_other() -> dict:
    org, owners, clients = _two_owners()
    before = _membership_rows()

    responses = race(
        *(
            (lambda c=c, m=m: c.delete(_url(m)))
            for c, m in zip(clients, reversed(owners), strict=True)
        )
    )
    return _outcome(org, responses, before)


def owners_demote_each_other() -> dict:
    org, owners, clients = _two_owners()
    before = _membership_rows()

    responses = race(
        *(
            (lambda c=c, m=m: c.patch(_url(m), {"role": "admin"}, format="json"))
            for c, m in zip(clients, reversed(owners), strict=True)
        )
    )
    return _outcome(org, responses, before)


def identical_role_change() -> dict:
    org, _owners, clients = _two_owners()
    viewer = make_membership(organization=org, role="viewer")
    before = _membership_rows()

    responses = race(
        *((lambda c=c: c.patch(_url(viewer), {"role": "member"}, format="json")) for c in clients)
    )
    viewer.refresh_from_db()
    return {**_outcome(org, responses, before), "viewer_id": viewer.pk, "role": viewer.role}
