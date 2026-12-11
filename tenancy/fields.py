from rest_framework import serializers


class TenantPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """A related id looked up only among the request organization's rows, so a foreign id gets
    the same `Invalid pk` error as an unknown one."""

    def get_queryset(self):
        return super().get_queryset().filter(organization=self.context["organization"])
