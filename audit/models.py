from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT)
    # Null when the change was made by a management command rather than a user.
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    action = models.CharField(max_length=64)
    object_type = models.CharField(max_length=64)
    object_id = models.PositiveBigIntegerField()
    from_state = models.CharField(max_length=64, null=True)  # noqa: DJ001
    to_state = models.CharField(max_length=64, null=True)  # noqa: DJ001
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(
                fields=["organization", "object_type", "object_id"], name="audit_org_object_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.action} {self.object_type}:{self.object_id}"
