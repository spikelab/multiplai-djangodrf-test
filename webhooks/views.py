from rest_framework import mixins

from tenancy.roles import Role
from tenancy.viewsets import TenantGenericViewSet
from webhooks.models import WebhookDelivery
from webhooks.serializers import WebhookDeliverySerializer


class WebhookDeliveryViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet
):
    """The organization's webhook deliveries, newest first, read-only, for admins and owners.

    No unsafe action is offered, so the write minimum is the read minimum (admin): an
    unoffered method gets 403 below admin and 405 from admin up.
    """

    serializer_class = WebhookDeliverySerializer
    min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN}

    def get_queryset(self):
        return (
            WebhookDelivery.objects.filter(endpoint__organization=self.organization)
            .select_related("endpoint")
            .order_by("-id")
        )
