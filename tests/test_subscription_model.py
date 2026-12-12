"""The Subscription model, its view-only admin, the invoice ↔ subscription-period link and the
subscription factory."""

from datetime import UTC, datetime

import pytest
from django.contrib import admin as django_admin
from django.core.management import call_command
from django.db import IntegrityError, models, transaction
from django.db.models import ProtectedError
from django.forms.models import model_to_dict
from django.test import Client

from tests.api import client_for
from tests.clock import freeze
from tests.factories import (
    make_customer,
    make_invoice,
    make_line,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_subscription,
    make_user,
)
from tests.support import require

pytestmark = pytest.mark.django_db

INVOICES = "/api/orgs/acme/invoices/"
LINK_FIELDS = ("subscription", "period_start", "period_end")
SUBSCRIPTION_ADMIN = "/admin/subscriptions/subscription/"


def _subscriptions():
    return require("subscriptions.models")


def _invoice_model():
    return require("invoicing.models").Invoice


def _rows():
    return list(_subscriptions().Subscription.objects.order_by("pk").values())


def _link(invoice_pk):
    return tuple(
        _invoice_model().objects.filter(pk=invoice_pk).values_list(*LINK_FIELDS).get()
    )


def _next_period(subscription):
    """The period after the subscription's current one, as the API would see it."""
    period_end = require("subscriptions.periods").period_end
    price = subscription.price
    start = subscription.current_period_end
    end = period_end(
        start,
        interval=price.interval,
        interval_count=price.interval_count,
        anchor_day=subscription.billing_anchor_day,
    )
    return start, end


def _recurring_price(org, **kw):
    kw.setdefault("type", "recurring")
    kw.setdefault("interval", "month")
    kw.setdefault("interval_count", 1)
    return make_price(product=make_product(organization=org), **kw)


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def customer(acme):
    return make_customer(organization=acme)


@pytest.fixture
def price(acme):
    return _recurring_price(acme)


@pytest.fixture
def root_client():
    client = Client()
    client.force_login(make_user(username="root", is_staff=True, is_superuser=True))
    return client


# --- Model ------------------------------------------------------------------------------------


def test_model_fields_status_choices_and_str(acme, customer, price):
    module = _subscriptions()
    status = getattr(module, "SubscriptionStatus", None)
    assert status is not None, "Implement subscriptions.models.SubscriptionStatus"
    assert [(member.name, member.value) for member in status] == [
        ("ACTIVE", "active"),
        ("CANCELED", "canceled"),
    ]

    subscription_model = module.Subscription
    for name in ("organization", "customer", "price"):
        field = subscription_model._meta.get_field(name)
        assert field.remote_field.on_delete is models.PROTECT, name
        assert field.remote_field.related_name == "subscriptions", name
    link = _invoice_model()._meta.get_field("subscription")
    assert link.related_model is subscription_model
    assert (link.null, link.blank, link.remote_field.on_delete) == (True, True, models.PROTECT)
    assert link.remote_field.related_name == "invoices"
    indexes = {index.name: index.fields for index in subscription_model._meta.indexes}
    assert indexes.get("subscription_due_idx") == ["status", "current_period_end"]

    start = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)
    saved = subscription_model.objects.create(
        organization=acme,
        customer=customer,
        price=price,
        current_period_start=start,
        current_period_end=datetime(2027, 2, 15, 10, 0, tzinfo=UTC),
        billing_anchor_day=15,
    )
    saved.refresh_from_db()
    assert (saved.status, saved.cancel_at_period_end) == ("active", False)
    assert saved.created_at is not None and saved.updated_at is not None
    assert str(saved) == f"Subscription {saved.pk} (active)"
    assert list(acme.subscriptions.all()) == list(customer.subscriptions.all()) == [saved]
    assert list(price.subscriptions.all()) == [saved]


@pytest.mark.parametrize("day", [0, 32])
def test_billing_anchor_day_outside_1_to_31_is_refused_by_the_database(acme, customer, price, day):
    start = datetime(2027, 1, 15, tzinfo=UTC)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_subscription(
            acme,
            customer,
            price,
            current_period_start=start,
            current_period_end=datetime(2027, 2, 15, tzinfo=UTC),
            billing_anchor_day=day,
        )
    assert not _subscriptions().Subscription.objects.exists()


@pytest.mark.parametrize("day", [1, 31])
def test_billing_anchor_day_bounds_are_accepted(acme, customer, price, day):
    saved = make_subscription(
        acme, customer, price, current_period_start=datetime(2027, 1, day, tzinfo=UTC)
    )
    assert _subscriptions().Subscription.objects.get(pk=saved.pk).billing_anchor_day == day


