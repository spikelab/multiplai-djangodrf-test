from rest_framework import mixins

from invoicing.views import ReadFormPatchMixin
from subscriptions import services
from subscriptions.messages import SUBSCRIPTION_LOCKED
from subscriptions.models import Subscription
from subscriptions.serializers import (
    SubscriptionCreateSerializer,
    SubscriptionSerializer,
    SubscriptionUpdateSerializer,
)
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet


class SubscriptionViewSet(
    ReadFormPatchMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Subscriptions of the organization: every member reads; admins and above create them and
    change their price. No delete is offered."""

    read_serializer_class = SubscriptionSerializer
    write_serializer_classes = {
        "create": SubscriptionCreateSerializer,
        "partial_update": SubscriptionUpdateSerializer,
    }
    min_roles = {"create": Role.ADMIN, "partial_update": Role.ADMIN}

    def get_queryset(self):
        return (
            Subscription.objects.filter(organization=self.organization)
            .select_related("customer", "price")
            .order_by("-id")
        )

    def perform_create(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(SUBSCRIPTION_LOCKED):
            serializer.instance = services.create_subscription(
                organization=self.organization,
                customer_id=data["customer"].pk,
                price_id=data["price"].pk,
                actor=self.request.user,
            )

    def perform_update(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(SUBSCRIPTION_LOCKED):
            serializer.instance = services.change_price(
                subscription=serializer.instance,
                price_id=data["price"].pk if "price" in data else None,
                actor=self.request.user,
            )
