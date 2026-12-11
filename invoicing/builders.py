"""Unchecked record builders. Callers run them under their own lock and checks."""

from decimal import Decimal

from catalog.models import Price
from customers.models import Customer
from invoicing.models import Invoice, LineItem
from invoicing.money import LineAmounts, compute_line
from tenancy.models import Organization

AMOUNT_FIELDS = list(LineAmounts._fields)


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


def _line_amounts(line: LineItem, invoice: Invoice) -> LineAmounts:
    return compute_line(
        quantity=line.quantity,
        unit_amount=line.unit_amount,
        discount_percent=invoice.discount_percent,
        tax_rate=line.tax_rate,
    )


def build_line(
    *,
    invoice: Invoice,
    description: str,
    quantity: int,
    unit_amount: int,
    tax_rate: Decimal = Decimal("0"),
    price: Price | None = None,
) -> LineItem:
    """Insert a line with its amounts; a linked price is not checked for being active."""
    line = LineItem(
        invoice=invoice,
        description=description,
        quantity=quantity,
        unit_amount=unit_amount,
        tax_rate=tax_rate,
        price=price,
    )
    line.subtotal, line.discount, line.tax, line.total = _line_amounts(line, invoice)
    line.save()
    return line


def recalculate_totals(invoice: Invoice) -> None:
    """Recompute every line's amounts with the invoice's discount, then set the invoice's
    amounts to the sums of its lines' amounts."""
    # A fresh query, so a prefetched `lines` cache on the instance is never summed.
    lines = list(LineItem.objects.filter(invoice=invoice).order_by("id"))
    for line in lines:
        line.subtotal, line.discount, line.tax, line.total = _line_amounts(line, invoice)
        line.save(update_fields=AMOUNT_FIELDS)
    for field in AMOUNT_FIELDS:
        setattr(invoice, field, sum(getattr(line, field) for line in lines))
    invoice.save(update_fields=[*AMOUNT_FIELDS, "updated_at"])
