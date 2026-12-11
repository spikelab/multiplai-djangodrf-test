"""The base every tenant viewset builds on: organization resolution and role minimums."""

from django.http import Http404
from rest_framework.exceptions import NotFound
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from tenancy.models import Membership, Organization
from tenancy.permissions import TenantRolePermission
from tenancy.roles import ROLE_RANK, Role

STANDARD_WRITE_ACTIONS = ("create", "update", "partial_update", "destroy")
READ_ACTIONS = ("list", "retrieve")


def _lowest(roles) -> str:
    return min(roles, key=ROLE_RANK.__getitem__)


class TenantViewSetMixin:
    """Resolves `self.organization` and `self.membership` from `org_slug` and maps actions to
    minimum roles. Actions missing from `min_roles` default to viewer for safe methods and to
    owner otherwise."""

    min_roles: dict[str, str] = {}
    organization: Organization | None = None
    membership: Membership | None = None

    def resolve_tenant(self) -> None:
        if self.membership is not None:
            return
        membership = (
            Membership.objects.select_related("organization")
            .filter(organization__slug=self.kwargs["org_slug"], user=self.request.user)
            .first()
        )
        if membership is None:
            # One answer for an unknown slug and a non-member, so neither leaks.
            raise NotFound()
        self.membership = membership
        self.organization = membership.organization

    def required_role(self) -> str:
        if self.action in self.min_roles:
            return self.min_roles[self.action]
        if self.action is None:
            # The route does not offer this method; DRF answers 405 once the check passes.
            return self.write_min_role()
        if self.request.method in SAFE_METHODS:
            return Role.VIEWER
        return Role.OWNER

    def write_min_role(self) -> str:
        """The lowest minimum over the unsafe actions this class offers, or, for a read-only
        viewset, over its reads."""
        unsafe = self._unsafe_actions()
        if unsafe:
            return _lowest(self.min_roles.get(a, Role.OWNER) for a in unsafe)
        reads = self._offered(READ_ACTIONS)
        return _lowest([self.min_roles.get(a, Role.VIEWER) for a in reads] or [Role.VIEWER])

    @classmethod
    def _offered(cls, actions) -> list[str]:
        return [a for a in actions if hasattr(cls, a)]

    @classmethod
    def _unsafe_actions(cls) -> list[str]:
        actions = cls._offered(STANDARD_WRITE_ACTIONS)
        for extra in cls.get_extra_actions():
            actions += [
                name for method, name in extra.mapping.items() if method.upper() not in SAFE_METHODS
            ]
        return actions

    def get_object(self):
        try:
            return super().get_object()
        except Http404:
            # DRF would pass on Django's "No <Model> matches the given query." message.
            raise NotFound() from None

    def get_serializer_context(self) -> dict:
        return {**super().get_serializer_context(), "organization": self.organization}


class TenantGenericViewSet(TenantViewSetMixin, GenericViewSet):
    permission_classes = [TenantRolePermission]


class PatchUpdateMixin:
    """Updates through PATCH only. No `update` is defined, so routers never offer PUT.

    The viewset's `perform_update` calls its service and sets `serializer.instance` to the
    saved object.
    """

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)
