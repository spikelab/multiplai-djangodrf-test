"""Guarded writes of the invoicing app.

Each service takes SQLite's write lock first, then re-checks the caller and re-reads what it
checks, all inside one transaction (see `tenancy.locking`).
"""

from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import NotFound, ValidationError

from customers.models import Customer
from invoicing.builders import build_invoice
from invoicing.messages import CUSTOMER_ARCHIVED, DRAFT_ONLY, INVALID_PK
from invoicing.models import Invoice, InvoiceStatus
from tenancy import hooks, locking
from tenancy.exceptions import Conflict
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


def _lock_draft(invoice: Invoice, actor) -> Invoice:
    fresh = lock_invoice(
        invoice.pk,
        not_found=NotFound(),
        actor=actor,
        organization_id=invoice.organization_id,
        min_role=Role.MEMBER,
    )
    if fresh.status != InvoiceStatus.DRAFT:
        raise Conflict(DRAFT_ONLY)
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
        fresh = _lock_draft(invoice, actor)
        changed = []
        customer = data.get("customer")
        # Sending back the current customer does not set it, so it is not checked.
        if customer is not None and customer.pk != fresh.customer_id:
            fresh.customer = _invoiceable_customer(
                customer.pk, organization_id=fresh.organization_id
            )
            changed.append("customer")
        if "discount_percent" in data:
            fresh.discount_percent = data["discount_percent"]
            changed.append("discount_percent")
        if changed:
            fresh.save(update_fields=[*changed, "updated_at"])
    return fresh


def delete_draft(*, invoice: Invoice, actor) -> None:
    """Delete a draft; its lines go with it."""
    hooks.before_transaction("invoicing.delete_draft", invoice_id=invoice.pk)
    with transaction.atomic():
        _lock_draft(invoice, actor).delete()
