from rest_framework.permissions import BasePermission

from tenancy.roles import role_at_least


class TenantRolePermission(BasePermission):
    """401 for anonymous callers, then 404 for non-members, then the per-action role check."""

    def has_permission(self, request, view) -> bool:
        if not (request.user and request.user.is_authenticated):
            # DRF turns this into 401 because an authenticator is installed.
            return False
        view.resolve_tenant()
        return role_at_least(view.membership.role, view.required_role())
