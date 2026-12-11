"""Edge cases that pin behaviour mutation testing found unchecked."""

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests.api import client_for
from tests.factories import (
    make_customer,
    make_membership,
    make_org,
    make_price,
    make_product,
    make_user,
)
from tests.support import require

pytestmark = pytest.mark.django_db

PRICE_ADD = "/admin/catalog/price/add/"
INTEGER_INVALID = "A valid integer is required."
EMPTY_PAGE = {"count": 0, "next": None, "previous": None, "results": []}


def _acme():
    return make_org(name="Acme", slug="acme")


def _audit_log():
    return require("audit.models").AuditLog


# --- audit log object_id filter bound ---------------------------------------------------------


def test_object_id_bound_is_the_largest_id_the_column_stores():
    filters = require("audit.filters")
    field = _audit_log()._meta.get_field("object_id")
    _, column_max = connection.ops.integer_field_range(field.get_internal_type())

    assert filters.MAX_OBJECT_ID == column_max == 2**63 - 1


@pytest.mark.parametrize("value", [2**63, 2**63 + 1])
def test_object_id_one_past_the_largest_stored_integer_gives_an_empty_page(value):
    org = _acme()
    owner = make_membership(organization=org, role="owner").user
    _audit_log().objects.create(
        organization=org, actor=None, action="x", object_type="customer", object_id=1, data={}
    )

    response = client_for(owner).get(f"/api/orgs/acme/audit-log/?object_id={value}")

    assert response.status_code == 200
    assert response.json() == EMPTY_PAGE


# --- record_event and the membership recorder take keywords -----------------------------------


def test_record_event_accepts_every_argument_by_keyword():
    record_event = require("audit.services").record_event
    membership = make_membership(role="viewer")
    actor = make_user()

    entry = record_event(
        organization=membership.organization,
        actor=actor,
        action="membership.created",
        obj=membership,
        from_state=None,
        to_state="viewer",
        data={"role": "viewer"},
    )

    assert entry.object_id == membership.pk
    assert (entry.actor_id, entry.to_state) == (actor.pk, "viewer")


def test_record_event_refuses_object_id_by_position():
    record_event = require("audit.services").record_event
    membership = make_membership(role="viewer")
    count = _audit_log().objects.count()

    with pytest.raises(TypeError):
        record_event(
            membership.organization, None, "membership.deleted", membership, "viewer", None, {}, 99
        )

    assert _audit_log().objects.count() == count


def test_audit_membership_updated_accepts_keywords():
    services = require("tenancy.services")
    membership = make_membership(role="admin")
    actor = make_user()

    entry = services.audit_membership_updated(membership=membership, actor=actor, old_role="member")

    assert entry.action == "membership.updated"
    assert (entry.from_state, entry.to_state) == ("member", "admin")
    assert entry.object_id == membership.pk


def test_audit_membership_updated_refuses_old_role_by_position():
    services = require("tenancy.services")
    membership = make_membership(role="admin")
    count = _audit_log().objects.count()

    with pytest.raises(TypeError):
        services.audit_membership_updated(membership, make_user(), "member")

    assert _audit_log().objects.count() == count


# --- price admin --------------------------------------------------------------------------------


@pytest.fixture
def admin_client():
    client = Client()
    client.force_login(make_user(username="root", is_staff=True, is_superuser=True))
    return client


def _price_add_data(org, product, **overrides):
    data = {
        "organization": str(org.pk),
        "product": str(product.pk),
        "currency": "USD",
        "unit_amount": "500",
        "type": "recurring",
        "interval": "month",
        "interval_count": "1",
        "active": "on",
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"interval_count": "abc"}, "interval_count"),
        ({"type": "bogus"}, "type"),
        ({"interval": "week"}, "interval"),
    ],
)
def test_price_add_with_an_unparsable_interval_field_is_a_form_error(
    admin_client, overrides, field
):
    org = _acme()
    product = make_product(organization=org)
    price_model = require("catalog.models").Price

    response = admin_client.post(PRICE_ADD, _price_add_data(org, product, **overrides))

    assert response.status_code == 200
    errors = response.context["adminform"].form.errors
    assert field in errors
    assert price_model.objects.count() == 0


