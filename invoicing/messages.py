"""Messages the invoicing and payments services and views answer with."""

CUSTOMER_ARCHIVED = "Customer is archived."
DRAFT_ONLY = "Only draft invoices can be changed."
INVOICE_LOCKED = "The invoice is being changed by another request. Try again."
# DRF's PrimaryKeyRelatedField message, for a record named in the body that is gone on the
# fresh read.
INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'
PRICE_INACTIVE = "Price is not active."
PRICE_CURRENCY_MISMATCH = "Price currency must match the invoice currency ({currency})."
TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."
NO_LINES = "Cannot finalize an invoice with no lines."
PAYMENT_STATUS = "Payments can be recorded only on open or uncollectible invoices."
PAYMENT_CURRENCY_MISMATCH = "Payment currency must match the invoice currency ({currency})."
AMOUNT_EXCEEDS_DUE = "Amount exceeds the amount due ({amount_due})."
REFUND_EXCEEDS_PAYMENT = "Refunds would exceed the payment amount ({remaining} remaining)."
CREDIT_NOTE_STATUS = "Credit notes can be issued only on open invoices."
