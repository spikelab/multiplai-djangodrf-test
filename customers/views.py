from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from customers import csv_import, services
from customers.filters import CustomerFilter
from customers.models import Customer
from customers.serializers import CustomerImportSerializer, CustomerSerializer
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

CUSTOMER_LOCKED = "The customer is being changed by another request. Try again."


class CustomerViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Customers of the organization: every member reads; members and above create, edit,
    import and archive."""

    serializer_class = CustomerSerializer
    filterset_class = CustomerFilter
    min_roles = {
        "create": Role.MEMBER,
        "partial_update": Role.MEMBER,
        "archive": Role.MEMBER,
        "import_csv": Role.MEMBER,
    }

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
        with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
            serializer.instance = services.create_customer(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
            serializer.instance = services.update_customer(
                customer=serializer.instance,
                actor=self.request.user,
                data=serializer.validated_data,
            )

    @action(detail=True, methods=["post"], url_path="archive")
    def archive(self, request, *args, **kwargs):
        customer = self.get_object()
        with locking.api_lock_conflict(CUSTOMER_LOCKED):
            customer = services.archive_customer(customer=customer, actor=request.user)
        return Response(self.get_serializer(customer).data)

    @action(detail=False, methods=["post"], url_path="import")
    def import_csv(self, request, *args, **kwargs):
        payload = CustomerImportSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
                counts = csv_import.import_customers(
                    organization=self.organization,
                    actor=request.user,
                    text=payload.validated_data["csv"],
                )
        except csv_import.ImportRefused as exc:
            # A response, not an APIException: DRF would turn the line numbers into strings.
            return Response({"errors": exc.errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response(counts.as_dict())