def test_subscription_protects_its_customer_and_price(acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    with pytest.raises(ProtectedError), transaction.atomic():
        price.delete()
    with pytest.raises(ProtectedError), transaction.atomic():
        customer.delete()
    fresh = _subscriptions().Subscription.objects.get(pk=subscription.pk)
    assert (fresh.customer_id, fresh.price_id) == (customer.pk, price.pk)


# --- Admin ------------------------------------------------------------------------------------


def test_subscription_is_registered_view_only_and_the_system_check_is_clean():
    subscription_model = _subscriptions().Subscription
    assert django_admin.site.is_registered(subscription_model)

    admin_module = require("subscriptions.admin")
    admin_class = getattr(admin_module, "SubscriptionAdmin", None)
    assert admin_class is not None, "Implement subscriptions.admin.SubscriptionAdmin"
    assert issubclass(admin_class, require("invoicing.admin").ViewOnlyAdmin)
    registered = django_admin.site._registry[subscription_model]
    assert isinstance(registered, admin_class)
    assert tuple(registered.list_display) == (
        "__str__", "organization", "customer", "price", "status", "current_period_end",
        "cancel_at_period_end",
    )  # fmt: skip
    assert tuple(registered.list_select_related) == ("organization", "customer", "price")

    call_command("check", fail_level="WARNING")


def test_subscription_is_read_only_in_admin(root_client, acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    other_price = _recurring_price(acme, unit_amount=2500)
    before = _rows()
    change_url = f"{SUBSCRIPTION_ADMIN}{subscription.pk}/change/"
    start, end = subscription.current_period_start, subscription.current_period_end
    form = {
        "organization": acme.pk,
        "customer": customer.pk,
        "price": other_price.pk,
        "status": "active",
        "current_period_start_0": start.strftime("%Y-%m-%d"),
        "current_period_start_1": start.strftime("%H:%M:%S"),
        "current_period_end_0": end.strftime("%Y-%m-%d"),
        "current_period_end_1": end.strftime("%H:%M:%S"),
        "billing_anchor_day": subscription.billing_anchor_day,
    }

    assert root_client.get(f"{SUBSCRIPTION_ADMIN}add/").status_code == 403
    assert root_client.post(change_url, form).status_code == 403
    delete_url = f"{SUBSCRIPTION_ADMIN}{subscription.pk}/delete/"
    assert root_client.post(delete_url, {"post": "yes"}).status_code == 403
    assert root_client.get(change_url).status_code == 200
    assert root_client.get(SUBSCRIPTION_ADMIN).status_code == 200

    assert _rows() == before
    assert before[0]["price_id"] == price.pk


# --- Invoice ↔ subscription period ------------------------------------------------------------


def test_second_invoice_for_the_same_subscription_period_is_refused(acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    period = subscription.current_period_start
    first = make_invoice(organization=acme, customer=customer, subscription=subscription,
                         period_start=period)  # fmt: skip

    with pytest.raises(IntegrityError), transaction.atomic():
        make_invoice(
            organization=acme, customer=customer, subscription=subscription, period_start=period
        )

    later = make_invoice(
        organization=acme,
        customer=customer,
        subscription=subscription,
        period_start=subscription.current_period_end,
    )
    assert list(subscription.invoices.order_by("pk")) == [first, later]


def test_invoices_without_a_subscription_are_not_constrained(acme, customer):
    period = datetime(2027, 1, 15, tzinfo=UTC)

    first = make_invoice(organization=acme, customer=customer, subscription=None,
                         period_start=period)  # fmt: skip
    second = make_invoice(organization=acme, customer=customer, subscription=None,
                          period_start=period)  # fmt: skip

    saved = _invoice_model().objects.filter(organization=acme, subscription__isnull=True)
    assert set(saved.values_list("pk", flat=True)) == {first.pk, second.pk}


def test_subscription_with_a_finalized_invoice_cannot_be_deleted(acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    finalize_invoice = require("invoicing.services").finalize_invoice
    invoice = make_invoice(
        organization=acme,
        customer=customer,
        subscription=subscription,
        period_start=subscription.current_period_start,
        period_end=subscription.current_period_end,
    )
    make_line(invoice=invoice)
    finalize_invoice(invoice, actor=None, issued_at=subscription.current_period_start)
    number = _invoice_model().objects.get(pk=invoice.pk).number
    assert number

    with pytest.raises(ProtectedError), transaction.atomic():
        subscription.delete()

    assert _subscriptions().Subscription.objects.filter(pk=subscription.pk).exists()
    fresh = _invoice_model().objects.get(pk=invoice.pk)
    assert (fresh.subscription_id, fresh.number, fresh.status) == (subscription.pk, number, "open")


def test_invoice_drafted_through_the_api_shows_a_null_subscription_link(acme, customer):
    member = client_for(make_membership(organization=acme, role="member").user)
    viewer = client_for(make_membership(organization=acme, role="viewer").user)
    created = member.post(INVOICES, {"customer": customer.pk, "currency": "EUR"})
    assert created.status_code == 201, created.content
    pk = created.json()["id"]

    detail = viewer.get(f"{INVOICES}{pk}/")
    listed = viewer.get(INVOICES)

    assert (detail.status_code, listed.status_code) == (200, 200)
    item = next(item for item in listed.json()["results"] if item["id"] == pk)
    for body in (created.json(), detail.json(), item):
        assert {key: body[key] for key in LINK_FIELDS} == dict.fromkeys(LINK_FIELDS)
        assert list(body)[-1] == "subscription"


def test_client_sent_subscription_link_is_ignored_on_create_and_patch(acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    member = client_for(make_membership(organization=acme, role="member").user)
    start, end = _next_period(subscription)
    sent = {
        "subscription": subscription.pk,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
    }
    draft = make_invoice(organization=acme, customer=customer, currency="EUR")

    created = member.post(INVOICES, {"customer": customer.pk, "currency": "EUR", **sent})
    patched = member.patch(f"{INVOICES}{draft.pk}/", {"discount_percent": "5", **sent})

    assert created.status_code == 201, created.content
    assert patched.status_code == 200, patched.content
    nulls = dict.fromkeys(LINK_FIELDS)
    for response in (created, patched):
        assert {key: response.json()[key] for key in LINK_FIELDS} == nulls
    assert patched.json()["discount_percent"] == "5.00"
    assert _link(created.json()["id"]) == (None, None, None)
    assert _link(draft.pk) == (None, None, None)
    assert not subscription.invoices.exists()


def test_subscription_link_is_read_only_in_invoice_admin(root_client, acme, customer, price):
    subscription = make_subscription(acme, customer, price)
    start, end = _next_period(subscription)
    sent = {
        "subscription": subscription.pk,
        "period_start": start.isoformat(),
        "period_start_0": start.strftime("%Y-%m-%d"),
        "period_start_1": start.strftime("%H:%M:%S"),
        "period_end": end.isoformat(),
        "period_end_0": end.strftime("%Y-%m-%d"),
        "period_end_1": end.strftime("%H:%M:%S"),
    }
    draft = make_invoice(organization=acme, customer=customer, currency="EUR")
    change_url = f"/admin/invoicing/invoice/{draft.pk}/change/"
    count = _invoice_model().objects.count()

    form = {key: value for key, value in model_to_dict(draft).items() if value is not None}
    root_client.post(change_url, {**form, **sent})
    root_client.post(
        "/admin/invoicing/invoice/add/",
        {"organization": acme.pk, "customer": customer.pk, "currency": "EUR",
         "status": "draft", "discount_percent": "0", **sent},
    )  # fmt: skip

    assert _link(draft.pk) == (None, None, None)
    assert _invoice_model().objects.count() == count
    assert not subscription.invoices.exists()

    page = root_client.get(change_url)
    assert page.status_code == 200
    html = page.content.decode()
    for name in LINK_FIELDS:
        assert f"field-{name}" in html, name
        assert f'name="{name}' not in html, name


# --- Factory ----------------------------------------------------------------------------------


def test_factory_builds_a_saved_active_subscription(monkeypatch, acme, customer, price):
    freeze(monkeypatch, datetime(2027, 1, 31, 9, 0, tzinfo=UTC))

    built = make_subscription(acme, customer, price)

    fresh = _subscriptions().Subscription.objects.get(pk=built.pk)
    assert (fresh.organization_id, fresh.customer_id, fresh.price_id) == (
        acme.pk, customer.pk, price.pk,
    )  # fmt: skip
    assert (fresh.status, fresh.cancel_at_period_end) == ("active", False)
    assert fresh.current_period_start == datetime(2027, 1, 31, 9, 0, tzinfo=UTC)
    assert fresh.current_period_end == datetime(2027, 2, 28, 9, 0, tzinfo=UTC)
    assert fresh.current_period_end > fresh.current_period_start
    assert fresh.billing_anchor_day == 31

