"""Guarded writes of the payments app, serialized on the invoice's row (see
`invoicing.services.lock_invoice`)."""

from datetime import datetime

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from audit import services as audit_services
from invoicing.messages import (
    AMOUNT_EXCEEDS_DUE,
    INVALID_PK,
    PAYMENT_CURRENCY_MISMATCH,
    PAYMENT_STATUS,
)
from invoicing.models import Invoice, InvoiceStatus
from invoicing.services import lock_invoice, settle_if_due
from payments.models import Payment
from payments.serializers import PaymentReadSerializer
from tenancy import hooks
from tenancy.roles import Role

_PAYABLE_STATUSES = (InvoiceStatus.OPEN, InvoiceStatus.UNCOLLECTIBLE)


def _check_payable(invoice: Invoice, *, amount: int, currency: str) -> None:
    """Refuse the payment on the invoice's fresh read: status, then currency, then amount.

    `currency` is the payment's upper-case currency.
    """
    if invoice.status not in _PAYABLE_STATUSES:
        raise ValidationError({"invoice": [PAYMENT_STATUS]})
    if currency != invoice.currency.upper():
        raise ValidationError(
            {"currency": [PAYMENT_CURRENCY_MISMATCH.format(currency=invoice.currency)]}
        )
    amount_due = invoice.amount_due
    if amount > amount_due:
        raise ValidationError({"amount": [AMOUNT_EXCEEDS_DUE.format(amount_due=amount_due)]})


def record_payment(
    *,
    invoice: Invoice,
    amount: int,
    method: str,
    currency: str | None = None,
    received_at: datetime | None = None,
    actor,
    require_role: str | None = Role.MEMBER,
) -> Payment:
    """Record a payment on an open or uncollectible invoice, settling it when cleared.

    Only `invoice.pk` and `invoice.organization_id` are trusted; every check runs on the fresh
    read taken after the invoice's write lock.
    """
    hooks.before_transaction("payments.record_payment", invoice_id=invoice.pk)
    with transaction.atomic():
        fresh = lock_invoice(
            invoice.pk,
            not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}),
            actor=actor,
            organization_id=invoice.organization_id,
            min_role=require_role,
        )
        currency = (currency or fresh.currency).upper()
        _check_payable(fresh, amount=amount, currency=currency)
        payment = Payment.objects.create(
            organization_id=fresh.organization_id,
            invoice=fresh,
            amount=amount,
            currency=currency,
            method=method,
            received_at=received_at or timezone.now(),
        )
        Invoice.objects.filter(pk=fresh.pk).update(amount_paid=F("amount_paid") + amount)
        fresh.refresh_from_db()
        audit_services.record_event(
            fresh.organization,
            actor,
            "payment.created",
            payment,
            None,
            None,
            PaymentReadSerializer(payment).data,
        )
        settle_if_due(fresh, actor=actor)
    return payment
