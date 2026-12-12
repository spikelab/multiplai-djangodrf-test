"""Messages the subscription services and views answer with."""

CUSTOMER_ARCHIVED = "Customer is archived."
PRICE_INACTIVE = "Price is not active."
PRODUCT_INACTIVE = "Product is not active."
PRICE_NOT_RECURRING = "Price is not recurring."
# DRF's PrimaryKeyRelatedField message, for a record named in the body that is gone on the
# fresh read.
INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'
SUBSCRIPTION_LOCKED = "The subscription is being changed by another request. Try again."
PRICE_MISMATCH = (
    "New price must have the same currency, interval and interval_count as the current price."
)
ALREADY_CANCELED = "Subscription is already canceled."
ALREADY_SCHEDULED = "Subscription is already scheduled to cancel at period end."

# Operator-facing lines of `run_billing`.
NOT_BILLED = "run_billing: subscription {id} not billed: {reason}"
REASON_BAD_INTERVAL = "price {price_id} is not a recurring price with a valid interval"
REASON_OTHER_ORG = "price or customer belongs to another organization"
REASON_ANCHOR_RANGE = "billing_anchor_day {day} is out of range"
REASON_PERIOD_MISMATCH = "current_period_end {end} does not match the period rules"
REASON_INVOICE_UNUSABLE = "invoice {invoice_id} for period {period_start} cannot be used"
