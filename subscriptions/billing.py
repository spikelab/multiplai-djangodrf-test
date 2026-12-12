"""`run_billing`: renew due subscriptions one guarded period at a time.

Each period runs in its own transaction, which takes the subscription's write lock and then
decides everything from a fresh read, so a run that waited for the lock acts on the state the
other writer committed. A locked database, or an invoice that already exists for the period,
skips the period; any other error rolls back only the current period and ends the run.
"""

import enum
from dataclasses import dataclass, field
from datetime import datetime

from django.db import IntegrityError, OperationalError, transaction

from catalog.models import Price
from invoicing import services as invoicing_services
from invoicing.models import Invoice, InvoiceStatus
from subscriptions import messages, services
from subscriptions.models import Subscription, SubscriptionStatus
from subscriptions.periods import MONTHS_PER_INTERVAL, period_end
from tenancy import hooks, locking


class OutcomeKind(enum.Enum):
    BILLED = "billed"
    ADVANCED = "advanced"
    CANCELED = "canceled"
    SKIPPED_ALREADY_BILLED = "skipped_already_billed"
    NOT_ACTIVE = "not_active"
    NOT_DUE = "not_due"
    REFUSED = "refused"


@dataclass(frozen=True)
class PeriodOutcome:
    kind: OutcomeKind
    current_period_end: datetime | None = None
    reason: str | None = None


@dataclass
class Summary:
    billed_ids: set[int] = field(default_factory=set)
    invoices_created: int = 0
    canceled: int = 0
    skipped: int = 0

    def line(self) -> str:
        return (
            f"run_billing: subscriptions_billed={len(self.billed_ids)} "
            f"invoices_created={self.invoices_created} "
            f"subscriptions_canceled={self.canceled} periods_skipped={self.skipped}"
        )


ACCEPTED_INVOICE_STATUSES = (InvoiceStatus.OPEN, InvoiceStatus.PAID, InvoiceStatus.UNCOLLECTIBLE)


def _end_of_period_from(subscription: Subscription, start: datetime) -> datetime:
    price = subscription.price
    return period_end(
        start,
        interval=price.interval,
        interval_count=price.interval_count,
        anchor_day=subscription.billing_anchor_day,
    )


def _has_valid_interval(price: Price) -> bool:
    """Whether the price is recurring with an interval the period rules can compute."""
    return (
        price.type == "recurring"
        and price.interval in MONTHS_PER_INTERVAL
        and (price.interval_count or 0) >= 1
    )


def refusal_reason(subscription: Subscription) -> str | None:
    """Why the subscription's rows cannot be billed, or `None`; the first failing check wins.

    Only code that writes the rows directly (such as the shell) can make one of these fail.
    """
    price = subscription.price
    if not _has_valid_interval(price):
        return messages.REASON_BAD_INTERVAL.format(price_id=price.pk)
    organization_id = subscription.organization_id
    if (
        price.organization_id != organization_id
        or subscription.customer.organization_id != organization_id
    ):
        return messages.REASON_OTHER_ORG
    if not 1 <= subscription.billing_anchor_day <= 31:
        return messages.REASON_ANCHOR_RANGE.format(day=subscription.billing_anchor_day)
    end = subscription.current_period_end
    if end != _end_of_period_from(subscription, subscription.current_period_start):
        return messages.REASON_PERIOD_MISMATCH.format(end=end.isoformat())
    return None


def accepted_period_invoice(invoice: Invoice, subscription: Subscription) -> bool:
    """Whether an invoice made outside the run can stand as the subscription's period invoice.

    A draft can still be deleted and a void invoice bills nothing, so neither is accepted.
    """
    return (
        invoice.organization_id == subscription.organization_id
        and invoice.customer_id == subscription.customer_id
        and invoice.currency == subscription.price.currency
        and invoice.status in ACCEPTED_INVOICE_STATUSES
    )


