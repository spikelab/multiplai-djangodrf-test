"""Unscoped operator admin for organizations and memberships.

Every membership add, role change and delete made here is audited through the shared
recorders in `tenancy.services`. Admin is not held to the API's last-owner rule.
"""

from django import forms
from django.contrib import admin
from django.db import transaction

from tenancy.models import Membership, Organization
from tenancy.services import (
    audit_membership_created,
    audit_membership_deleted,
    audit_membership_updated,
)


def _initial_role_if_changed(form, membership: Membership) -> str | None:
    """Return the role the form started with, or None when the save leaves it unchanged."""
    old_role = form.initial["role"]
    return old_role if membership.role != old_role else None


class MembershipInlineForm(forms.ModelForm):
    class Meta:
        model = Membership
        fields = ("user", "role")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # Only the role of an existing membership can change.
            self.fields["user"].disabled = True


class MembershipInline(admin.TabularInline):
    model = Membership
    form = MembershipInlineForm
    extra = 1


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    fields = ("name", "slug", "payment_terms_days")
    inlines = [MembershipInline]
    list_display = ("name", "slug", "payment_terms_days")

    def save_formset(self, request, form, formset, change):
        # Runs inside the transaction admin opens for changeform_view POSTs.
        formset.save(commit=False)
        actor = request.user
        # Deletes first, as Django's own formset.save() does, so a re-added user cannot clash.
        for membership in formset.deleted_objects:
            # Validation copied the row's submitted values onto the instance; the audit
            # row must record the membership as stored.
            membership.refresh_from_db(fields=["role"])
            audit_membership_deleted(membership, actor)
        for row in formset.initial_forms:
            if row in formset.deleted_forms:
                continue
            membership = row.instance
            old_role = _initial_role_if_changed(row, membership)
            if old_role is not None:
                membership.save()
                audit_membership_updated(membership, actor, old_role=old_role)
        for membership in formset.new_objects:
            membership.save()
            audit_membership_created(membership, actor)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    fields = ("organization", "user", "role")
    list_display = ("organization", "user", "role")
    list_select_related = ("organization", "user")

    def get_readonly_fields(self, request, obj=None):
        if obj is not None:
            return ("organization", "user")
        return ()

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change:
            audit_membership_created(obj, request.user)
            return
        old_role = _initial_role_if_changed(form, obj)
        if old_role is not None:
            audit_membership_updated(obj, request.user, old_role=old_role)

    def delete_model(self, request, obj):
        # The recorder deletes the row itself, after capturing its id and read output.
        audit_membership_deleted(obj, request.user)

    def delete_queryset(self, request, queryset):
        # The delete_selected action is not wrapped in a transaction by admin.
        with transaction.atomic():
            for membership in queryset.select_related("organization", "user"):
                audit_membership_deleted(membership, request.user)
