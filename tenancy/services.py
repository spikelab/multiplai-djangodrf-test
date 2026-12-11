"""Guarded writes of the tenancy app."""

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit import services as audit_services
from tenancy import hooks, locking
from tenancy.guard import recheck_caller
from tenancy.models import Membership, Organization
from tenancy.roles import Role, may_manage_membership
from tenancy.serializers import MembershipSerializer, OrganizationSerializer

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


def audit_membership_created(membership: Membership, actor):
    """Write and return the `membership.created` AuditLog row in the caller's transaction.

    The only writer of this row: the API service and the admin hooks both call it.
    """
    return audit_services.record_event(
        membership.organization,
        actor,
        "membership.created",
        membership,
        None,
        membership.role,
        MembershipSerializer(membership).data,
    )


def create_membership(*, organization: Organization, actor, username: str, role: str) -> Membership:
    """Add an existing user to the organization at once, checked on the fresh read."""
    hooks.before_transaction(
        "tenancy.create_membership", organization_id=organization.pk, username=username
    )
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        caller = recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise ValidationError({"username": ["No user with this username."]})
        existing = (
            Membership.objects.select_for_update()
            .filter(organization_id=organization.pk, user=user)
            .first()
        )
        if not may_manage_membership(caller.role, role, existing.role if existing else None):
            raise PermissionDenied()
        if existing is not None:
            raise ValidationError(
                {"username": ["This user is already a member of this organization."]}
            )
        membership = Membership.objects.create(organization=organization, user=user, role=role)
        audit_membership_created(membership, actor)
    return membership
