from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import TenantGenericViewSet
from webhooks import services
from webhooks.messages import DELIVERY_LOCKED, ENDPOINT_LOCKED
from webhooks.models import WebhookDelivery, WebhookEndpoint
from webhooks.serializers import (
    WebhookDeliverySerializer,
    WebhookEndpointCreateSerializer,
    WebhookEndpointSerializer,
    WebhookEndpointWriteSerializer,
)

WRITE_ACTIONS = ("create", "update", "partial_update")


class WebhookEndpointViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet
):
    """The organization's webhook endpoints, newest first, for admins and owners.

    No `destroy` is offered, so deliveries are never removed with their endpoint: an owner's
    DELETE gets 405 and a member's 403.
    """

    serializer_class = WebhookEndpointSerializer
    min_roles = {
        "list": Role.ADMIN,
        "retrieve": Role.ADMIN,
        "create": Role.ADMIN,
        "update": Role.ADMIN,
        "partial_update": Role.ADMIN,
    }

    def get_queryset(self):
        return WebhookEndpoint.objects.filter(organization=self.organization).order_by("-id")

    def get_serializer_class(self):
        if self.action in WRITE_ACTIONS:
            return WebhookEndpointWriteSerializer
        return WebhookEndpointSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with locking.api_lock_conflict(locking.ORGANIZATION_LOCKED):
            endpoint = services.create_endpoint(
                organization=self.organization, actor=request.user, **serializer.validated_data
            )
        return Response(
            WebhookEndpointCreateSerializer(endpoint).data, status=status.HTTP_201_CREATED
        )

    def update(self, request, *args, **kwargs):
        return self._update(request, partial=False)

    def partial_update(self, request, *args, **kwargs):
        return self._update(request, partial=True)

    def _update(self, request, *, partial: bool) -> Response:
        endpoint = self.get_object()
        serializer = self.get_serializer(data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        with locking.api_lock_conflict(ENDPOINT_LOCKED):
            result = services.update_endpoint(
                endpoint=endpoint, actor=request.user, data=serializer.validated_data
            )
        return Response(WebhookEndpointSerializer(result).data)


class WebhookDeliveryViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet
):
    """The organization's webhook deliveries, newest first, for admins and owners.

    Only `redeliver` changes a delivery. The write minimum is admin, so an unoffered method
    gets 403 below admin and 405 from admin up.
    """

    serializer_class = WebhookDeliverySerializer
    min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN, "redeliver": Role.ADMIN}

    def get_queryset(self):
        return (
            WebhookDelivery.objects.filter(endpoint__organization=self.organization)
            .select_related("endpoint")
            .order_by("-id")
        )

    @action(detail=True, methods=["post"], url_path="redeliver")
    def redeliver(self, request, *args, **kwargs):
        delivery = self.get_object()
        with locking.api_lock_conflict(DELIVERY_LOCKED):
            result = services.redeliver(delivery=delivery, actor=request.user)
        return Response(WebhookDeliverySerializer(result).data)
