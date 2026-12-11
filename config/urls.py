from django.contrib import admin
from django.urls import include, path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import SimpleRouter

from config.views import health
from tenancy.views import OrganizationViewSet

tenant_router = SimpleRouter()

organization_settings = OrganizationViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update"}
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/auth/token/", obtain_auth_token, name="auth-token"),
    # Before the router include: both share the api/orgs/<slug>/ prefix.
    path("api/orgs/<slug:org_slug>/", organization_settings, name="org-settings"),
    path("api/orgs/<slug:org_slug>/", include(tenant_router.urls)),
]
