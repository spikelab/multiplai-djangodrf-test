"""Line amounts use Decimal half-up rounding in integer minor units; invoice totals are the
sums of the line amounts."""

from decimal import Decimal

import pytest
from django.utils import timezone

from tests.api import client_for
from tests.factories import make_customer, make_invoice, make_line, make_membership, make_org
from tests.support import assert_invoice_consistent, require

LINES_URL = "/api/orgs/acme/invoice-lines/"


def _money():
    money = require("invoicing.money")
    for name in ("round_half_up", "compute_line", "LineAmounts"):
        assert getattr(money, name, None) is not None, f"Implement invoicing.money.{name}"
    return money


def _amounts(obj):
    return (obj.subtotal, obj.discount, obj.tax, obj.total)


def _fresh(invoice):
    return type(invoice).objects.get(pk=invoice.pk)


def _acme_member():
    org = make_org(name="Acme", slug="acme")
    return org, client_for(make_membership(organization=org, role="member").user)


# --- pure arithmetic ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("2.5"), 3),  # banker's rounding would give 2
        (Decimal("0.5"), 1),  # banker's rounding would give 0
        (Decimal("2.4999"), 2),
        (Decimal("3.5"), 4),
        (Decimal("7"), 7),
        (Decimal("0"), 0),
    ],
)
def test_round_half_up(value, expected):
    result = _money().round_half_up(value)

    assert result == expected
    assert type(result) is int


@pytest.mark.parametrize(
    ("quantity", "unit_amount", "discount_percent", "tax_rate", "expected"),
    [
        (1, 25, "10", "0", (25, 3, 0, 22)),
        (1, 50, "0", "1", (50, 0, 1, 51)),
        (1, 1000, "50", "10", (1000, 500, 50, 550)),
        (2, 1500, "0", "20", (3000, 0, 600, 3600)),
        (1, 1000, "100", "20", (1000, 1000, 0, 0)),
        (3, 333, "12.5", "7.25", (999, 125, 63, 937)),
        (1, 0, "10", "20", (0, 0, 0, 0)),
    ],
)
def test_compute_line(quantity, unit_amount, discount_percent, tax_rate, expected):
    money = _money()

    result = money.compute_line(
        quantity=quantity,
        unit_amount=unit_amount,
        discount_percent=Decimal(discount_percent),
        tax_rate=Decimal(tax_rate),
    )

    assert isinstance(result, money.LineAmounts)
    assert tuple(result) == expected
    assert (result.subtotal, result.discount, result.tax, result.total) == expected
    assert all(type(value) is int for value in result)


# --- lines through the API ----------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("discount_percent", "unit_amount", "tax_rate", "expected"),
    [
        ("10", 25, "0", (25, 3, 0, 22)),
        ("0", 50, "1", (50, 0, 1, 51)),
        ("50", 1000, "10", (1000, 500, 50, 550)),
    ],
    ids=["discount-half-rounds-up", "tax-half-rounds-up", "tax-after-discount"],
)
def test_line_amounts_round_half_up(discount_percent, unit_amount, tax_rate, expected):
    org, client = _acme_member()
    draft = make_invoice(organization=org, discount_percent=Decimal(discount_percent))

    response = client.post(
        LINES_URL,
        {
            "invoice": draft.pk,
            "description": "Consulting",
            "quantity": 1,
            "unit_amount": unit_amount,
            "tax_rate": tax_rate,
        },
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["subtotal"], body["discount"], body["tax"], body["total"]) == expected
    assert _amounts(_fresh(draft)) == expected
    assert_invoice_consistent(draft)


@pytest.mark.django_db
def test_invoice_totals_are_sums_of_line_amounts_not_invoice_level_rounding():
    org, client = _acme_member()
    draft = make_invoice(organization=org, discount_percent=Decimal("10"))

    for _ in range(2):
        response = client.post(
            LINES_URL,
            {"invoice": draft.pk, "description": "Widget", "quantity": 1, "unit_amount": 25},
        )
        assert response.status_code == 201, response.content

    # 3 + 3, not round_half_up(50 * 10 / 100) = 5.
    assert _amounts(_fresh(draft)) == (50, 6, 0, 44)
    assert_invoice_consistent(draft)


