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