def _lock_and_read(subscription_id: int) -> Subscription:
    """Take the subscription's write lock, then re-read it.

    `select_for_update` is not used: it takes no lock on SQLite, the `UPDATE` does.
    """
    locking.lock_row(Subscription, subscription_id)
    return Subscription.objects.select_related("organization", "customer", "price__product").get(
        pk=subscription_id
    )


def _already_at_or_past(fresh: Subscription, period_start: datetime) -> bool:
    """Whether another writer has moved the subscription to or past the period at `period_start`.

    A period that does not end after it starts is no such evidence: it comes from a direct
    write, and is left to the refusal checks rather than taken as billed.
    """
    return fresh.current_period_end > fresh.current_period_start >= period_start


def _cancel_at_period_end(fresh: Subscription) -> PeriodOutcome:
    fresh.status = SubscriptionStatus.CANCELED
    services.save_fields(fresh, ["status"])
    services.record_subscription_event(
        fresh, None, "subscription.canceled", SubscriptionStatus.ACTIVE, SubscriptionStatus.CANCELED
    )
    return PeriodOutcome(OutcomeKind.CANCELED)


def _cancel_or_refuse(fresh: Subscription) -> PeriodOutcome | None:
    """Cancel a subscription scheduled to cancel, or refuse one whose rows fail a check.

    Returns `None` when the period can go ahead. No period is billed on a cancel, so the
    refusal checks do not apply to it.
    """
    if fresh.cancel_at_period_end:
        return _cancel_at_period_end(fresh)
    reason = refusal_reason(fresh)
    if reason is not None:
        return PeriodOutcome(OutcomeKind.REFUSED, reason=reason)
    return None


def _bill_period(fresh: Subscription) -> PeriodOutcome:
    """Invoice the period starting at the current period's end, then advance to it."""
    start = fresh.current_period_end
    end = _end_of_period_from(fresh, start)
    invoice = services.build_period_invoice(subscription=fresh, period_start=start, period_end=end)
    invoicing_services.finalize_invoice(invoice, actor=None, issued_at=start)
    _advance(fresh, start, end)
    return PeriodOutcome(OutcomeKind.BILLED, current_period_end=end)


def _advance(fresh: Subscription, start: datetime, end: datetime) -> None:
    """Move the subscription to the period `[start, end)` and record the renewal."""
    old_start = fresh.current_period_start
    fresh.current_period_start, fresh.current_period_end = start, end
    services.save_fields(fresh, ["current_period_start", "current_period_end"])
    services.record_subscription_event(
        fresh, None, "subscription.renewed", old_start.isoformat(), start.isoformat()
    )


def _take_period_invoice(fresh: Subscription, period_start: datetime) -> PeriodOutcome:
    """Advance to the period starting at `period_start` over its existing invoice, if usable."""
    invoice = Invoice.objects.filter(subscription_id=fresh.pk, period_start=period_start).first()
    if invoice is None:
        # Deleted since the conflict: continuing from the re-read period bills it.
        return PeriodOutcome(OutcomeKind.ADVANCED, current_period_end=fresh.current_period_end)
    if not accepted_period_invoice(invoice, fresh):
        return PeriodOutcome(
            OutcomeKind.REFUSED,
            reason=messages.REASON_INVOICE_UNUSABLE.format(
                invoice_id=invoice.pk, period_start=period_start.isoformat()
            ),
        )
    end = _end_of_period_from(fresh, period_start)
    _advance(fresh, period_start, end)
    return PeriodOutcome(OutcomeKind.ADVANCED, current_period_end=end)


def bill_next_period(
    *, subscription_id: int, now: datetime, expected_start: datetime
) -> PeriodOutcome:
    """Bill or cancel the period starting at `expected_start`, in one transaction."""
    with transaction.atomic():
        fresh = _lock_and_read(subscription_id)
        if fresh.status != SubscriptionStatus.ACTIVE:
            return PeriodOutcome(OutcomeKind.NOT_ACTIVE)
        if _already_at_or_past(fresh, expected_start):
            return PeriodOutcome(
                OutcomeKind.SKIPPED_ALREADY_BILLED, current_period_end=fresh.current_period_end
            )
        if fresh.current_period_end > now:
            return PeriodOutcome(OutcomeKind.NOT_DUE)
        stopped = _cancel_or_refuse(fresh)
        if stopped is not None:
            return stopped
        return _bill_period(fresh)


