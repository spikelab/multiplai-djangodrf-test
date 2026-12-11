"""Guarded writes of the tenancy app."""

from django.db import transaction

from audit import services as audit_services
from tenancy import hooks, locking
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role
from tenancy.serializers import OrganizationSerializer

SETTINGS_FIELDS = ("name", "payment_terms_days")


def update_settings(*, organization: Organization, actor, data: dict) -> Organization:
    """Apply the owner's changes to `name` and `payment_terms_days`; audit only real changes."""
    hooks.before_transaction("tenancy.update_settings", organization_id=organization.pk)
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.OWNER)
        fresh = Organization.objects.select_for_update().get(pk=organization.pk)
        changes = {
            field: data[field]
            for field in SETTINGS_FIELDS
            if field in data and data[field] != getattr(fresh, field)
        }
        if changes:
            for field, value in changes.items():
                setattr(fresh, field, value)
            fresh.save(update_fields=list(changes))
            audit_services.record_event(
                fresh,
                actor,
                "organization.updated",
                fresh,
                None,
                None,
                OrganizationSerializer(fresh).data,
            )
    return fresh
