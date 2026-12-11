"""Unscoped operator admin for customers. Edits made here write no audit row."""

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from customers.models import Customer
from customers.services import EMAIL_CLASH, email_taken


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ("organization", "name", "email", "archived_at")

    def clean_email(self) -> str:
        """Refuse a clash with the API's check and message.

        On the change page `organization` is read-only, so Django skips the unique constraint
        that names it and a clash would otherwise reach the database as a 500.
        """
        email = self.cleaned_data["email"]
        organization_id = self._organization_id()
        if organization_id is not None and email_taken(
            organization_id=organization_id, email=email, exclude_pk=self.instance.pk
        ):
            raise ValidationError(EMAIL_CLASH)
        return email

    def _organization_id(self) -> int | None:
        if self.instance.pk is not None:
            return self.instance.organization_id
        organization = self.cleaned_data.get("organization")
        return organization.pk if organization is not None else None


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    form = CustomerForm
    fields = ("organization", "name", "email", "archived_at")
    list_display = ("name", "email", "organization", "archived_at")
    list_select_related = ("organization",)

    def get_readonly_fields(self, request, obj=None):
        # A customer never moves to another organization once added.
        if obj is not None:
            return ("organization",)
        return ()
