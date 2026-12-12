from django.db import models

from catalog.validation import MAX_PERIOD_MONTHS


class Product(models.Model):
    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, related_name="products"
    )
    name = models.CharField(max_length=200)
    active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class Price(models.Model):
    TYPE_CHOICES = [("one_off", "One-off"), ("recurring", "Recurring")]
    INTERVAL_CHOICES = [("month", "Month"), ("year", "Year")]

    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, related_name="prices"
    )
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="prices")
    currency = models.CharField(max_length=3)
    unit_amount = models.PositiveIntegerField()
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    interval = models.CharField(  # noqa: DJ001
        max_length=5, choices=INTERVAL_CHOICES, null=True, blank=True
    )
    interval_count = models.PositiveSmallIntegerField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    type="one_off", interval__isnull=True, interval_count__isnull=True
                )
                | models.Q(
                    type="recurring",
                    # `in` refuses a blank interval; `isnull` is still needed because a CHECK
                    # passes when `NULL IN (...)` is unknown.
                    interval__isnull=False,
                    interval__in=["month", "year"],
                    interval_count__gte=1,
                ),
                name="price_interval_matches_type",
            ),
            # Writes that skip validation still cannot store a period that would overflow.
            models.CheckConstraint(
                condition=models.Q(interval_count__isnull=True)
                | models.Q(interval="month", interval_count__lte=MAX_PERIOD_MONTHS)
                | models.Q(interval="year", interval_count__lte=MAX_PERIOD_MONTHS // 12),
                name="price_period_at_most_100_years",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.unit_amount} {self.currency} ({self.get_type_display()})"
