"""Unchecked record builders. Callers run them under their own lock and checks."""

from decimal import Decimal

from customers.models import Customer
from invoicing.models import Invoice
from tenancy.models import Organization


def build_invoice(
    *,
    organization: Organization,
    customer: Customer,
    currency: str,
    discount_percent: Decimal = Decimal("0"),
    **fields,
) -> Invoice:
    """Insert a draft with no checks; `fields` carries any other column, such as the period."""
    return Invoice.objects.create(
        organization=organization,
        customer=customer,
        currency=currency,
        discount_percent=discount_percent,
        **fields,
    )
