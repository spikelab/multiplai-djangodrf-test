from rest_framework import mixins

from customers import services
from customers.filters import CustomerFilter
from customers.models import Customer
from customers.serializers import CustomerSerializer
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

ORGANIZATION_LOCKED = "The organization is being changed by another request. Try again."


class CustomerViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Customers of the organization: every member reads; members and above create and edit."""

    serializer_class = CustomerSerializer
    filterset_class = CustomerFilter
    min_roles = {"create": Role.MEMBER, "partial_update": Role.MEMBER}

    def get_queryset(self):
        queryset = Customer.objects.filter(organization=self.organization).order_by("id")
        if self.action == "list" and not self._lists_archived():
            queryset = queryset.exclude(archived_at__isnull=False)
        return queryset

    def _lists_archived(self) -> bool:
        # `archived`, when given, alone decides; the filter applies it.
        params = self.request.query_params
        return "archived" in params or params.get("include_archived") == "true"

    def perform_create(self, serializer) -> None:
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            serializer.instance = services.create_customer(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            serializer.instance = services.update_customer(
                customer=serializer.instance,
                actor=self.request.user,
                data=serializer.validated_data,
            )
