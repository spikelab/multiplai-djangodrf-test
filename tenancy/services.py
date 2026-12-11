"""Guarded writes of the tenancy app."""

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from audit import services as audit_services
from tenancy import hooks, locking
from tenancy.exceptions import BadRequest
from tenancy.guard import recheck_caller
from tenancy.models import Membership, Organization
from tenancy.roles import Role, may_manage_membership
from tenancy.serializers import MembershipSerializer, OrganizationSerializer

SETTINGS_FIELDS = ("name", "payment_terms_days")
LAST_OWNER = "The organization must keep at least one owner."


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


# Membership audit recorders. They are the only writers of membership audit rows: the API
# services and the admin hooks both call them. Each runs in the caller's transaction.


def audit_membership_created(membership: Membership, actor):
    """Write and return the `membership.created` AuditLog row."""
    return audit_services.record_event(
        membership.organization,
        actor,
        "membership.created",
        membership,
        None,
        membership.role,
        MembershipSerializer(membership).data,
    )


def audit_membership_updated(membership: Membership, actor, *, old_role: str):
    """Write and return the `membership.updated` row."""
    return audit_services.record_event(
        membership.organization,
        actor,
        "membership.updated",
        membership,
        old_role,
        membership.role,
        MembershipSerializer(membership).data,
    )


def audit_membership_deleted(membership: Membership, actor):
    """Delete the membership, then write and return its `membership.deleted` row.

    The id and read output are captured first: Django clears the pk on delete.
    """
    organization = membership.organization
    data = MembershipSerializer(membership).data
    pk = membership.pk
    role = membership.role
    membership.delete()
    return audit_services.record_event(
        organization, actor, "membership.deleted", membership, role, None, data, object_id=pk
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


def _fresh_target(membership: Membership) -> Membership:
    """Re-read the target under the lock; 404 when it has gone."""
    target = (
        Membership.objects.select_for_update()
        .select_related("organization", "user")
        .filter(pk=membership.pk, organization_id=membership.organization_id)
        .first()
    )
    if target is None:
        raise NotFound()
    return target


def _refuse_removing_last_owner(target: Membership) -> None:
    """400 when `target` is the organization's only owner; call only when it stops being one."""
    if target.role != Role.OWNER:
        return
    owners = Membership.objects.filter(organization_id=target.organization_id, role=Role.OWNER)
    if owners.count() == 1:
        raise BadRequest(LAST_OWNER)


def update_membership(*, membership: Membership, actor, data: dict) -> Membership:
    """Change the role of a membership, checked on the fresh read; a no-op writes nothing."""
    organization_id = membership.organization_id
    hooks.before_transaction(
        "tenancy.update_membership", organization_id=organization_id, membership_id=membership.pk
    )
    with transaction.atomic():
        locking.lock_row(Organization, organization_id)
        caller = recheck_caller(organization_id=organization_id, user=actor, min_role=Role.ADMIN)
        target = _fresh_target(membership)
        requested = data.get("role", target.role)
        if not may_manage_membership(caller.role, target.role, requested):
            raise PermissionDenied()
        if requested == target.role:
            return target
        _refuse_removing_last_owner(target)
        old_role = target.role
        target.role = requested
        target.save(update_fields=["role"])
        audit_membership_updated(target, actor, old_role=old_role)
    return target


def delete_membership(*, membership: Membership, actor) -> None:
    """Remove a membership: any member may leave; others need the scope to manage the target."""
    organization_id = membership.organization_id
    hooks.before_transaction(
        "tenancy.delete_membership", organization_id=organization_id, membership_id=membership.pk
    )
    with transaction.atomic():
        locking.lock_row(Organization, organization_id)
        caller = recheck_caller(organization_id=organization_id, user=actor, min_role=Role.VIEWER)
        target = _fresh_target(membership)
        if target.pk != caller.pk and not may_manage_membership(caller.role, target.role):
            raise PermissionDenied()
        _refuse_removing_last_owner(target)
        audit_membership_deleted(target, actor)
