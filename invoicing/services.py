"""Guarded writes of the invoicing app.

Each service takes SQLite's write lock first, then re-checks the caller and re-reads what it
checks, all inside one transaction (see `tenancy.locking`).
"""

from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from audit import services as audit_services
from catalog.models import Price
from customers.models import Customer
from invoicing.builders import build_invoice, build_line, recalculate_totals
from invoicing.exceptions import InvoiceStateConflict
from invoicing.messages import (
    CUSTOMER_ARCHIVED,
    DRAFT_ONLY,
    INVALID_PK,
    NO_LINES,
    PRICE_CURRENCY_MISMATCH,
    PRICE_INACTIVE,
    TRANSITION_REFUSED,
)
from invoicing.models import Invoice, InvoiceSequence, InvoiceStatus, LineItem
from invoicing.serializers import InvoiceReadSerializer
from tenancy import hooks, locking
from tenancy.exceptions import BadRequest, Conflict
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role


def lock_invoice(
    invoice_id: int,
    *,
    not_found: Exception,
    actor=None,
    organization_id: int | None = None,
    min_role: str | None = None,
) -> Invoice:
    """Lock the invoice's row, re-check the caller when `min_role` is given, and return the
    fresh read, raising `not_found` when the invoice is gone. Call inside `atomic()`."""
    locking.lock_row(Invoice, invoice_id)
    if min_role is not None:
        recheck_caller(organization_id=organization_id, user=actor, min_role=min_role)
    fresh = Invoice.objects.select_for_update().filter(pk=invoice_id).first()
    if fresh is None:
        raise not_found
    return fresh


def _require_draft(invoice: Invoice) -> None:
    if invoice.status != InvoiceStatus.DRAFT:
        raise Conflict(DRAFT_ONLY)


def _lock_draft(invoice: Invoice, actor, *, not_found: Exception) -> Invoice:
    """`lock_invoice` for a member's draft change; the fresh invoice must be a draft."""
    fresh = lock_invoice(
        invoice.pk,
        not_found=not_found,
        actor=actor,
        organization_id=invoice.organization_id,
        min_role=Role.MEMBER,
    )
    _require_draft(fresh)
    return fresh


def _invoiceable_customer(customer_id: int, *, organization_id: int) -> Customer:
    """The customer's fresh read, refused when it is gone or archived."""
    customer = (
        Customer.objects.select_for_update()
        .filter(pk=customer_id, organization_id=organization_id)
        .first()
    )
    if customer is None:
        raise ValidationError({"customer": [INVALID_PK.format(pk=customer_id)]})
    if customer.archived_at is not None:
        raise ValidationError({"customer": [CUSTOMER_ARCHIVED]})
    return customer


def create_invoice(
    *,
    organization: Organization,
    customer: Customer,
    currency: str,
    discount_percent: Decimal,
    actor,
) -> Invoice:
    """Create a draft for the customer, locking the customer's row."""
    hooks.before_transaction(
        "invoicing.create_invoice", organization_id=organization.pk, customer_id=customer.pk
    )
    with transaction.atomic():
        locking.lock_row(Customer, customer.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.MEMBER)
        fresh_customer = _invoiceable_customer(customer.pk, organization_id=organization.pk)
        return build_invoice(
            organization=organization,
            customer=fresh_customer,
            currency=currency,
            discount_percent=discount_percent,
        )


def update_draft(*, invoice: Invoice, data: dict, actor) -> Invoice:
    """Change a draft's `customer` and `discount_percent`; other keys in `data` are ignored."""
    hooks.before_transaction("invoicing.update_draft", invoice_id=invoice.pk)
    with transaction.atomic():
        fresh = _lock_draft(invoice, actor, not_found=NotFound())
        changed = []
        customer = data.get("customer")
        # Sending back the current customer does not set it, so it is not checked.
        if customer is not None and customer.pk != fresh.customer_id:
            fresh.customer = _invoiceable_customer(
                customer.pk, organization_id=fresh.organization_id
            )
            changed.append("customer")
        discount_percent = data.get("discount_percent")
        if discount_percent is not None and discount_percent != fresh.discount_percent:
            fresh.discount_percent = discount_percent
            changed.append("discount_percent")
        if changed:
            fresh.save(update_fields=[*changed, "updated_at"])
        if "discount_percent" in changed:
            recalculate_totals(fresh)
    return fresh


def delete_draft(*, invoice: Invoice, actor) -> None:
    """Delete a draft; its lines go with it."""
    hooks.before_transaction("invoicing.delete_draft", invoice_id=invoice.pk)
    with transaction.atomic():
        _lock_draft(invoice, actor, not_found=NotFound()).delete()


def _linkable_price(price_id: int, *, invoice: Invoice) -> Price:
    """The price's fresh read, refused when it is gone, inactive, or in another currency."""
    price = (
        Price.objects.select_for_update()
        .filter(pk=price_id, organization_id=invoice.organization_id)
        .first()
    )
    if price is None:
        raise ValidationError({"price": [INVALID_PK.format(pk=price_id)]})
    if not price.active:
        raise ValidationError({"price": [PRICE_INACTIVE]})
    if price.currency != invoice.currency:
        raise ValidationError(
            {"price": [PRICE_CURRENCY_MISMATCH.format(currency=invoice.currency)]}
        )
    return price


