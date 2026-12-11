from rest_framework import serializers

from tenancy.models import Organization


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ("name", "slug", "payment_terms_days")
        read_only_fields = ("slug",)
