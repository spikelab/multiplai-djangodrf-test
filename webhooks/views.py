from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.response import Response

from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import TenantGenericViewSet
from webhooks import services
from webhooks.messages import DELIVERY_LOCKED
from webhooks.models import WebhookDelivery
from webhooks.serializers import WebhookDeliverySerializer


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
