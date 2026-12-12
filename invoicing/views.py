from decimal import Decimal

from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from invoicing import services
from invoicing.filters import InvoiceFilter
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


class ReadFormMixin:
    """Validates a create with the action's write serializer and answers in the read form.

    List it first, so its `create` wins over the DRF mixin's. `perform_create` calls the
    service and sets `serializer.instance` to the saved object.
    """

    read_serializer_class: type[serializers.Serializer]
    write_serializer_classes: dict[str, type[serializers.Serializer]] = {}

    def get_serializer_class(self):
        return self.write_serializer_classes.get(self.action, self.read_serializer_class)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(self._read(serializer.instance), status=status.HTTP_201_CREATED)

    def _read(self, instance) -> dict:
        return self.read_serializer_class(instance, context=self.get_serializer_context()).data


class ReadFormPatchMixin(ReadFormMixin):
    """`ReadFormMixin` that also answers a PATCH in the read form; `perform_update` calls the
    service and sets `serializer.instance` to the saved object. Kept apart so viewsets of
    immutable records offer no PATCH route."""

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(self._read(serializer.instance))


class InvoiceViewSet(
    ReadFormPatchMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Invoices of the organization: every member reads; members and above create drafts and
    edit or delete them; admins and above finalize, void and mark uncollectible."""

    read_serializer_class = InvoiceReadSerializer
    filterset_class = InvoiceFilter
    write_serializer_classes = {
        "create": InvoiceCreateSerializer,
        "partial_update": InvoiceUpdateSerializer,
    }
    min_roles = {
        "create": Role.MEMBER,
        "partial_update": Role.MEMBER,
        "destroy": Role.MEMBER,
        "finalize": Role.ADMIN,
        "void": Role.ADMIN,
        "mark_uncollectible": Role.ADMIN,
    }

    def get_queryset(self):
        return (
            Invoice.objects.filter(organization=self.organization)
            .prefetch_related("lines")
            .order_by("-id")
        )

    def perform_create(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.create_invoice(
                organization=self.organization,
                customer=data["customer"],
                currency=data["currency"],
                discount_percent=data.get("discount_percent", Decimal("0")),
                actor=self.request.user,
            )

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

    def _transition(self, change) -> Response:
        """Apply `change` (a service call) to the URL's invoice and answer with its read form."""
        invoice = self.get_object()
        with locking.api_lock_conflict(INVOICE_LOCKED):
            invoice = change(invoice)
        return Response(self._read(invoice))

    @action(detail=True, methods=["post"])
    def finalize(self, request, *args, **kwargs):
        return self._transition(
            lambda invoice: services.finalize_invoice(
                invoice, actor=request.user, require_role=Role.ADMIN
            )
        )

    @action(detail=True, methods=["post"])
    def void(self, request, *args, **kwargs):
        return self._transition(
            lambda invoice: services.void_invoice(invoice=invoice, actor=request.user)
        )

    @action(detail=True, methods=["post"], url_path="mark-uncollectible")
    def mark_uncollectible(self, request, *args, **kwargs):
        return self._transition(
            lambda invoice: services.mark_uncollectible(invoice=invoice, actor=request.user)
        )


class LineItemViewSet(
    ReadFormPatchMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    PatchUpdateMixin,
    TenantGenericViewSet,
):
    """Lines of the organization's invoices: every member reads; members and above add, edit
    and remove lines of drafts."""

    read_serializer_class = LineItemReadSerializer
    write_serializer_classes = {
        "create": LineItemCreateSerializer,
        "partial_update": LineItemUpdateSerializer,
    }
    min_roles = {"create": Role.MEMBER, "partial_update": Role.MEMBER, "destroy": Role.MEMBER}

    def get_queryset(self):
        return LineItem.objects.filter(invoice__organization=self.organization).order_by("id")

    def perform_create(self, serializer) -> None:
        data = serializer.validated_data
        with locking.api_lock_conflict(INVOICE_LOCKED):
            serializer.instance = services.add_line(
                invoice=data["invoice"], data=data, actor=self.request.user
            )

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
