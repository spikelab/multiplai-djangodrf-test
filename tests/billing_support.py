"""Compare a billing scenario with a reference run of the same data at the same `--now`.

Take the reference first, then build the scenario's fixture: the reference runs inside a
transaction it rolls back, so nothing it creates persists.
"""

from collections.abc import Callable
from io import StringIO
from typing import NamedTuple

from django.core.management import call_command
from django.db import transaction

from catalog.models import Price
from subscriptions.models import Subscription


class Fixture(NamedTuple):
    subscriptions: dict[str, Subscription]
    prices: dict[str, Price]


class _Rollback(Exception):
    """Raised to roll back the reference transaction; never escapes `reference_snapshot`."""


def _subscription_labels(fixture: Fixture) -> dict[int, str]:
    return {sub.pk: label for label, sub in fixture.subscriptions.items()}


def invoice_snapshot(fixture: Fixture, fields: tuple[str, ...]) -> set[tuple]:
    """`(label, *values)` for every invoice of the fixture's subscriptions.

    `fields` names invoice columns, or `line_<column>` for the invoice's single line;
    `line_price` gives the label of the line's price in `fixture.prices`.
    """
    from invoicing.models import Invoice

    labels = _subscription_labels(fixture)
    price_labels = {price.pk: label for label, price in fixture.prices.items()}
    rows = set()
    invoices = Invoice.objects.filter(subscription_id__in=labels).prefetch_related("lines")
    for invoice in invoices:
        lines = list(invoice.lines.all())
        values = []
        for name in fields:
            if name.startswith("line_"):
                assert len(lines) == 1, (invoice.pk, len(lines))
                line = lines[0]
                if name == "line_price":
                    values.append(price_labels.get(line.price_id, line.price_id))
                else:
                    values.append(getattr(line, name.removeprefix("line_")))
            else:
                values.append(getattr(invoice, name))
        rows.add((labels[invoice.subscription_id], *values))
    return rows


def subscription_snapshot(fixture: Fixture) -> set[tuple]:
    """`(label, status, current_period_start, current_period_end)` for each subscription."""
    labels = _subscription_labels(fixture)
    rows = Subscription.objects.filter(pk__in=labels).values_list(
        "pk", "status", "current_period_start", "current_period_end"
    )
    return {(labels[pk], *rest) for pk, *rest in rows}


def snapshot(fixture: Fixture, fields: tuple[str, ...]) -> set[tuple]:
    """The invoice snapshot together with the subscription snapshot."""
    return invoice_snapshot(fixture, fields) | subscription_snapshot(fixture)


def reference_snapshot(
    build: Callable[[], Fixture],
    now: str,
    fields: tuple[str, ...],
    *,
    before_run: Callable[[Fixture], None] | None = None,
) -> set[tuple]:
    """`snapshot()` of `build()`'s data after one uninterrupted `run_billing --now <now>`."""
    result: set[tuple] = set()
    try:
        with transaction.atomic():
            fixture = build()
            if before_run is not None:
                before_run(fixture)
            call_command("run_billing", "--now", now, stdout=StringIO(), stderr=StringIO())
            result = snapshot(fixture, fields)
            raise _Rollback
    except _Rollback:
        pass
    return result
