import re

import django_filters

from audit.models import AuditLog

MAX_OBJECT_ID = 2**63 - 1
# Leading zeros, then at most as many digits as MAX_OBJECT_ID has: int() never sees an
# unbounded string, which Python refuses past 4300 digits.
OBJECT_ID_PATTERN = re.compile(rf"0*([0-9]{{1,{len(str(MAX_OBJECT_ID))}}})")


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
        match = OBJECT_ID_PATTERN.fullmatch(value)
        if match is None or int(match[1]) > MAX_OBJECT_ID:
            return queryset.none()
        return queryset.filter(object_id=int(match[1]))
