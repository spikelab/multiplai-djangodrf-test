from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.response import Response

from invoicing.views import ReadFormPatchMixin
from subscriptions import services
from subscriptions.messages import SUBSCRIPTION_LOCKED
from subscriptions.models import Subscription
from subscriptions.serializers import (
    CancelSerializer,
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
    """Subscriptions of the organization: every member reads; admins and above create them,
    change their price and cancel them. No delete is offered."""

    read_serializer_class = SubscriptionSerializer
    write_serializer_classes = {
        "create": SubscriptionCreateSerializer,
        "partial_update": SubscriptionUpdateSerializer,
        "cancel": CancelSerializer,
    }
    min_roles = {"create": Role.ADMIN, "partial_update": Role.ADMIN, "cancel": Role.ADMIN}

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

    @action(detail=True, methods=["post"])
    def cancel(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        subscription = self.get_object()
        with locking.api_lock_conflict(SUBSCRIPTION_LOCKED):
            subscription = services.cancel_subscription(
                subscription=subscription,
                at_period_end=serializer.validated_data["at_period_end"],
                actor=request.user,
                require_role=Role.ADMIN,
            )
        return Response(self._read(subscription))
