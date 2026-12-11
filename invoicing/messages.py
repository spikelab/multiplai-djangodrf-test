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
