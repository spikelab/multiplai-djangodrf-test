"""Guarded writes of the payments app, serialized on the invoice's row (see
`invoicing.services.lock_invoice`)."""

from datetime import datetime

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from audit import services as audit_services
from invoicing.messages import (
    AMOUNT_EXCEEDS_DUE,
    CREDIT_NOTE_STATUS,
    INVALID_PK,
    PAYMENT_CURRENCY_MISMATCH,
    PAYMENT_STATUS,
    REFUND_EXCEEDS_PAYMENT,
)
from invoicing.models import Invoice, InvoiceStatus
from invoicing.services import lock_invoice, settle_if_due
from payments.models import CreditNote, Payment, Refund
from payments.serializers import (
    CreditNoteReadSerializer,
    PaymentReadSerializer,
    RefundReadSerializer,
)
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
    _check_within_due(invoice, amount=amount)


def _check_within_due(invoice: Invoice, *, amount: int) -> None:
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


def _check_refundable(payment: Payment, *, amount: int) -> None:
    """Refuse a refund that would take the payment's refunds past its amount."""
    refunded = Refund.objects.filter(payment=payment).aggregate(total=Sum("amount"))["total"] or 0
    remaining = payment.amount - refunded
    if amount > remaining:
        raise ValidationError({"amount": [REFUND_EXCEEDS_PAYMENT.format(remaining=remaining)]})


def record_refund(*, payment: Payment, amount: int, reason: str, actor) -> Refund:
    """Refund part of a payment, raising its invoice's `amount_refunded`.

    Allowed in any invoice status; the invoice's status, `amount_paid` and `amount_due` stay
    as they are. Only `payment.pk`, `payment.invoice_id` and `payment.organization_id` are
    trusted; the limit is checked on the fresh read taken after the invoice's write lock.
    """
    not_found = ValidationError({"payment": [INVALID_PK.format(pk=payment.pk)]})
    hooks.before_transaction("payments.record_refund", payment_id=payment.pk)
    with transaction.atomic():
        invoice = lock_invoice(
            payment.invoice_id,
            not_found=not_found,
            actor=actor,
            organization_id=payment.organization_id,
            min_role=Role.ADMIN,
        )
        fresh_payment = Payment.objects.select_for_update().filter(pk=payment.pk).first()
        if fresh_payment is None:
            raise not_found
        _check_refundable(fresh_payment, amount=amount)
        refund = Refund.objects.create(
            organization_id=fresh_payment.organization_id,
            payment=fresh_payment,
            amount=amount,
            reason=reason,
        )
        Invoice.objects.filter(pk=invoice.pk).update(amount_refunded=F("amount_refunded") + amount)
        audit_services.record_event(
            invoice.organization,
            actor,
            "refund.created",
            refund,
            None,
            None,
            RefundReadSerializer(refund).data,
        )
    return refund


def _check_creditable(invoice: Invoice, *, amount: int) -> None:
    """Refuse the credit note on the invoice's fresh read: status, then amount."""
    if invoice.status != InvoiceStatus.OPEN:
        raise ValidationError({"invoice": [CREDIT_NOTE_STATUS]})
    _check_within_due(invoice, amount=amount)


def issue_credit_note(*, invoice: Invoice, amount: int, reason: str, actor) -> CreditNote:
    """Credit part of an open invoice's balance, settling it when cleared.

    Only `invoice.pk` and `invoice.organization_id` are trusted; every check runs on the fresh
    read taken after the invoice's write lock.
    """
    hooks.before_transaction("payments.issue_credit_note", invoice_id=invoice.pk)
    with transaction.atomic():
        fresh = lock_invoice(
            invoice.pk,
            not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}),
            actor=actor,
            organization_id=invoice.organization_id,
            min_role=Role.ADMIN,
        )
        _check_creditable(fresh, amount=amount)
        credit_note = CreditNote.objects.create(
            organization_id=fresh.organization_id,
            invoice=fresh,
            amount=amount,
            reason=reason,
        )
        Invoice.objects.filter(pk=fresh.pk).update(amount_credited=F("amount_credited") + amount)
        fresh.refresh_from_db()
        audit_services.record_event(
            fresh.organization,
            actor,
            "credit_note.created",
            credit_note,
            None,
            None,
            CreditNoteReadSerializer(credit_note).data,
        )
        settle_if_due(fresh, actor=actor)
    return credit_note