def add_line(*, invoice: Invoice, data: dict, actor) -> LineItem:
    """Add a line to a draft, locking the draft's row. A linked price supplies `unit_amount`;
    `data["unit_amount"]` is used only when no price is linked."""
    hooks.before_transaction("invoicing.add_line", invoice_id=invoice.pk)
    with transaction.atomic():
        fresh = _lock_draft(
            invoice,
            actor,
            not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}),
        )
        price = data.get("price")
        unit_amount = data.get("unit_amount")
        if price is not None:
            price = _linkable_price(price.pk, invoice=fresh)
            unit_amount = price.unit_amount
        line = build_line(
            invoice=fresh,
            description=data["description"],
            quantity=data["quantity"],
            unit_amount=unit_amount,
            tax_rate=data.get("tax_rate", Decimal("0")),
            price=price,
        )
        recalculate_totals(fresh)
    return line


def _lock_draft_line(line: LineItem, *, organization_id: int, actor) -> tuple[Invoice, LineItem]:
    """Lock the line's invoice row, then return the fresh invoice and line; the invoice must
    still be a draft."""
    invoice = lock_invoice(
        line.invoice_id,
        not_found=NotFound(),
        actor=actor,
        organization_id=organization_id,
        min_role=Role.MEMBER,
    )
    fresh_line = (
        LineItem.objects.select_for_update().filter(pk=line.pk, invoice_id=invoice.pk).first()
    )
    if fresh_line is None:
        raise NotFound()
    _require_draft(invoice)
    return invoice, fresh_line


def _apply_price_and_unit_amount(line: LineItem, data: dict, *, invoice: Invoice) -> None:
    """Apply `price` and `unit_amount` from a line PATCH to the fresh line.

    Sending the line's current price counts as not sending `price`, so it is not re-checked.
    While a price is linked, its `unit_amount` wins over any value sent.
    """
    price = data.get("price")
    sets_price = "price" in data and (price.pk if price else None) != line.price_id
    if sets_price and price is not None:
        line.price = _linkable_price(price.pk, invoice=invoice)
        line.unit_amount = line.price.unit_amount
        return
    if sets_price:
        line.price = None
    if line.price_id is None and "unit_amount" in data:
        line.unit_amount = data["unit_amount"]


def update_line(*, line: LineItem, data: dict, actor) -> LineItem:
    """Edit a draft's line; an `invoice` in `data` is ignored, so a line never moves."""
    # Read before the hook point, which may delete the invoice.
    organization_id = line.invoice.organization_id
    hooks.before_transaction("invoicing.update_line", line_id=line.pk)
    with transaction.atomic():
        invoice, fresh_line = _lock_draft_line(line, organization_id=organization_id, actor=actor)
        for field in ("description", "quantity", "tax_rate"):
            if field in data:
                setattr(fresh_line, field, data[field])
        _apply_price_and_unit_amount(fresh_line, data, invoice=invoice)
        fresh_line.save(
            update_fields=["description", "quantity", "unit_amount", "price", "tax_rate"]
        )
        recalculate_totals(invoice)
        # recalculate_totals saved the amounts on its own copy of the line.
        fresh_line.refresh_from_db()
    return fresh_line


def delete_line(*, line: LineItem, actor) -> None:
    """Remove a line from a draft and recompute the draft's totals."""
    organization_id = line.invoice.organization_id
    hooks.before_transaction("invoicing.delete_line", line_id=line.pk)
    with transaction.atomic():
        invoice, fresh_line = _lock_draft_line(line, organization_id=organization_id, actor=actor)
        fresh_line.delete()
        recalculate_totals(invoice)


def _record_invoice_event(
    invoice: Invoice, actor, action: str, from_state: str, to_state: str
) -> None:
    """Audit a status change, with the invoice's read form at this moment as `data`."""
    audit_services.record_event(
        invoice.organization,
        actor,
        action,
        invoice,
        from_state,
        to_state,
        InvoiceReadSerializer(invoice).data,
    )


def _require_status(invoice: Invoice, *, action: str, allowed: tuple[InvoiceStatus, ...]) -> None:
    """Refuse `action` with a 409 unless the invoice's fresh status is in `allowed`."""
    if invoice.status not in allowed:
        raise InvoiceStateConflict(TRANSITION_REFUSED.format(action=action, status=invoice.status))


def settle_if_due(invoice: Invoice, *, actor) -> Invoice:
    """Mark a cleared open or uncollectible invoice paid; otherwise change nothing.

    The one place an invoice becomes paid. Call inside the caller's transaction, on its fresh
    read of the invoice.
    """
    settleable = invoice.status in (InvoiceStatus.OPEN, InvoiceStatus.UNCOLLECTIBLE)
    if invoice.amount_due != 0 or not settleable:
        return invoice
    prior_status = invoice.status
    invoice.status = InvoiceStatus.PAID
    invoice.save(update_fields=["status", "updated_at"])
    _record_invoice_event(invoice, actor, "invoice.paid", prior_status, InvoiceStatus.PAID)
    return invoice