@pytest.mark.django_db
def test_line_added_and_totals_recomputed():
    org, client = _acme_member()
    draft = make_invoice(organization=org)

    response = client.post(
        LINES_URL,
        {
            "invoice": draft.pk,
            "description": "Consulting",
            "quantity": 2,
            "unit_amount": 1500,
            "tax_rate": "20",
        },
    )

    assert response.status_code == 201, response.content
    assert _amounts(_fresh(draft)) == (3000, 0, 600, 3600)
    assert_invoice_consistent(draft)


# --- builders -----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_make_line_builds_a_valid_line_and_updates_the_passed_invoice():
    invoice = make_invoice(discount_percent=Decimal("10"))

    line = make_line(invoice=invoice)

    line.full_clean()
    assert line.description.startswith("Line ")
    assert (line.quantity, line.unit_amount, line.tax_rate, line.price_id) == (
        1, 1000, Decimal("0"), None,
    )  # fmt: skip
    assert _amounts(line) == (1000, 100, 0, 900)
    # The passed instance is refreshed, not only the database row.
    assert _amounts(invoice) == (1000, 100, 0, 900)
    assert_invoice_consistent(invoice)

    standalone = make_line()
    standalone.full_clean()
    assert_invoice_consistent(standalone.invoice)


@pytest.mark.django_db
def test_build_line_links_an_inactive_price_and_recalculate_totals_uses_the_discount():
    builders = require("invoicing.builders")
    for name in ("build_line", "recalculate_totals"):
        assert callable(getattr(builders, name, None)), f"Implement invoicing.builders.{name}"
    price = require("tests.factories").make_price(currency="EUR", unit_amount=700, active=False)
    invoice = make_invoice(organization=price.organization, currency="EUR")

    line = builders.build_line(
        invoice=invoice,
        description="Renewal",
        quantity=2,
        unit_amount=price.unit_amount,
        tax_rate=Decimal("10"),
        price=price,
    )
    assert type(line).objects.get(pk=line.pk).price_id == price.pk
    builders.recalculate_totals(invoice)
    assert _amounts(_fresh(invoice)) == (1400, 0, 140, 1540)

    type(invoice).objects.filter(pk=invoice.pk).update(discount_percent=Decimal("50"))
    builders.recalculate_totals(_fresh(invoice))

    assert _amounts(_fresh(invoice)) == (1400, 700, 70, 770)
    assert _amounts(type(line).objects.get(pk=line.pk)) == (1400, 700, 70, 770)
    assert_invoice_consistent(invoice)


@pytest.mark.django_db
def test_assert_invoice_consistent_catches_drift():
    invoice = make_invoice()
    make_line(invoice=invoice)
    type(invoice).objects.filter(pk=invoice.pk).update(total=1)

    with pytest.raises(AssertionError):
        assert_invoice_consistent(invoice)


# --- draft PATCH recomputes amounts -------------------------------------------------------------


@pytest.mark.django_db
def test_draft_patch_changes_customer_and_discount_and_recomputes():
    org, client = _acme_member()
    draft = make_invoice(organization=org)
    make_line(invoice=draft, unit_amount=1000)
    other = make_customer(organization=org)

    response = client.patch(
        f"/api/orgs/acme/invoices/{draft.pk}/",
        {"customer": other.pk, "discount_percent": "50"},
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["customer"] == other.pk
    assert body["discount_percent"] == "50.00"
    assert (body["discount"], body["total"]) == (500, 500)
    assert body["lines"][0]["discount"] == 500
    fresh = _fresh(draft)
    assert (fresh.customer_id, fresh.discount, fresh.total) == (other.pk, 500, 500)
    assert_invoice_consistent(draft)


@pytest.mark.django_db
def test_draft_patch_sending_its_own_since_archived_customer_recomputes():
    org, client = _acme_member()
    customer = make_customer(organization=org)
    draft = make_invoice(organization=org, customer=customer)
    make_line(invoice=draft, unit_amount=1000)
    type(customer).objects.filter(pk=customer.pk).update(archived_at=timezone.now())

    response = client.patch(
        f"/api/orgs/acme/invoices/{draft.pk}/",
        {"customer": customer.pk, "discount_percent": "10"},
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["customer"], body["discount_percent"]) == (customer.pk, "10.00")
    assert (body["discount"], body["total"]) == (100, 900)
    fresh = _fresh(draft)
    assert (fresh.customer_id, fresh.discount_percent, fresh.discount, fresh.total) == (
        customer.pk, Decimal("10"), 100, 900,
    )  # fmt: skip
    assert_invoice_consistent(draft)
