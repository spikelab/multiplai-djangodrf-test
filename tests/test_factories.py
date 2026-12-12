import pytest

from tests import factories

pytestmark = pytest.mark.django_db

FACTORY_NAMES = [
    "make_user",
    "make_org",
    "make_membership",
    "make_customer",
    "make_product",
    "make_price",
]


@pytest.mark.parametrize("name", FACTORY_NAMES)
def test_factory_called_with_no_arguments_returns_a_saved_instance(name):
    factory = getattr(factories, name, None)
    assert callable(factory), f"Implement tests.factories.{name}"

    first = factory()
    second = factory()

    assert first.pk is not None and second.pk is not None
    assert first.pk != second.pk
    assert type(first).objects.filter(pk__in=[first.pk, second.pk]).count() == 2


def test_make_price_defaults_to_a_one_off_usd_price_of_1000():
    price = factories.make_price()

    fresh = type(price).objects.get(pk=price.pk)
    assert (fresh.currency, fresh.unit_amount, fresh.type) == ("USD", 1000, "one_off")
    assert (fresh.interval, fresh.interval_count, fresh.active) == (None, None, True)
    assert fresh.organization_id == fresh.product.organization_id


def test_make_price_uses_the_given_product_and_its_organization():
    product = factories.make_product()

    price = factories.make_price(product, unit_amount=1999)

    fresh = type(price).objects.get(pk=price.pk)
    assert (fresh.product_id, fresh.organization_id) == (product.pk, product.organization_id)
    assert fresh.unit_amount == 1999
