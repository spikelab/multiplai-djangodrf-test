from rest_framework import mixins
from rest_framework.response import Response

from catalog import services
from catalog.models import Price, Product
from catalog.serializers import PriceSerializer, ProductSerializer
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

PRODUCT_LOCKED = "The product is being changed by another request. Try again."
PRICE_LOCKED = "The price is being changed by another request. Try again."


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


class PriceViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Prices of the organization: every member reads; admins and owners create and
    deactivate."""

    serializer_class = PriceSerializer
    min_roles = {"create": Role.ADMIN, "partial_update": Role.ADMIN}

    def get_queryset(self):
        return (
            Price.objects.filter(organization=self.organization)
            .select_related("product")
            .order_by("id")
        )

    def perform_create(self, serializer) -> None:
        with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
            serializer.instance = services.create_price(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )

    def partial_update(self, request, *args, **kwargs):
        # The body is not validated here: the service compares it with the fresh read.
        price = self.get_object()
        with locking.api_lock_conflict(PRICE_LOCKED):
            price = services.update_price(price=price, actor=request.user, raw_data=request.data)
        return Response(self.get_serializer(price).data)
