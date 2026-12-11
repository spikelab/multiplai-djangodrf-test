"""The base viewset's role rules, checked on small viewset classes defined here."""

from types import SimpleNamespace

from rest_framework import mixins
from rest_framework.decorators import action

from tests.support import require


def _base():
    return require("tenancy.viewsets").TenantGenericViewSet


def _view(cls, action_name, method):
    view = cls()
    view.action = action_name
    view.request = SimpleNamespace(method=method)
    return view


def test_permission_class_is_the_tenant_role_permission():
    permissions = require("tenancy.permissions")

    assert _base().permission_classes == [permissions.TenantRolePermission]


def test_write_minimum_is_the_lowest_unsafe_minimum_with_owner_as_default():
    base = _base()

    class CreateAndDestroy(mixins.CreateModelMixin, mixins.DestroyModelMixin, base):
        min_roles = {"create": "member"}

    class Undeclared(mixins.UpdateModelMixin, base):
        min_roles = {}

    class WithUnsafeExtraAction(mixins.UpdateModelMixin, base):
        min_roles = {"partial_update": "admin", "update": "admin", "archive": "member"}

        @action(detail=True, methods=["post"])
        def archive(self, request, *args, **kwargs):
            raise NotImplementedError

    assert CreateAndDestroy().write_min_role() == "member"
    assert Undeclared().write_min_role() == "owner"
    assert WithUnsafeExtraAction().write_min_role() == "member"


def test_write_minimum_of_a_read_only_viewset_is_its_read_minimum():
    base = _base()

    class OpenReads(mixins.ListModelMixin, mixins.RetrieveModelMixin, base):
        min_roles = {}

    class AdminReads(mixins.ListModelMixin, mixins.RetrieveModelMixin, base):
        min_roles = {"list": "admin", "retrieve": "admin"}

        @action(detail=False, methods=["get"])
        def summary(self, request, *args, **kwargs):
            raise NotImplementedError

    assert OpenReads().write_min_role() == "viewer"
    assert AdminReads().write_min_role() == "admin"


def test_required_role_fallbacks():
    base = _base()

    class Customers(
        mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, base
    ):
        min_roles = {"create": "member", "list": "admin"}

    assert _view(Customers, "create", "POST").required_role() == "member"
    assert _view(Customers, "list", "GET").required_role() == "admin"
    assert _view(Customers, "retrieve", "GET").required_role() == "viewer"
    assert _view(Customers, "partial_update", "PATCH").required_role() == "owner"
    # A method the route does not offer leaves the action unset.
    assert _view(Customers, None, "DELETE").required_role() == "member"
