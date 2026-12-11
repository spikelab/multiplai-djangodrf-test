from django.db import models
from django.db.models.functions import Lower


class Customer(models.Model):
    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, related_name="customers"
    )
    name = models.CharField(max_length=200)
    email = models.EmailField(max_length=254)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # Backs up the service's clash check: emails are unique per organization, any case.
            models.UniqueConstraint(
                Lower("email"), "organization", name="customer_email_ci_per_org"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} <{self.email}>"
