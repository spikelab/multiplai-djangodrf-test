from rest_framework import mixins

from tenancy import locking, services
from tenancy.roles import Role
from tenancy.serializers import OrganizationSerializer
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

ORGANIZATION_LOCKED = "The organization is being changed by another request. Try again."


class OrganizationViewSet(PatchUpdateMixin, mixins.RetrieveModelMixin, TenantGenericViewSet):
    """Settings of the organization named in the URL."""

    serializer_class = OrganizationSerializer
    min_roles = {"partial_update": Role.OWNER}

    def get_object(self):
        return self.organization

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            serializer.instance = services.update_settings(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )
