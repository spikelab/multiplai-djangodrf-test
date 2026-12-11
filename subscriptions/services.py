"""Guarded subscription writes. Each takes the write lock, then checks a fresh read."""

from datetime import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from audit import services as audit_services
from catalog.models import Price
from customers.models import Customer
from invoicing import builders
from invoicing import services as invoicing_services
from invoicing.models import Invoice
from subscriptions.messages import (
    ALREADY_CANCELED,
    ALREADY_SCHEDULED,
    CUSTOMER_ARCHIVED,
    INVALID_PK,
    PRICE_INACTIVE,
    PRICE_MISMATCH,
    PRICE_NOT_RECURRING,
    PRODUCT_INACTIVE,
)
from subscriptions.models import Subscription, SubscriptionStatus
from subscriptions.periods import period_end
from subscriptions.serializers import SubscriptionSerializer
from tenancy import hooks, locking
from tenancy.exceptions import Conflict
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role


def check_subscribable_price(price: Price) -> None:
    """Refuse a price a subscription cannot be put on; the first failing rule decides."""
    if not price.active:
        raise ValidationError({"price": [PRICE_INACTIVE]})
    if not price.product.active:
        raise ValidationError({"price": [PRODUCT_INACTIVE]})
    if price.type != "recurring":
        raise ValidationError({"price": [PRICE_NOT_RECURRING]})


def save_fields(subscription: Subscription, fields: list[str]) -> None:
    """Write only `fields` (and `updated_at`), so a period advanced elsewhere is never
    overwritten. The single subscription write seam."""
    subscription.save(update_fields=[*fields, "updated_at"])


def record_subscription_event(
    subscription: Subscription, actor, action: str, from_state: str | None, to_state: str
) -> None:
    """Audit a subscription change, with its read form at this moment as `data`."""
    audit_services.record_event(
        subscription.organization,
        actor,
        action,
        subscription,
        from_state,
        to_state,
        SubscriptionSerializer(subscription).data,
    )


def build_period_invoice(
    *, subscription: Subscription, period_start: datetime, period_end: datetime
) -> Invoice:
    """Insert the draft invoice for one period: one line at the subscription's price, totals
    computed."""
    price = subscription.price
    invoice = builders.build_invoice(
        organization=subscription.organization,
        customer=subscription.customer,
        currency=price.currency,
        discount_percent=Decimal("0"),
        subscription=subscription,
        period_start=period_start,
        period_end=period_end,
    )
    builders.build_line(
        invoice=invoice,
        description=f"{price.product.name} ({period_start:%Y-%m-%d} – {period_end:%Y-%m-%d})",
        quantity=1,
        unit_amount=price.unit_amount,
        tax_rate=Decimal("0"),
        price=price,
    )
    builders.recalculate_totals(invoice)
    return invoice


def _fresh_customer(customer_id: int, *, organization_id: int) -> Customer:
    customer = Customer.objects.filter(pk=customer_id, organization_id=organization_id).first()
    if customer is None:
        raise ValidationError({"customer": [INVALID_PK.format(pk=customer_id)]})
    return customer


def _fresh_price(price_id: int, *, organization_id: int) -> Price:
    price = (
        Price.objects.select_related("product")
        .filter(pk=price_id, organization_id=organization_id)
        .first()
    )
    if price is None:
        raise ValidationError({"price": [INVALID_PK.format(pk=price_id)]})
    return price


def _checked_create_inputs(
    customer_id: int, price_id: int, *, organization_id: int
) -> tuple[Customer, Price]:
    """Re-read the customer and price and run the create refusals in the spec's table order:
    both existence checks first, then the archived customer, then the price rules."""
    customer = _fresh_customer(customer_id, organization_id=organization_id)
    price = _fresh_price(price_id, organization_id=organization_id)
    if customer.archived_at is not None:
        raise ValidationError({"customer": [CUSTOMER_ARCHIVED]})
    check_subscribable_price(price)
    return customer, price


