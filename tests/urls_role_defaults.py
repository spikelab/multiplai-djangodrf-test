"""A test-only URLconf with a tenant viewset that declares no minimum roles."""

from django.urls import path
from rest_framework.response import Response

from tenancy.viewsets import TenantGenericViewSet


class RoleDefaultsViewSet(TenantGenericViewSet):
    def list(self, request, *args, **kwargs):
        return Response({"ok": True})

    def create(self, request, *args, **kwargs):
        return Response({}, status=201)


urlpatterns = [
    path(
        "api/orgs/<slug:org_slug>/role-defaults/",
        RoleDefaultsViewSet.as_view({"get": "list", "post": "create"}),
        name="role-defaults",
    ),
]
