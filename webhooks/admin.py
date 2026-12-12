"""Unscoped operator admin for webhooks. Edits made here write no audit row.

Endpoints are held to the API's field rules for `url` and `event_types`, keep their
`organization` once added, and never show their signing secret. Deliveries are view-only, so
their state changes only through `record_attempt` and redeliver.
"""

from django import forms
from django.contrib import admin
from django.core.validators import URLValidator

from invoicing.admin import ViewOnlyAdmin
from webhooks.events import normalize_event_types
from webhooks.models import WebhookDelivery, WebhookEndpoint
from webhooks.services import generate_signing_secret

ENDPOINT_FIELDS = ("organization", "url", "event_types", "active")


class WebhookEndpointAdminForm(forms.ModelForm):
    # A plain CharField validates the raw string as DRF's URLField does; `forms.URLField` would
    # prefix a scheme to `example.com/hook` and accept it.
    url = forms.CharField(max_length=200, validators=[URLValidator()])
    # Not required, so `[]` and empty input reach `clean_event_types` and get the API's message.
    event_types = forms.JSONField(required=False)

    class Meta:
        model = WebhookEndpoint
        fields = ENDPOINT_FIELDS

    def clean_event_types(self) -> list[str]:
        return normalize_event_types(self.cleaned_data["event_types"])


@admin.register(WebhookEndpoint)
class WebhookEndpointAdmin(admin.ModelAdmin):
    form = WebhookEndpointAdminForm
    fields = ENDPOINT_FIELDS
    list_display = ("__str__", "organization", "url", "active", "created_at")
    list_select_related = ("organization",)

    def get_readonly_fields(self, request, obj=None):
        # An endpoint and its deliveries never move to another organization once added.
        if obj is not None:
            return ("organization",)
        return ()

    def save_model(self, request, obj, form, change):
        if not change:
            obj.signing_secret = generate_signing_secret()
        super().save_model(request, obj, form, change)


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(ViewOnlyAdmin):
    list_display = ("__str__", "endpoint", "event_type", "status", "attempts", "next_attempt_at")
    list_filter = ("status",)
    list_select_related = ("endpoint",)
