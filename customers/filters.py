import django_filters

from customers.models import Customer


class CustomerFilter(django_filters.FilterSet):
    email = django_filters.CharFilter(field_name="email", lookup_expr="iexact")
    archived = django_filters.BooleanFilter(method="filter_archived")

    class Meta:
        model = Customer
        fields = ("email", "archived")

    def filter_archived(self, queryset, name, value):
        return queryset.filter(archived_at__isnull=not value)
