import re

import django_filters

from audit.models import AuditLog

MAX_OBJECT_ID = 2**63 - 1


class AuditLogFilter(django_filters.FilterSet):
    """Filters on the stored columns only; the record a value names is never looked up."""

    object_type = django_filters.CharFilter(field_name="object_type")
    # A CharFilter, not a NumberFilter: a value that cannot be a stored id matches nothing
    # instead of getting a 400.
    object_id = django_filters.CharFilter(method="filter_object_id")

    class Meta:
        model = AuditLog
        fields = ("object_type", "object_id")

    def filter_object_id(self, queryset, name, value):
        if not re.fullmatch(r"[0-9]+", value) or int(value) > MAX_OBJECT_ID:
            return queryset.none()
        return queryset.filter(object_id=int(value))
