import django_filters

from invoicing.models import Invoice, InvoiceStatus


class InvoiceFilter(django_filters.FilterSet):
    status = django_filters.ChoiceFilter(choices=InvoiceStatus.choices)
    # By stored id: a foreign or unknown customer gives an empty page, not a 400.
    customer = django_filters.NumberFilter(field_name="customer_id")
    # Dates widen to whole days in the current time zone (UTC): `issued_at_after` from
    # 00:00:00, `issued_at_before` through 23:59:59.999999.
    issued_at = django_filters.DateFromToRangeFilter(field_name="issued_at")

    class Meta:
        model = Invoice
        fields = ("status", "customer", "issued_at")
