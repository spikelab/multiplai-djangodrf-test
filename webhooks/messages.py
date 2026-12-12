"""Messages the webhook services answer with."""

DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."
ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."
DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."
