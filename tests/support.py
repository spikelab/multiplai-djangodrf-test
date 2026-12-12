"""Helpers shared by the test modules."""

import importlib
from types import ModuleType


def require(module_name: str) -> ModuleType:
    """Import a module the build must provide, failing with an assertion when it is absent."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        missing = error.name or ""
        if missing != module_name and not module_name.startswith(missing + "."):
            raise
        raise AssertionError("Implement " + module_name) from None


INVOICE_AMOUNTS = ("subtotal", "discount", "tax", "total")


def assert_invoice_consistent(invoice) -> None:
    """The stored invoice totals equal the database sums of its lines, and every line's stored
    amounts equal `compute_line` for its quantity, unit amount, tax rate and the invoice's
    discount."""
    from django.db.models import Sum

    money = require("invoicing.money")
    assert callable(getattr(money, "compute_line", None)), "Implement invoicing.money.compute_line"
    fresh = type(invoice).objects.get(pk=invoice.pk)
    sums = fresh.lines.aggregate(**{name: Sum(name) for name in INVOICE_AMOUNTS})
    stored = {name: getattr(fresh, name) for name in INVOICE_AMOUNTS}
    assert stored == {name: sums[name] or 0 for name in INVOICE_AMOUNTS}, (stored, sums)
    for line in fresh.lines.all():
        expected = money.compute_line(
            quantity=line.quantity,
            unit_amount=line.unit_amount,
            discount_percent=fresh.discount_percent,
            tax_rate=line.tax_rate,
        )
        assert (line.subtotal, line.discount, line.tax, line.total) == tuple(expected), line.pk
    # Without the payments app no payment rows can exist, so nothing may have been paid.
    from django.apps import apps

    paid = fresh.payments.aggregate(s=Sum("amount"))["s"] if apps.is_installed("payments") else 0
    assert fresh.amount_paid == (paid or 0), (fresh.amount_paid, paid)
    # Before the Refund model exists no refund rows can exist, so nothing may have been refunded.
    try:
        refund_model = apps.get_model("payments", "Refund")
    except LookupError:
        refund_model = None
    refunded = (
        refund_model.objects.filter(payment__invoice=fresh).aggregate(s=Sum("amount"))["s"]
        if refund_model is not None
        else 0
    )
    assert fresh.amount_refunded == (refunded or 0), (fresh.amount_refunded, refunded)
    # Before the CreditNote model exists no credit note rows can exist, so nothing was credited.
    try:
        credit_note_model = apps.get_model("payments", "CreditNote")
    except LookupError:
        credit_note_model = None
    credited = (
        credit_note_model.objects.filter(invoice=fresh).aggregate(s=Sum("amount"))["s"]
        if credit_note_model is not None
        else 0
    )
    assert fresh.amount_credited == (credited or 0), (fresh.amount_credited, credited)
