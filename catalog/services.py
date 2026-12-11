"""Guarded writes of the catalog app."""

from collections.abc import Mapping

from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError

from audit import services as audit_services
from catalog.models import Price, Product
from catalog.serializers import PriceSerializer, ProductSerializer
from tenancy import hooks, locking
from tenancy.exceptions import BadRequest
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role

PRICE_IMMUTABLE = "A price cannot be changed after creation; only active can be set to false."
PRICE_FIELDS = ("currency", "unit_amount", "type", "interval", "interval_count", "active")
# Fields a price PATCH compares with the fresh read, parsed by the create serializer's fields.
PRICE_COMPARED_FIELDS = ("currency", "unit_amount", "type", "interval", "interval_count")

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
        fresh = _reread(Product, pk=product.pk, organization_id=organization_id)
        was_active = fresh.active
        changed = [f for f in PRODUCT_FIELDS if f in data and data[f] != getattr(fresh, f)]
        for field in changed:
            setattr(fresh, field, data[field])
        if changed:
            fresh.save(update_fields=changed)
        if fresh.active != was_active:
            _record_active_change(fresh, actor)
    return fresh


def _reread(model: type[Product] | type[Price], *, pk: int, organization_id: int):
    """The row's fresh read under the write lock, or `NotFound` if it no longer exists."""
    fresh = (
        model.objects.select_related("organization")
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


def create_price(*, organization: Organization, actor, data: dict) -> Price:
    """Create a price for a product of the organization, both re-read under the lock."""
    product_id = data["product"].pk
    hooks.before_transaction("catalog.create_price", organization_id=organization.pk)
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)
        product = Product.objects.filter(pk=product_id, organization=organization).first()
        if product is None:
            raise ValidationError(
                {"product": [f'Invalid pk "{product_id}" - object does not exist.']}
            )
        return Price.objects.create(
            organization=product.organization,
            product=product,
            **{field: data[field] for field in PRICE_FIELDS if field in data},
        )


def update_price(*, price: Price, actor, raw_data) -> Price:
    """Apply the one change a price allows, `{"active": false}`. Every other sent field must
    equal the fresh read once parsed the way create parses it."""
    if not isinstance(raw_data, Mapping):
        raise ValidationError(
            {
                "non_field_errors": [
                    f"Invalid data. Expected a dictionary, but got {type(raw_data).__name__}."
                ]
            }
        )
    organization_id = price.organization_id
    hooks.before_transaction("catalog.update_price", price_id=price.pk)
    with transaction.atomic():
        locking.lock_row(Price, price.pk)
        recheck_caller(organization_id=organization_id, user=actor, min_role=Role.ADMIN)
        fresh = _reread(Price, pk=price.pk, organization_id=organization_id)
        fields = PriceSerializer().fields
        active = _parse_active(fields["active"], raw_data)
        if _changes_other_field(fields, raw_data, fresh) or (active and not fresh.active):
            raise BadRequest(PRICE_IMMUTABLE)
        if active is False and fresh.active:
            fresh.active = False
            fresh.save(update_fields=["active"])
            audit_services.record_event(
                fresh.organization,
                actor,
                "price.deactivated",
                fresh,
                "active",
                "inactive",
                PriceSerializer(fresh).data,
            )
    return fresh


def _parse_active(field, raw_data) -> bool | None:
    """The sent `active` as a bool, or `None` when not sent."""
    if "active" not in raw_data:
        return None
    try:
        return field.run_validation(raw_data["active"])
    except serializers.ValidationError as exc:
        raise ValidationError({"active": exc.detail}) from exc


def _changes_other_field(fields, raw_data, fresh: Price) -> bool:
    """Whether a sent field other than `active` differs from the fresh read once parsed."""
    # `product` is compared by id with a plain integer parse, never looked up.
    comparisons = {key: (fields[key], key) for key in PRICE_COMPARED_FIELDS}
    comparisons["product"] = (serializers.IntegerField(), "product_id")
    return any(
        not _parses_equal(parser, raw_data[key], getattr(fresh, attname))
        for key, (parser, attname) in comparisons.items()
        if key in raw_data
    )


def _parses_equal(parser, value, stored) -> bool:
    """A value that fails to parse is a change; `None` stands for null."""
    if value is None:
        return stored is None
    try:
        return parser.to_internal_value(value) == stored
    except serializers.ValidationError:
        return False
