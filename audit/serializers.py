from rest_framework import serializers

from audit.models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    actor = serializers.CharField(source="actor.username", default=None, read_only=True)

    class Meta:
        model = AuditLog
        fields = (
            "id",
            "actor",
            "action",
            "object_type",
            "object_id",
            "from_state",
            "to_state",
            "data",
            "created_at",
        )
        read_only_fields = fields
