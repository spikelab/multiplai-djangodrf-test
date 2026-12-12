"""Seed the demo data that `scripts/verify.py` runs its flows against.

Running it again creates nothing new. Passwords come from the `DEMO_PASSWORD`
environment variable, so none is stored in the repository; without it the
users get an unusable password and can only be used through their tokens.
"""

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from rest_framework.authtoken.models import Token

from catalog.models import Price, Product
from customers.models import Customer
from tenancy.models import Membership, Organization
from tenancy.roles import Role
from tenancy.services import audit_membership_created

ORGANIZATIONS = [("north-demo", "North Demo"), ("south-demo", "South Demo")]

# (username, organization slug, role)
USERS = [
    ("north-owner", "north-demo", Role.OWNER),
    ("north-admin", "north-demo", Role.ADMIN),
    ("north-member", "north-demo", Role.MEMBER),
    ("north-viewer", "north-demo", Role.VIEWER),
    ("south-owner", "south-demo", Role.OWNER),
]

CUSTOMER = {"name": "Demo Customer", "email": "customer@example.com"}
PRODUCT_NAME = "Demo Plan"
CURRENCY = "USD"
ONE_OFF_AMOUNT = 5000
MONTHLY_AMOUNT = 2000


class Command(BaseCommand):
    help = "Create the demo organizations, users, customer, product and prices (idempotent)."

    @transaction.atomic
    def handle(self, *args, **options):
        password = os.environ.get("DEMO_PASSWORD")
        organizations = {}
        for slug, name in ORGANIZATIONS:
            organizations[slug], _ = Organization.objects.get_or_create(
                slug=slug, defaults={"name": name}
            )

        user_model = get_user_model()
        for username, slug, role in USERS:
            user, created = user_model.objects.get_or_create(username=username)
            if password:
                user.set_password(password)
                user.save(update_fields=["password"])
            elif created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
            membership, created = Membership.objects.get_or_create(
                user=user, organization=organizations[slug], defaults={"role": role}
            )
            if created:
                # Every membership creation writes its `membership.created` row.
                audit_membership_created(membership, None)
            Token.objects.get_or_create(user=user)
            self.stdout.write(f"seed_demo: {username} {role} in {slug}")

        north = organizations["north-demo"]
        Customer.objects.get_or_create(
            organization=north, email=CUSTOMER["email"], defaults={"name": CUSTOMER["name"]}
        )
        product, _ = Product.objects.get_or_create(organization=north, name=PRODUCT_NAME)
        Price.objects.get_or_create(
            organization=north,
            product=product,
            type="one_off",
            defaults={"currency": CURRENCY, "unit_amount": ONE_OFF_AMOUNT},
        )
        Price.objects.get_or_create(
            organization=north,
            product=product,
            type="recurring",
            interval="month",
            interval_count=1,
            defaults={"currency": CURRENCY, "unit_amount": MONTHLY_AMOUNT},
        )
