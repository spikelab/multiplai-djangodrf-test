from decimal import Decimal

from rest_framework import mixins, status
from rest_framework.response import Response

from invoicing import services
from invoicing.messages import INVOICE_LOCKED
from invoicing.models import Invoice, LineItem
from invoicing.serializers import (
    InvoiceCreateSerializer,
    InvoiceReadSerializer,
    InvoiceUpdateSerializer,
    LineItemCreateSerializer,
    LineItemReadSerializer,
    LineItemUpdateSerializer,
)
from tenancy import locking
from tenancy.roles import Role
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet


class InvoiceViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Invoices of the organization: every member reads; members and above create drafts and
    edit or delete them. Writes validate with a write serializer and answer in the read form."""

    min_roles = {"create": Role.MEMBER, "partial_update": Role.MEMBER, "destroy": Role.MEMBER}

    def get_queryset(self):
        return (
            Invoice.objects.filter(organization=self.organization)
            .prefetch_related("lines")
            .order_by("-id")
        )

    def get_serializer_class(self):
        if self.action == "create":
            return InvoiceCreateSerializer
        if self.action == "partial_update":
            return InvoiceUpdateSerializer
        return InvoiceReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            invoice = services.create_invoice(
                organization=self.organization,
                customer=data["customer"],
                currency=data["currency"],
                discount_percent=data.get("discount_percent", Decimal("0")),
                actor=request.user,
            )
        return Response(self._read(invoice), status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(self._read(serializer.instance))

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.update_draft(
                invoice=serializer.instance,
                data=serializer.validated_data,
                actor=self.request.user,
            )

    def perform_destroy(self, instance) -> None:
        with locking.api_lock_conflict(INVOICE_LOCKED):
            services.delete_draft(invoice=instance, actor=self.request.user)

    def _read(self, invoice: Invoice) -> dict:
        return InvoiceReadSerializer(invoice, context=self.get_serializer_context()).data


class LineItemViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Lines of the organization's invoices: every member reads; members and above add, edit
    and remove lines of drafts. Writes answer in the read form."""

    min_roles = {"create": Role.MEMBER, "partial_update": Role.MEMBER, "destroy": Role.MEMBER}

    def get_queryset(self):
        return LineItem.objects.filter(invoice__organization=self.organization).order_by("id")

    def get_serializer_class(self):
        if self.action == "create":
            return LineItemCreateSerializer
        if self.action == "partial_update":
            return LineItemUpdateSerializer
        return LineItemReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            line = services.add_line(invoice=data["invoice"], data=data, actor=request.user)
        return Response(self._read(line), status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(self._read(serializer.instance))

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.update_line(
                line=serializer.instance,
                data=serializer.validated_data,
                actor=self.request.user,
            )

    def perform_destroy(self, instance) -> None:
        with locking.api_lock_conflict(INVOICE_LOCKED):
            services.delete_line(line=instance, actor=self.request.user)

    def _read(self, line: LineItem) -> dict:
        return LineItemReadSerializer(line, context=self.get_serializer_context()).data
