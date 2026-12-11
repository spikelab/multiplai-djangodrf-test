"""View-only operator admin for invoicing records.

Invoices and money records are created and changed only through the API and services, so admin
can show them but never add, change or delete them. The one exception is a draft invoice, which
can be deleted from its own delete page as a guarded change: the write lock is taken first and
the status is checked on the fresh read (see `tenancy.locking`).
"""

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.db import OperationalError, transaction
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse

from invoicing.messages import INVOICE_LOCKED
from invoicing.models import Invoice, InvoiceSequence, InvoiceStatus, LineItem
from invoicing.services import lock_invoice
from tenancy import hooks, locking

DELETE_LOCKED_TEMPLATE = "admin/invoicing/invoice/delete_locked.html"


class ViewOnlyAdmin(admin.ModelAdmin):
    """Changelist and read-only change page only; no add, change, delete or bulk delete."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions


class _InvoiceGone(Exception):
    """The invoice was deleted between the delete page's read and the fresh read."""


@admin.register(Invoice)
class InvoiceAdmin(ViewOnlyAdmin):
    list_display = ("__str__", "organization", "customer", "status", "currency", "total")
    list_filter = ("status",)
    list_select_related = ("organization", "customer")

    def has_delete_permission(self, request, obj=None):
        # Bypass ViewOnlyAdmin's blanket refusal but keep Django's `delete_invoice` model check.
        return (
            super(ViewOnlyAdmin, self).has_delete_permission(request, obj)
            and obj is not None
            and obj.status == InvoiceStatus.DRAFT
        )

    def get_deleted_objects(self, objs, request):
        deleted_objects, model_count, perms_needed, protected = super().get_deleted_objects(
            objs, request
        )
        # A line cannot be deleted on its own, but it goes with its draft.
        perms_needed.discard(str(LineItem._meta.verbose_name))
        return deleted_objects, model_count, perms_needed, protected

    def delete_view(self, request, object_id, extra_context=None):
        # Django's own POST path reads the object inside its transaction before any statement we
        # could run first, so the confirmed delete is handled here; GET keeps Django's page.
        if request.method != "POST":
            return super().delete_view(request, object_id, extra_context)
        return self._delete_draft(request, object_id)

    def _delete_draft(self, request, object_id):
        opts = self.opts
        obj = self.get_object(request, unquote(object_id))
        if obj is None:
            return self._get_obj_does_not_exist_redirect(request, opts, object_id)
        if not self.has_delete_permission(request, obj):
            raise PermissionDenied

        hooks.before_transaction("invoicing.admin_delete", invoice_id=obj.pk)
        try:
            with transaction.atomic():
                fresh = lock_invoice(obj.pk, not_found=_InvoiceGone())
                if not self.has_delete_permission(request, fresh):
                    raise PermissionDenied
                # Django's own delete view refuses when dependents are protected or need perms.
                _, _, perms_needed, protected = self.get_deleted_objects([fresh], request)
                if perms_needed or protected:
                    raise PermissionDenied
                self.log_deletions(request, [fresh])
                fresh.delete()
        except _InvoiceGone:
            return self._get_obj_does_not_exist_redirect(request, opts, object_id)
        except OperationalError as exc:
            if not locking.is_database_locked(exc):
                raise
            return self._delete_locked_response(request)

        self.message_user(request, f"The {opts.verbose_name} “{obj}” was deleted successfully.")
        return self._changelist_redirect()

    def _changelist_redirect(self):
        opts = self.opts
        return HttpResponseRedirect(
            reverse(
                f"admin:{opts.app_label}_{opts.model_name}_changelist",
                current_app=self.admin_site.name,
            )
        )

    def _delete_locked_response(self, request):
        context = {
            **self.admin_site.each_context(request),
            "title": "Cannot delete invoice",
            "subtitle": None,
            "opts": self.opts,
            "message": INVOICE_LOCKED,
        }
        return TemplateResponse(request, DELETE_LOCKED_TEMPLATE, context, status=409)


@admin.register(LineItem)
class LineItemAdmin(ViewOnlyAdmin):
    list_display = ("description", "invoice", "quantity", "unit_amount", "total")
    list_select_related = ("invoice",)


@admin.register(InvoiceSequence)
class InvoiceSequenceAdmin(ViewOnlyAdmin):
    list_display = ("organization", "last_number")
    list_select_related = ("organization",)