def resolve_conflict(
    *, subscription_id: int, period_start: datetime, now: datetime
) -> PeriodOutcome:
    """Settle a period whose invoice insert hit the (subscription, period_start) constraint.

    Runs in a new transaction after the period's rolled back; the first matching case decides.
    `now` is not checked here: the run's next period re-checks whether the subscription is due.
    """
    with transaction.atomic():
        fresh = _lock_and_read(subscription_id)
        if fresh.status != SubscriptionStatus.ACTIVE:
            return PeriodOutcome(OutcomeKind.NOT_ACTIVE)
        if _already_at_or_past(fresh, period_start):
            return PeriodOutcome(OutcomeKind.ADVANCED, current_period_end=fresh.current_period_end)
        stopped = _cancel_or_refuse(fresh)
        if stopped is not None:
            return stopped
        return _take_period_invoice(fresh, period_start)


def _count(summary: Summary, subscription_id: int, outcome: PeriodOutcome, stderr) -> bool:
    """Add the outcome to the summary; returns whether the subscription has more to bill."""
    match outcome.kind:
        case OutcomeKind.BILLED:
            summary.invoices_created += 1
            summary.billed_ids.add(subscription_id)
            return True
        case OutcomeKind.ADVANCED:
            # The uniqueness conflict that led here was already counted as a skip.
            return True
        case OutcomeKind.SKIPPED_ALREADY_BILLED:
            summary.skipped += 1
            return True
        case OutcomeKind.CANCELED:
            summary.canceled += 1
        case OutcomeKind.REFUSED:
            stderr.write(
                messages.NOT_BILLED.format(id=subscription_id, reason=outcome.reason) + "\n"
            )
    return False


def _period_outcome(
    summary: Summary, subscription_id: int, expected: datetime, *, now: datetime
) -> PeriodOutcome | None:
    """Bill the period starting at `expected`, settling a uniqueness conflict if one occurs.

    Returns `None` when the database was locked: the period is then counted as skipped once,
    and a later run bills it.
    """
    try:
        return bill_next_period(subscription_id=subscription_id, now=now, expected_start=expected)
    except IntegrityError:
        if not Invoice.objects.filter(
            subscription_id=subscription_id, period_start=expected
        ).exists():
            raise
    except OperationalError as exc:
        if not locking.is_database_locked(exc):
            raise
        summary.skipped += 1
        return None
    # Counted here once, whatever the re-read decides.
    summary.skipped += 1
    hooks.before_transaction("subscriptions.billing_conflict", subscription_id=subscription_id)
    try:
        return resolve_conflict(subscription_id=subscription_id, period_start=expected, now=now)
    except OperationalError as exc:
        if not locking.is_database_locked(exc):
            raise
        return None


def _bill_subscription(
    summary: Summary, subscription_id: int, expected: datetime, *, now: datetime, stderr
) -> None:
    """Bill the subscription's due periods one transaction at a time until it stops."""
    while True:
        hooks.before_transaction("subscriptions.billing_period", subscription_id=subscription_id)
        outcome = _period_outcome(summary, subscription_id, expected, now=now)
        if outcome is None or not _count(summary, subscription_id, outcome, stderr):
            return
        expected = outcome.current_period_end


def run(*, now: datetime, stdout, stderr) -> Summary:
    """Bill every subscription that is due at `now`, catching up missed periods."""
    summary = Summary()
    due = list(
        Subscription.objects.filter(status=SubscriptionStatus.ACTIVE, current_period_end__lte=now)
        .order_by("id")
        .values_list("id", "current_period_end")
    )
    for subscription_id, current_period_end in due:
        _bill_subscription(summary, subscription_id, current_period_end, now=now, stderr=stderr)
    return summary
