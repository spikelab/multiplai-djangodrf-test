"""Guarded writes of the customers app."""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import NotFound, ValidationError

from customers.models import Customer
from tenancy import hooks, locking
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role

EDITABLE_FIELDS = ("name", "email")
EMAIL_CLASH = "A customer with this email already exists in this organization."


def email_taken(*, organization_id: int, email: str, exclude_pk: int | None) -> bool:
    """True when another customer of the organization has `email`, ignoring case."""
    return (
        Customer.objects.filter(organization_id=organization_id, email__iexact=email)
        .exclude(pk=exclude_pk)
        .exists()
    )


def _clash() -> ValidationError:
    return ValidationError({"email": [EMAIL_CLASH]})


def _refuse_email_clash(*, organization_id: int, data: dict, exclude_pk: int | None) -> None:
    if "email" in data and email_taken(
        organization_id=organization_id, email=data["email"], exclude_pk=exclude_pk
    ):
        raise _clash()


def _save(customer: Customer, **save_kwargs) -> None:
    """Save in a savepoint so a clash caught only by the constraint is still a 400."""
    try:
        with transaction.atomic():
            customer.save(**save_kwargs)
    except IntegrityError as exc:
        raise _clash() from exc


def create_customer(*, organization: Organization, actor, data: dict) -> Customer:
    """Create a customer in the organization, checked on the fresh read under the lock."""
    hooks.before_transaction("customers.create_customer", organization_id=organization.pk)
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.MEMBER)
        _refuse_email_clash(organization_id=organization.pk, data=data, exclude_pk=None)
        customer = Customer(
            organization=organization, **{field: data[field] for field in EDITABLE_FIELDS}
        )
        _save(customer)
    return customer


def update_customer(*, customer: Customer, actor, data: dict) -> Customer:
    """Change a customer's `name` and `email`, checked on the fresh read under the lock."""
    organization_id = customer.organization_id
    hooks.before_transaction(
        "customers.update_customer", organization_id=organization_id, customer_id=customer.pk
    )
    with transaction.atomic():
        locking.lock_row(Organization, organization_id)
        recheck_caller(organization_id=organization_id, user=actor, min_role=Role.MEMBER)
        fresh = (
            Customer.objects.select_for_update()
            .filter(pk=customer.pk, organization_id=organization_id)
            .first()
        )
        if fresh is None:
            raise NotFound()
        _refuse_email_clash(organization_id=organization_id, data=data, exclude_pk=fresh.pk)
        changed = [field for field in EDITABLE_FIELDS if field in data]
        for field in changed:
            setattr(fresh, field, data[field])
        if changed:
            _save(fresh, update_fields=changed)
    return fresh
