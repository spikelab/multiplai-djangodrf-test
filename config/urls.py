from django.contrib import admin
from django.urls import include, path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import SimpleRouter

from audit.views import AuditLogViewSet
from catalog.views import PriceViewSet, ProductViewSet
from config.views import health, price_limits, version
from customers.views import CustomerViewSet
from invoicing.views import InvoiceViewSet, LineItemViewSet
from payments.views import CreditNoteViewSet, PaymentViewSet, RefundViewSet
from subscriptions.views import SubscriptionViewSet
from tenancy.views import MembershipViewSet, OrganizationViewSet
from webhooks.views import WebhookDeliveryViewSet, WebhookEndpointViewSet

tenant_router = SimpleRouter()
tenant_router.register("memberships", MembershipViewSet, basename="memberships")
tenant_router.register("customers", CustomerViewSet, basename="customers")
tenant_router.register("products", ProductViewSet, basename="products")
tenant_router.register("prices", PriceViewSet, basename="prices")
tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")
tenant_router.register("invoices", InvoiceViewSet, basename="invoices")
tenant_router.register("invoice-lines", LineItemViewSet, basename="invoice-lines")
tenant_router.register("payments", PaymentViewSet, basename="payments")
tenant_router.register("refunds", RefundViewSet, basename="refunds")
tenant_router.register("credit-notes", CreditNoteViewSet, basename="credit-notes")
tenant_router.register("subscriptions", SubscriptionViewSet, basename="subscriptions")
tenant_router.register("webhook-endpoints", WebhookEndpointViewSet, basename="webhook-endpoints")
tenant_router.register("webhook-deliveries", WebhookDeliveryViewSet, basename="webhook-deliveries")

organization_settings = OrganizationViewSet.as_view({"get": "retrieve", "patch": "partial_update"})

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/version/", version, name="version"),
    path("api/price-limits/", price_limits, name="price-limits"),
    path("api/auth/token/", obtain_auth_token, name="auth-token"),
    # Before the router include: both share the api/orgs/<slug>/ prefix.
    path("api/orgs/<slug:org_slug>/", organization_settings, name="org-settings"),
    path("api/orgs/<slug:org_slug>/", include(tenant_router.urls)),
]
