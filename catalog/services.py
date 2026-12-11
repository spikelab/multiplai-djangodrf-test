"""Guarded writes of the catalog app."""

from django.db import transaction
from rest_framework.exceptions import NotFound

from audit import services as audit_services
from catalog.models import Product
from catalog.serializers import ProductSerializer
from tenancy import hooks, locking
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role

PRODUCT_FIELDS = ("name", "active")

# (action, from_state, to_state) for a PATCH that sets `active` to the key's value.
ACTIVE_CHANGE_EVENTS = {
    False: ("product.deactivated", "active", "inactive"),
    True: ("product.activated", "inactive", "active"),
}


def create_product(*, organization: Organization, actor, data: dict) -> Product:
    """Create a product in the organization; the caller is re-checked under the lock."""
    hooks.before_transaction("catalog.create_product", organization_id=organization.pk)
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)
        return Product.objects.create(
            organization=organization,
            **{field: data[field] for field in PRODUCT_FIELDS if field in data},
        )


def update_product(*, product: Product, actor, data: dict) -> Product:
    """Change a product's `name` and `active`, auditing a change of `active` decided against
    the fresh read under the product's lock."""
    organization_id = product.organization_id
    hooks.before_transaction("catalog.update_product", product_id=product.pk)
    with transaction.atomic():
        locking.lock_row(Product, product.pk)
        recheck_caller(organization_id=organization_id, user=actor, min_role=Role.ADMIN)
        fresh = _reread(pk=product.pk, organization_id=organization_id)
        was_active = fresh.active
        changed = [f for f in PRODUCT_FIELDS if f in data and data[f] != getattr(fresh, f)]
        for field in changed:
            setattr(fresh, field, data[field])
        if changed:
            fresh.save(update_fields=changed)
        if fresh.active != was_active:
            _record_active_change(fresh, actor)
    return fresh


def _reread(*, pk: int, organization_id: int) -> Product:
    """The product's fresh read under the write lock, or `NotFound` if it no longer exists."""
    fresh = (
        Product.objects.select_related("organization")
        .select_for_update()
        .filter(pk=pk, organization_id=organization_id)
        .first()
    )
    if fresh is None:
        raise NotFound()
    return fresh


def _record_active_change(product: Product, actor) -> None:
    action, from_state, to_state = ACTIVE_CHANGE_EVENTS[product.active]
    audit_services.record_event(
        product.organization,
        actor,
        action,
        product,
        from_state,
        to_state,
        ProductSerializer(product).data,
    )
