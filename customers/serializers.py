from rest_framework import serializers

from customers.models import Customer


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ("id", "name", "email", "archived_at")
        read_only_fields = ("id", "archived_at")


class CustomerImportSerializer(serializers.Serializer):
    # Kept exactly as sent: trimming would shift the line numbers that errors name.
    csv = serializers.CharField(trim_whitespace=False)
