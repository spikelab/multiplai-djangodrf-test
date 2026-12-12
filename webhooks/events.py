"""The closed list of webhook event types; each name equals the audit action it reports."""

from django.core.exceptions import ValidationError

from webhooks.messages import (
    DUPLICATE_EVENT_TYPE,
    EVENT_TYPES_EMPTY,
    EVENT_TYPES_NOT_LIST,
    UNKNOWN_EVENT_TYPE,
)

EVENT_TYPES: tuple[str, ...] = (
    "invoice.finalized",
    "invoice.paid",
    "invoice.voided",
    "invoice.marked_uncollectible",
    "payment.created",
    "refund.created",
    "credit_note.created",
    "subscription.created",
    "subscription.renewed",
    "subscription.canceled",
    "membership.created",
    "membership.updated",
    "membership.deleted",
)


def normalize_event_types(value: object) -> list[str]:
    """Check an endpoint's `event_types` and return them in `EVENT_TYPES` order.

    The first problem in the order the names were sent decides the message.
    """
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise ValidationError(EVENT_TYPES_NOT_LIST)
    if not value:
        raise ValidationError(EVENT_TYPES_EMPTY)
    seen: set[str] = set()
    for name in value:
        if name not in EVENT_TYPES:
            raise ValidationError(UNKNOWN_EVENT_TYPE.format(name=name))
        if name in seen:
            raise ValidationError(DUPLICATE_EVENT_TYPE.format(name=name))
        seen.add(name)
    return sorted(value, key=EVENT_TYPES.index)
