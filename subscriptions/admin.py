"""View-only operator admin: subscriptions change only through the API and `run_billing`."""

from django.contrib import admin

from invoicing.admin import ViewOnlyAdmin
from subscriptions.models import Subscription


@admin.register(Subscription)
class SubscriptionAdmin(ViewOnlyAdmin):
    list_display = (
        "__str__", "organization", "customer", "price", "status", "current_period_end",
        "cancel_at_period_end",
    )  # fmt: skip
    list_select_related = ("organization", "customer", "price")
