from rest_framework import mixins

from audit.filters import AuditLogFilter
from audit.models import AuditLog
from audit.serializers import AuditLogSerializer
from tenancy.roles import Role
from tenancy.viewsets import TenantGenericViewSet


class AuditLogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet):
    """The organization's audit rows, newest first, read-only, for admins and owners."""

    serializer_class = AuditLogSerializer
    filterset_class = AuditLogFilter
    min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN}

    def get_queryset(self):
        return (
            AuditLog.objects.filter(organization=self.organization)
            .select_related("actor")
            .order_by("-created_at", "-id")
        )
