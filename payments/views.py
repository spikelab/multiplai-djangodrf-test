from rest_framework import mixins

from invoicing.messages import INVOICE_LOCKED
from invoicing.views import ReadFormMixin
from payments import services
from payments.filters import PaymentFilter
from payments.models import Payment, Refund
from payments.serializers import (
    PaymentCreateSerializer,
    PaymentReadSerializer,
    RefundCreateSerializer,
    RefundReadSerializer,
)
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import TenantGenericViewSet


class PaymentViewSet(
    ReadFormMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    TenantGenericViewSet,
):
    """Payments of the organization: every member reads; members and above record them.
    Payments are immutable, so no update or delete is offered."""

    read_serializer_class = PaymentReadSerializer
    write_serializer_classes = {"create": PaymentCreateSerializer}
    filterset_class = PaymentFilter
    min_roles = {"create": Role.MEMBER}

    def get_queryset(self):
        return Payment.objects.filter(organization=self.organization).order_by("id")

    def perform_create(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.record_payment(
                invoice=data["invoice"],
                amount=data["amount"],
                method=data["method"],
                currency=data.get("currency"),
                received_at=data.get("received_at"),
                actor=self.request.user,
                require_role=Role.MEMBER,
            )


class RefundViewSet(
    ReadFormMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    TenantGenericViewSet,
):
    """Refunds of the organization: every member reads; admins and above record them.
    Refunds are immutable, so no update or delete is offered."""

    read_serializer_class = RefundReadSerializer
    write_serializer_classes = {"create": RefundCreateSerializer}
    min_roles = {"create": Role.ADMIN}

    def get_queryset(self):
        return Refund.objects.filter(organization=self.organization).order_by("id")

    def perform_create(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.record_refund(
                payment=data["payment"],
                amount=data["amount"],
                reason=data["reason"],
                actor=self.request.user,
            )
