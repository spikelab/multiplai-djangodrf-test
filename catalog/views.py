from rest_framework import mixins

from catalog import services
from catalog.models import Product
from catalog.serializers import ProductSerializer
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

PRODUCT_LOCKED = "The product is being changed by another request. Try again."


class ProductViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Products of the organization: every member reads; admins and owners create and edit."""

    serializer_class = ProductSerializer
    min_roles = {"create": Role.ADMIN, "partial_update": Role.ADMIN}

    def get_queryset(self):
        return Product.objects.filter(organization=self.organization).order_by("id")

    def perform_create(self, serializer) -> None:
        with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
            serializer.instance = services.create_product(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(PRODUCT_LOCKED):
            serializer.instance = services.update_product(
                product=serializer.instance,
                actor=self.request.user,
                data=serializer.validated_data,
            )
