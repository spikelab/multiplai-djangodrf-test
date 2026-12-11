"""Exceptions the invoicing services raise."""

from tenancy.exceptions import Conflict


class InvoiceStateConflict(Conflict):
    """The invoice's status does not allow the requested transition."""
