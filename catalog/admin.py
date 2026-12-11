"""Unscoped operator admin for products and prices.

A price is as immutable here as through the API: after creation only `active` can be set to
false, and it can never be deleted. Edits made here write no audit row.
"""

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from catalog.models import Price, Product
from catalog.serializers import MAX_INTERVAL_COUNT
from catalog.validation import PRICE_IMMUTABLE, normalize_currency, validate_price_fields

# DRF's IntegerField message, so admin and API refuse a non-integer alike.
INTEGER_INVALID = "A valid integer is required."


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    fields = ("organization", "name", "active")
    list_display = ("name", "organization", "active")
    list_select_related = ("organization",)

    def get_readonly_fields(self, request, obj=None):
        # A product never moves to another organization once added.
        if obj is not None:
            return ("organization",)
        return ()


class PriceAddForm(forms.ModelForm):
    # No max_length: a four-letter code must reach clean_currency for the API's message.
    currency = forms.CharField()
    # No min_value, as in the API serializer: validate_price_fields gives the message for < 1.
    interval_count = forms.IntegerField(
        required=False,
        max_value=MAX_INTERVAL_COUNT,
        error_messages={"invalid": INTEGER_INVALID},
    )

    class Meta:
        model = Price
        fields = (
            "organization",
            "product",
            "currency",
            "unit_amount",
            "type",
            "interval",
            "interval_count",
            "active",
        )
        error_messages = {"unit_amount": {"invalid": INTEGER_INVALID}}

    def clean_currency(self) -> str:
        return normalize_currency(self.cleaned_data["currency"])

    def clean(self):
        cleaned = super().clean()
        if {"type", "interval", "interval_count"} <= cleaned.keys():
            try:
                validate_price_fields(
                    cleaned["type"], cleaned["interval"], cleaned["interval_count"]
                )
            except ValidationError as exc:
                self.add_error(None, exc)
        organization, product = cleaned.get("organization"), cleaned.get("product")
        if organization and product and product.organization_id != organization.id:
            # The API's message for a product outside the price's organization.
            self.add_error("product", f'Invalid pk "{product.pk}" - object does not exist.')
        return cleaned


class PriceChangeForm(forms.ModelForm):
    class Meta:
        model = Price
        fields = ("active",)

    def clean(self):
        cleaned = super().clean()
        # self.instance still holds the stored values: the form applies them after clean().
        if not self.instance.active and cleaned.get("active"):
            raise ValidationError(PRICE_IMMUTABLE)
        return cleaned


@admin.register(Price)
class PriceAdmin(admin.ModelAdmin):
    list_display = ("product", "currency", "unit_amount", "type", "active", "organization")
    list_select_related = ("product", "organization")

    def get_form(self, request, obj=None, change=False, **kwargs):
        kwargs["form"] = PriceAddForm if obj is None else PriceChangeForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None:
            return tuple(name for name in PriceAddForm.Meta.fields if name != "active")
        return ()

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions
