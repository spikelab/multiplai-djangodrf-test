import django_filters

from payments.models import Payment


class PaymentFilter(django_filters.FilterSet):
    # By stored id: a foreign or unknown invoice gives an empty page, not a 400.
    invoice = django_filters.NumberFilter(field_name="invoice_id")

    class Meta:
        model = Payment
        fields = ("invoice",)
