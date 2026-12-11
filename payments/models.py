from django.db import models
from django.db.models import Q


class Payment(models.Model):
    """Money received against an invoice, in integer minor units; recorded, never changed."""

    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, related_name="payments"
    )
    invoice = models.ForeignKey(
        "invoicing.Invoice", on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    method = models.CharField(max_length=100)
    received_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=1), name="payment_amount_gte_1"),
        ]

    def __str__(self) -> str:
        return f"Payment {self.pk} of {self.amount} {self.currency} on invoice {self.invoice_id}"
