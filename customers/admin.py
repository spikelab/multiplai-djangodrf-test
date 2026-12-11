"""Unscoped operator admin for customers. Edits made here write no audit row."""

from django.contrib import admin

from customers.models import Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    fields = ("organization", "name", "email", "archived_at")
    list_display = ("name", "email", "organization", "archived_at")
    list_select_related = ("organization",)

    def get_readonly_fields(self, request, obj=None):
        # A customer never moves to another organization once added.
        if obj is not None:
            return ("organization",)
        return ()
