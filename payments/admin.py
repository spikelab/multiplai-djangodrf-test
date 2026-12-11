"""View-only operator admin for money records; they are created only through the API."""

from django.contrib import admin

from invoicing.admin import ViewOnlyAdmin
from payments.models import CreditNote, Payment, Refund


@admin.register(Payment)
class PaymentAdmin(ViewOnlyAdmin):
    list_display = ("__str__", "organization", "invoice", "amount", "currency", "received_at")
    list_select_related = ("organization", "invoice")


@admin.register(Refund)
class RefundAdmin(ViewOnlyAdmin):
    list_display = ("__str__", "organization", "payment", "amount", "created_at")
    list_select_related = ("organization", "payment")


@admin.register(CreditNote)
class CreditNoteAdmin(ViewOnlyAdmin):
    list_display = ("__str__", "organization", "invoice", "amount", "created_at")
    list_select_related = ("organization", "invoice")
