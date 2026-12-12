"""The caller re-check every guarded API write makes on the fresh read, under the write lock."""

from rest_framework.exceptions import NotFound, PermissionDenied

from tenancy.models import Membership
from tenancy.roles import role_at_least


def recheck_caller(*, organization_id: int, user, min_role: str) -> Membership:
    """Re-read the caller's membership: 404 when it is gone, 403 when its role is too low."""
    membership = (
        Membership.objects.select_for_update()
        .filter(organization_id=organization_id, user=user)
        .first()
    )
    if membership is None:
        raise NotFound()
    if not role_at_least(membership.role, min_role):
        raise PermissionDenied()
    return membership