def create_subscription(
    *, organization: Organization, customer_id: int, price_id: int, actor
) -> Subscription:
    """Subscribe the customer to the price from now, with the first period's invoice finalized
    in the same transaction. The organization's row is the write lock."""
    hooks.before_transaction(
        "subscriptions.create_subscription",
        organization_id=organization.pk,
        customer_id=customer_id,
        price_id=price_id,
    )
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)
        customer, price = _checked_create_inputs(
            customer_id, price_id, organization_id=organization.pk
        )

        start = timezone.now()
        anchor = start.day
        end = period_end(
            start, interval=price.interval, interval_count=price.interval_count, anchor_day=anchor
        )
        subscription = Subscription.objects.create(
            organization=organization,
            customer=customer,
            price=price,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=start,
            current_period_end=end,
            billing_anchor_day=anchor,
        )
        invoice = build_period_invoice(
            subscription=subscription, period_start=start, period_end=end
        )
        invoicing_services.finalize_invoice(invoice, actor=actor, issued_at=start)
        record_subscription_event(
            subscription, actor, "subscription.created", None, SubscriptionStatus.ACTIVE
        )
        return subscription


def _lock_subscription(subscription: Subscription, *, actor, require_role: str | None) -> None:
    """Take the write lock on the subscription's row, then re-check the caller against a fresh
    membership read. Uses only the instance's pk and organization; `None` skips the re-check."""
    locking.lock_row(Subscription, subscription.pk)
    if require_role is not None:
        recheck_caller(
            organization_id=subscription.organization_id, user=actor, min_role=require_role
        )


def _billing_cycle(price: Price) -> tuple[str, str | None, int | None]:
    """What a price change must keep: the currency and the period length."""
    return (price.currency, price.interval, price.interval_count)


def change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription:
    """Move the subscription onto another price from its next billed period. Sending no price
    or the current price is a no-op. The subscription's row is the write lock."""
    hooks.before_transaction("subscriptions.change_price", subscription_id=subscription.pk)
    with transaction.atomic():
        _lock_subscription(subscription, actor=actor, require_role=Role.ADMIN)
        fresh = Subscription.objects.select_related("price").get(pk=subscription.pk)
        if price_id is None:
            return fresh
        # The tenant pk check comes before the canceled 409, so an unknown or foreign id
        # always gets 400.
        new = _fresh_price(price_id, organization_id=fresh.organization_id)
        if new.pk == fresh.price_id:
            return fresh
        if fresh.status == SubscriptionStatus.CANCELED:
            raise Conflict(ALREADY_CANCELED)
        check_subscribable_price(new)
        if _billing_cycle(new) != _billing_cycle(fresh.price):
            raise ValidationError({"price": [PRICE_MISMATCH]})

        old_price_id = fresh.price_id
        fresh.price = new
        save_fields(fresh, ["price"])
        record_subscription_event(
            fresh, actor, "subscription.price_changed", str(old_price_id), str(new.pk)
        )
        return fresh


def cancel_subscription(
    *, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = Role.ADMIN
) -> Subscription:
    """Schedule the cancel for the period end, or cancel at once. Reads only the instance's pk
    and organization, so a stale instance is safe; never writes the period fields or invoices.
    With `require_role=None` the caller is not re-checked."""
    hooks.before_transaction("subscriptions.cancel_subscription", subscription_id=subscription.pk)
    with transaction.atomic():
        _lock_subscription(subscription, actor=actor, require_role=require_role)
        fresh = Subscription.objects.select_related("organization").get(pk=subscription.pk)
        if fresh.status == SubscriptionStatus.CANCELED:
            raise Conflict(ALREADY_CANCELED)
        if at_period_end and fresh.cancel_at_period_end:
            raise Conflict(ALREADY_SCHEDULED)

        if at_period_end:
            fresh.cancel_at_period_end = True
            save_fields(fresh, ["cancel_at_period_end"])
            action, to_state = "subscription.cancel_scheduled", SubscriptionStatus.ACTIVE
        else:
            fresh.status = SubscriptionStatus.CANCELED
            save_fields(fresh, ["status"])
            action, to_state = "subscription.canceled", SubscriptionStatus.CANCELED
        record_subscription_event(fresh, actor, action, SubscriptionStatus.ACTIVE, to_state)
        return fresh
