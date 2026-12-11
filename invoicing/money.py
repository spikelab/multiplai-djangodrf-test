"""Line amounts in integer minor units, computed with `Decimal` and rounded half up."""

from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple


class LineAmounts(NamedTuple):
    subtotal: int
    discount: int
    tax: int
    total: int


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def compute_line(
    *, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal
) -> LineAmounts:
    """The line's amounts; the invoice's discount applies first, then the line's tax."""
    subtotal = quantity * unit_amount
    discount = round_half_up(Decimal(subtotal) * discount_percent / 100)
    tax = round_half_up(Decimal(subtotal - discount) * tax_rate / 100)
    return LineAmounts(subtotal, discount, tax, subtotal - discount + tax)
