"""The closed list of webhook event types; each name equals the audit action it reports."""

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
