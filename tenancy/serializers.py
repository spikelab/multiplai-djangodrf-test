from rest_framework import serializers

from tenancy.models import Membership, Organization
from tenancy.roles import Role


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ("name", "slug", "payment_terms_days")
        read_only_fields = ("slug",)


class MembershipSerializer(serializers.ModelSerializer):
    """Read form of a membership; also the `data` of its audit rows."""

    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = Membership
        fields = ("id", "username", "role")


class MembershipCreateSerializer(serializers.Serializer):
    """Shape of a membership create. The user is looked up by the service, under the lock."""

    username = serializers.CharField()
    role = serializers.ChoiceField(choices=Role.choices)
