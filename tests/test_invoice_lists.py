"""`GET …/invoices/`: the `status`, `customer` and `issued_at` filters, and a query count that
does not grow with the number of invoices."""

import importlib
import itertools
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.api import client_for
from tests.factories import (
    make_credit_note,
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_payment,
    make_refund,
)

pytestmark = pytest.mark.django_db

EMPTY_PAGE = {"count": 0, "next": None, "previous": None, "results": []}

_numbers = itertools.count(1)


def _invoice_filter():
    module_name = "invoicing.filters"
    try:
        filters = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name != module_name and not module_name.startswith((error.name or "") + "."):
            raise
        raise AssertionError("Implement " + module_name) from None
    invoice_filter = getattr(filters, "InvoiceFilter", None)
    assert invoice_filter is not None, "Implement invoicing.filters.InvoiceFilter"
    return invoice_filter


def _acme():
    return make_org(name="Acme", slug="acme")


def _viewer(org):
    return client_for(make_membership(organization=org, role="viewer").user)


def _url(org):
    return f"/api/orgs/{org.slug}/invoices/"


def _issued(org, customer=None, *, status="open", issued_at=None):
    """An issued invoice with one line, put straight into `status`."""
    invoice = make_invoice(
        organization=org,
        customer=customer,
        currency="EUR",
        status=status,
        number=f"INV-{next(_numbers):06d}",
        issued_at=issued_at or datetime(2026, 3, 1, 10, 0, tzinfo=UTC),
        due_at=issued_at or datetime(2026, 3, 1, 10, 0, tzinfo=UTC),
    )
    make_line(invoice=invoice, unit_amount=1000)
    return invoice


def _ids(response):
    assert response.status_code == 200, response.content
    return [item["id"] for item in response.json()["results"]]


def test_viewset_uses_the_invoice_filter():
    invoice_filter = _invoice_filter()
    from invoicing.views import InvoiceViewSet

    assert InvoiceViewSet.filterset_class is invoice_filter
    fields = invoice_filter().form.fields
    assert {"status", "customer", "issued_at"} <= set(fields)
    # One range field; its widget names the query parameters `issued_at_<suffix>`.
    assert {f"issued_at_{suffix}" for suffix in fields["issued_at"].widget.suffixes} == {
        "issued_at_after",
        "issued_at_before",
    }


def test_filter_by_status_and_customer_lists_exactly_x_open_invoices():
    org = _acme()
    x = make_customer(organization=org)
    y = make_customer(organization=org)
    x_open_1 = _issued(org, x, status="open")
    _issued(org, x, status="paid")
    x_open_2 = _issued(org, x, status="open")
    _issued(org, y, status="open")
    _issued(org, y, status="paid")
    make_invoice(organization=org, customer=x, currency="EUR")  # a draft of X
    viewer = _viewer(org)

    response = viewer.get(_url(org), {"status": "open", "customer": x.pk})

    assert _ids(response) == [x_open_2.pk, x_open_1.pk]
    assert response.json()["count"] == 2
    assert {(item["customer"], item["status"]) for item in response.json()["results"]} == {
        (x.pk, "open")
    }


def test_each_filter_alone_narrows_the_list():
    org = _acme()
    x = make_customer(organization=org)
    y = make_customer(organization=org)
    x_open = _issued(org, x, status="open")
    x_paid = _issued(org, x, status="paid")
    y_open = _issued(org, y, status="open")
    viewer = _viewer(org)

    assert _ids(viewer.get(_url(org), {"status": "paid"})) == [x_paid.pk]
    assert _ids(viewer.get(_url(org), {"customer": y.pk})) == [y_open.pk]
    assert _ids(viewer.get(_url(org))) == [y_open.pk, x_paid.pk, x_open.pk]


def test_filter_by_a_foreign_or_unknown_customer_gives_the_same_empty_page():
    org = _acme()
    beta = make_org(name="Beta", slug="beta")
    _issued(org, make_customer(organization=org))
    beta_customer = make_customer(organization=beta)
    _issued(beta, beta_customer)
    unknown = type(beta_customer).objects.order_by("-pk").first().pk + 1000
    viewer = _viewer(org)

    foreign = viewer.get(_url(org), {"customer": beta_customer.pk})
    missing = viewer.get(_url(org), {"customer": unknown})

    assert (foreign.status_code, missing.status_code) == (200, 200), (
        foreign.content,
        missing.content,
    )
    assert foreign.json() == EMPTY_PAGE
    assert missing.json() == EMPTY_PAGE
    assert foreign.content == missing.content


def test_issued_date_range_is_inclusive_over_whole_utc_days():
    org = _acme()
    customer = make_customer(organization=org)
    _issued(org, customer, issued_at=datetime(2026, 2, 28, 23, 59, 59, tzinfo=UTC))
    first = _issued(org, customer, issued_at=datetime(2026, 3, 1, 0, 0, 0, tzinfo=UTC))
    last = _issued(org, customer, issued_at=datetime(2026, 3, 31, 23, 59, 59, tzinfo=UTC))
    _issued(org, customer, issued_at=datetime(2026, 4, 1, 0, 0, 0, tzinfo=UTC))
    make_invoice(organization=org, customer=customer, currency="EUR")  # draft, never issued
    viewer = _viewer(org)

    response = viewer.get(
        _url(org), {"issued_at_after": "2026-03-01", "issued_at_before": "2026-03-31"}
    )

    assert _ids(response) == [last.pk, first.pk]


def test_issued_date_bounds_work_one_at_a_time():
    org = _acme()
    customer = make_customer(organization=org)
    feb = _issued(org, customer, issued_at=datetime(2026, 2, 28, 12, 0, tzinfo=UTC))
    mar = _issued(org, customer, issued_at=datetime(2026, 3, 31, 23, 59, 59, tzinfo=UTC))
    apr = _issued(org, customer, issued_at=datetime(2026, 4, 1, 0, 0, tzinfo=UTC))
    viewer = _viewer(org)

    assert _ids(viewer.get(_url(org), {"issued_at_after": "2026-03-01"})) == [apr.pk, mar.pk]
    assert _ids(viewer.get(_url(org), {"issued_at_before": "2026-03-31"})) == [mar.pk, feb.pk]


def _invoice_with_movements(org, customer):
    invoice = _issued(org, customer)
    make_line(invoice=invoice, unit_amount=500)
    payment = make_payment(invoice=invoice, amount=300)
    make_refund(payment=payment, amount=100)
    make_credit_note(invoice=invoice, amount=200)
    return invoice


def test_list_query_count_is_the_same_for_one_and_ten_invoices(django_assert_num_queries):
    org = _acme()
    customer = make_customer(organization=org)
    viewer = _viewer(org)
    assert viewer.get(_url(org)).status_code == 200  # warm any one-off lookups

    _invoice_with_movements(org, customer)
    with CaptureQueriesContext(connection) as one:
        response = viewer.get(_url(org))
    assert response.status_code == 200, response.content
    assert len(response.json()["results"]) == 1
    assert len(response.json()["results"][0]["lines"]) == 2

    for _ in range(9):
        _invoice_with_movements(org, customer)
    with django_assert_num_queries(len(one.captured_queries)):
        response = viewer.get(_url(org))

    assert response.status_code == 200, response.content
    results = response.json()["results"]
    assert len(results) == 10
    assert all(len(item["lines"]) == 2 for item in results)
    assert all(
        (item["amount_paid"], item["amount_credited"], item["amount_refunded"]) == (300, 200, 100)
        for item in results
    )