# Issued numbers are `INV-` and the six-digit sequence number, starting at `INV-000001`.
NUMBER_PREFIX = "INV-"


def bump_sequence(organization_id: int) -> int:
    """Add 1 to the organization's sequence row and return the new `last_number`."""
    sequence = InvoiceSequence.objects.filter(organization_id=organization_id)
    sequence.update(last_number=F("last_number") + 1)
    return sequence.values_list("last_number", flat=True).get()


def _ensure_sequence(organization_id: int) -> None:
    """Create the organization's sequence row when missing, continuing from the highest number
    its invoices already use, so no number is issued twice."""
    if InvoiceSequence.objects.select_for_update().filter(organization_id=organization_id).first():
        return
    used = Invoice.objects.filter(
        organization_id=organization_id, number__isnull=False
    ).values_list("number", flat=True)
    InvoiceSequence.objects.create(
        organization_id=organization_id,
        last_number=max((int(number[len(NUMBER_PREFIX) :]) for number in used), default=0),
    )


def _issue(invoice: Invoice, *, issued_at: datetime | None) -> None:
    """Give the draft its organization's next number and its dates, and save it as open.

    The due date uses the organization's current payment terms, read fresh here.
    """
    organization_id = invoice.organization_id
    _ensure_sequence(organization_id)
    sequence_number = bump_sequence(organization_id)
    organization = Organization.objects.get(pk=organization_id)
    invoice.organization = organization
    invoice.number = f"{NUMBER_PREFIX}{sequence_number:06d}"
    invoice.issued_at = issued_at or timezone.now()
    invoice.due_at = invoice.issued_at + timedelta(days=organization.payment_terms_days)
    invoice.status = InvoiceStatus.OPEN
    invoice.save(update_fields=["number", "issued_at", "due_at", "status", "updated_at"])


def finalize_invoice(
    invoice: Invoice,
    *,
    actor,
    issued_at: datetime | None = None,
    require_role: str | None = None,
) -> Invoice:
    """Number, date and open a draft, paying it at once when nothing is due.

    Only `invoice.pk` is trusted; every check runs on the fresh read. The caller is re-checked
    only when `require_role` is given. A locked database surfaces as the raw `OperationalError`.
    """
    hooks.before_transaction("invoicing.finalize_invoice", invoice_id=invoice.pk)
    with transaction.atomic():
        fresh = lock_invoice(
            invoice.pk,
            not_found=NotFound(),
            actor=actor,
            organization_id=invoice.organization_id,
            min_role=require_role,
        )
        _require_status(fresh, action="finalize", allowed=(InvoiceStatus.DRAFT,))
        if not fresh.lines.exists():
            raise BadRequest(NO_LINES)
        _issue(fresh, issued_at=issued_at)
        _record_invoice_event(
            fresh, actor, "invoice.finalized", InvoiceStatus.DRAFT, InvoiceStatus.OPEN
        )
        return settle_if_due(fresh, actor=actor)


def _change_status(
    invoice: Invoice,
    *,
    actor,
    action: str,
    allowed_from: tuple[InvoiceStatus, ...],
    to_status: InvoiceStatus,
    event: str,
) -> Invoice:
    """Move an invoice to `to_status` as an admin, refused unless its fresh status is in
    `allowed_from`. Payments and credit notes stay as recorded."""
    with transaction.atomic():
        fresh = lock_invoice(
            invoice.pk,
            not_found=NotFound(),
            actor=actor,
            organization_id=invoice.organization_id,
            min_role=Role.ADMIN,
        )
        _require_status(fresh, action=action, allowed=allowed_from)
        prior_status = fresh.status
        fresh.status = to_status
        fresh.save(update_fields=["status", "updated_at"])
        _record_invoice_event(fresh, actor, event, prior_status, to_status)
        return fresh


def void_invoice(*, invoice: Invoice, actor) -> Invoice:
    """Void an open or uncollectible invoice; its number is never issued again."""
    hooks.before_transaction("invoicing.void_invoice", invoice_id=invoice.pk)
    return _change_status(
        invoice,
        actor=actor,
        action="void",
        allowed_from=(InvoiceStatus.OPEN, InvoiceStatus.UNCOLLECTIBLE),
        to_status=InvoiceStatus.VOID,
        event="invoice.voided",
    )


def mark_uncollectible(*, invoice: Invoice, actor) -> Invoice:
    """Write off an open invoice; a later payment can still settle it."""
    hooks.before_transaction("invoicing.mark_uncollectible", invoice_id=invoice.pk)
    return _change_status(
        invoice,
        actor=actor,
        action="mark uncollectible",
        allowed_from=(InvoiceStatus.OPEN,),
        to_status=InvoiceStatus.UNCOLLECTIBLE,
        event="invoice.marked_uncollectible",
    )