def test_price_add_with_a_non_integer_interval_count_gets_the_api_message(admin_client):
    org = _acme()
    product = make_product(organization=org)

    response = admin_client.post(PRICE_ADD, _price_add_data(org, product, interval_count="abc"))

    assert response.status_code == 200
    assert response.context["adminform"].form.errors["interval_count"] == [INTEGER_INVALID]


def test_staff_with_only_add_price_permission_opens_the_add_page():
    staff = make_user(is_staff=True)
    staff.user_permissions.add(
        Permission.objects.get(content_type__app_label="catalog", codename="add_price")
    )
    client = Client()
    client.force_login(staff)

    page = client.get(PRICE_ADD)

    assert page.status_code == 200
    assert "currency" in page.context["adminform"].form.fields
    assert "unit_amount" in page.context["adminform"].form.fields


def test_price_change_page_shows_every_other_field_read_only(admin_client):
    org = _acme()
    price = make_price(product=make_product(organization=org), unit_amount=4321)

    page = admin_client.get(f"/admin/catalog/price/{price.pk}/change/")

    assert page.status_code == 200
    assert set(page.context["adminform"].readonly_fields) == {
        "organization",
        "product",
        "currency",
        "unit_amount",
        "type",
        "interval",
        "interval_count",
    }
    assert "4321" in page.content.decode()


# --- product PATCH that changes nothing -------------------------------------------------------


def _name_writes(ctx):
    """UPDATEs that write the product's name; the row lock is an UPDATE that only sets id."""
    return [
        q["sql"]
        for q in ctx.captured_queries
        if q["sql"].startswith('UPDATE "catalog_product" SET "name"')
    ]


def test_patch_sending_the_stored_name_writes_no_product_update():
    org = _acme()
    admin = make_membership(organization=org, role="admin").user
    product = make_product(organization=org, name="Widget", active=True)
    client = client_for(admin)

    with CaptureQueriesContext(connection) as ctx:
        response = client.patch(
            f"/api/orgs/acme/products/{product.pk}/",
            {"name": "Widget", "active": True},
            format="json",
        )

    assert response.status_code == 200, response.content
    assert response.json()["name"] == "Widget"
    updates = _name_writes(ctx)
    assert updates == []
    assert _audit_log().objects.count() == 0


def test_patch_with_a_new_name_writes_one_product_update():
    org = _acme()
    admin = make_membership(organization=org, role="admin").user
    product = make_product(organization=org, name="Widget", active=True)
    client = client_for(admin)

    with CaptureQueriesContext(connection) as ctx:
        response = client.patch(
            f"/api/orgs/acme/products/{product.pk}/", {"name": "Gadget"}, format="json"
        )

    assert response.status_code == 200, response.content
    updates = _name_writes(ctx)
    assert len(updates) == 1
    assert require("catalog.models").Product.objects.get(pk=product.pk).name == "Gadget"


# --- customer list action matched by name -----------------------------------------------------


def test_list_action_hides_archived_whatever_string_object_names_it():
    CustomerViewSet = require("customers.views").CustomerViewSet
    org = _acme()
    viewer = make_membership(organization=org, role="viewer").user
    active = make_customer(organization=org, email="a@example.com")
    make_customer(organization=org, email="b@example.com", archived_at=timezone.now())
    # An action name built at run time is equal to, but not the same object as, "list".
    action_name = "".join(["li", "st"])
    view = CustomerViewSet.as_view({"get": action_name})
    request = APIRequestFactory().get("/api/orgs/acme/customers/")
    force_authenticate(request, user=viewer)

    response = view(request, org_slug="acme")

    assert response.status_code == 200
    assert [c["id"] for c in response.data["results"]] == [active.pk]
