from rest_framework import mixins

from tenancy.serializers import OrganizationSerializer
from tenancy.viewsets import TenantGenericViewSet


class OrganizationViewSet(mixins.RetrieveModelMixin, TenantGenericViewSet):
    """Settings of the organization named in the URL."""

    serializer_class = OrganizationSerializer
    min_roles = {}

    def get_object(self):
        return self.organization
