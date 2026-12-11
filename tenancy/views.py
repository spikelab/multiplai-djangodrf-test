from rest_framework import mixins, status
from rest_framework.response import Response

from tenancy import locking, services
from tenancy.models import Membership
from tenancy.roles import Role
from tenancy.serializers import (
    MembershipCreateSerializer,
    MembershipSerializer,
    MembershipUpdateSerializer,
    OrganizationSerializer,
)
from tenancy.viewsets import PatchUpdateMixin, TenantGenericViewSet

ORGANIZATION_LOCKED = "The organization is being changed by another request. Try again."


class OrganizationViewSet(PatchUpdateMixin, mixins.RetrieveModelMixin, TenantGenericViewSet):
    """Settings of the organization named in the URL."""

    serializer_class = OrganizationSerializer
    min_roles = {"partial_update": Role.OWNER}

    def get_object(self):
        return self.organization

    def perform_update(self, serializer) -> None:
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            serializer.instance = services.update_settings(
                organization=self.organization,
                actor=self.request.user,
                data=serializer.validated_data,
            )


class MembershipViewSet(
    PatchUpdateMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    TenantGenericViewSet,
):
    """Memberships of the organization: every member reads, admins and owners add and change
    roles, and anyone may leave."""

    serializer_class = MembershipSerializer
    min_roles = {"create": Role.ADMIN, "partial_update": Role.ADMIN, "destroy": Role.VIEWER}

    def get_queryset(self):
        return (
            Membership.objects.filter(organization=self.organization)
            .select_related("user")
            .order_by("id")
        )

    def create(self, request, *args, **kwargs):
        payload = MembershipCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            membership = services.create_membership(
                organization=self.organization,
                actor=request.user,
                username=payload.validated_data["username"],
                role=payload.validated_data["role"],
            )
        return Response(MembershipSerializer(membership).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        membership = self.get_object()
        payload = MembershipUpdateSerializer(data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            membership = services.update_membership(
                membership=membership, actor=request.user, data=payload.validated_data
            )
        return Response(MembershipSerializer(membership).data)

    def perform_destroy(self, instance) -> None:
        with locking.api_lock_conflict(ORGANIZATION_LOCKED):
            services.delete_membership(membership=instance, actor=self.request.user)
