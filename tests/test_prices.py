import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.urls import resolve

from tests.api import client_for
from tests.concurrency import run_scenario
from tests.factories import make_membership, make_org, make_price, make_product
from tests.sql import block_statements
from tests.support import require

pytestmark = pytest.mark.django_db

NOT_FOUND = {"detail": "Not found."}
FORBIDDEN = {"detail": "You do not have permission to perform this action."}
ORG_LOCKED = {"detail": "The organization is being changed by another request. Try again."}
PRICE_LOCKED = {"detail": "The price is being changed by another request. Try again."}
IMMUTABLE = {"detail": "A price cannot be changed after creation; only active can be set to false."}
URL = "/api/orgs/acme/prices/"


def _price_model():
    model = getattr(require("catalog.models"), "Price", None)
    assert model is not None, "Implement catalog.models.Price"
    return model


def _validation():
    return require("catalog.validation")


def _audit_count():
    return require("audit.models").AuditLog.objects.count()


def _acme():
    return make_org(name="Acme", slug="acme")


def _client(org, role="admin"):
    membership = make_membership(organization=org, role=role)
    return membership, client_for(membership.user)


def _url(price, slug="acme"):
    return f"/api/orgs/{slug}/prices/{price.pk}/"


def _invalid_pk(pk):
    return {"product": [f'Invalid pk "{pk}" - object does not exist.']}


def _fields(price):
    return (
        _price_model()
        .objects.filter(pk=price.pk)
        .values(
            "organization_id",
            "product_id",
            "currency",
            "unit_amount",
            "type",
            "interval",
            "interval_count",
            "active",
        )
        .get()
    )


def _price_rows():
    return sorted(_price_model().objects.values_list("id", "product_id", "unit_amount", "active"))


def _body(product, **kw):
    return {"product": product.pk, "currency": "usd", "unit_amount": 1999, "type": "one_off", **kw}


def _usd_price(org, **kw):
    """An active one-off USD price of 1999."""
    kw.setdefault("unit_amount", 1999)
    return make_price(make_product(organization=org, name="Hosting"), **kw)


# --- wiring, model and validation helpers -----------------------------------------------------


def test_price_routes_resolve_with_the_slug():
    for path in (URL, "/api/orgs/acme/prices/7/"):
        assert resolve(path).kwargs["org_slug"] == "acme"
    assert resolve("/api/orgs/acme/prices/7/").kwargs["pk"] == "7"


def test_price_serializer_lists_the_spec_fields():
    serializer = getattr(require("catalog.serializers"), "PriceSerializer", None)
    assert serializer is not None, "Implement catalog.serializers.PriceSerializer"

    assert tuple(serializer.Meta.fields) == (
        "id",
        "product",
        "currency",
        "unit_amount",
        "type",
        "interval",
        "interval_count",
        "active",
    )


def test_database_refuses_interval_that_does_not_match_the_type():
    org = _acme()
    product = make_product(organization=org)
    model = _price_model()
    bad_rows = [
        {"type": "one_off", "interval": "month", "interval_count": None},
        {"type": "one_off", "interval": None, "interval_count": 1},
        {"type": "recurring", "interval": None, "interval_count": 1},
        {"type": "recurring", "interval": "month", "interval_count": 0},
        {"type": "recurring", "interval": "", "interval_count": 1},
        {"type": "one_off", "interval": "", "interval_count": None},
    ]

    for row in bad_rows:
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(
                organization=org, product=product, currency="USD", unit_amount=1, **row
            )

    assert model.objects.count() == 0
    assert "USD" in str(make_price(product))


def test_product_with_a_price_cannot_be_deleted():
    price = make_price()
    product = price.product

    with pytest.raises(ProtectedError), transaction.atomic():
        product.delete()

    assert type(product).objects.filter(pk=product.pk).exists()
    assert _price_model().objects.filter(pk=price.pk).exists()


def test_normalize_currency_upper_cases_three_letters_and_refuses_the_rest():
    validation = _validation()

    assert validation.normalize_currency("usd") == "USD"
    assert validation.normalize_currency("eUr") == "EUR"
    for bad in ("US1", "USDX", "us", "", "U D", "ÜSD"):
        with pytest.raises(DjangoValidationError) as info:
            validation.normalize_currency(bad)
        assert info.value.messages == ["Currency must be a 3-letter code."], bad


@pytest.mark.parametrize(
    ("args", "errors"),
    [
        (("recurring", None, 1), {"interval": ["Required for recurring prices."]}),
        (("recurring", "", 1), {"interval": ["Required for recurring prices."]}),
        (("one_off", "", None), {"interval": ["Must be empty for one-off prices."]}),
        (("recurring", "month", None), {"interval_count": ["Required for recurring prices."]}),
        (("one_off", "month", None), {"interval": ["Must be empty for one-off prices."]}),
        (("one_off", None, 1), {"interval_count": ["Must be empty for one-off prices."]}),
        (
            ("recurring", "month", 0),
            {"interval_count": ["Ensure this value is greater than or equal to 1."]},
        ),
    ],
)
def test_validate_price_fields_refusals(args, errors):
    with pytest.raises(DjangoValidationError) as info:
        _validation().validate_price_fields(*args)

    assert info.value.message_dict == errors


@pytest.mark.parametrize("args", [("one_off", None, None), ("recurring", "year", 3)])
def test_validate_price_fields_accepts_valid_combinations(args):
    assert _validation().validate_price_fields(*args) is None


# --- create -----------------------------------------------------------------------------------


def test_one_off_price_with_lower_case_currency():
    org = _acme()
    beta = make_org(slug="beta")
    product = make_product(organization=org)
    _, client = _client(org)

    response = client.post(URL, _body(product, organization=beta.pk))

    assert response.status_code == 201
    price = _price_model().objects.get()
    assert response.json() == {
        "id": price.pk,
        "product": product.pk,
        "currency": "USD",
        "unit_amount": 1999,
        "type": "one_off",
        "interval": None,
        "interval_count": None,
        "active": True,
    }
    assert _fields(price) == {
        "organization_id": org.pk,
        "product_id": product.pk,
        "currency": "USD",
        "unit_amount": 1999,
        "type": "one_off",
        "interval": None,
        "interval_count": None,
        "active": True,
    }


def test_owner_creates_a_recurring_price():
    org = _acme()
    product = make_product(organization=org)
    _, client = _client(org, role="owner")
    body = {
        "product": product.pk,
        "currency": "EUR",
        "unit_amount": 500,
        "type": "recurring",
        "interval": "month",
        "interval_count": 1,
    }

    response = client.post(URL, body)

    assert response.status_code == 201
    price = _price_model().objects.get()
    assert response.json() == {"id": price.pk, **body, "active": True}
    assert _fields(price)["interval_count"] == 1


@pytest.mark.parametrize(
    ("changes", "errors"),
    [
        ({"currency": "US1"}, {"currency": ["Currency must be a 3-letter code."]}),
        ({"currency": "USDX"}, {"currency": ["Currency must be a 3-letter code."]}),
        ({"currency": ""}, {"currency": ["Currency must be a 3-letter code."]}),
        ({"unit_amount": "10.5"}, {"unit_amount": ["A valid integer is required."]}),
        (
            {"unit_amount": -1},
            {"unit_amount": ["Ensure this value is greater than or equal to 0."]},
        ),
        (
            {"type": "recurring", "interval_count": 1},
            {"interval": ["Required for recurring prices."]},
        ),
        (
            {"type": "recurring", "interval": "month", "interval_count": 0},
            {"interval_count": ["Ensure this value is greater than or equal to 1."]},
        ),
        ({"interval": "month"}, {"interval": ["Must be empty for one-off prices."]}),
        (
            {"type": "recurring", "interval": "", "interval_count": 1},
            {"interval": ['"" is not a valid choice.']},
        ),
        ({"interval": ""}, {"interval": ['"" is not a valid choice.']}),
        (
            {"unit_amount": 2**63},
            {"unit_amount": ["Ensure this value is less than or equal to 9223372036854775807."]},
        ),
        (
            {"type": "recurring", "interval": "month", "interval_count": 2**63},
            {"interval_count": ["Ensure this value is less than or equal to 9223372036854775807."]},
        ),
        # A longer period would end past the last date Python can hold.
        (
            {"type": "recurring", "interval": "month", "interval_count": 1201},
            {"interval_count": ["A billing period cannot be longer than 100 years."]},
        ),
        (
            {"type": "recurring", "interval": "year", "interval_count": 101},
            {"interval_count": ["A billing period cannot be longer than 100 years."]},
        ),
    ],
    ids=repr,
)
def test_invalid_create_is_refused_with_the_field_error(changes, errors):
    org = _acme()
    product = make_product(organization=org)
    _, client = _client(org)

    response = client.post(URL, _body(product, **changes))

    assert response.status_code == 400
    assert response.json() == errors
    assert _price_model().objects.count() == 0


@pytest.mark.parametrize(("interval", "longest"), [("month", 1200), ("year", 100)])
def test_create_accepts_the_largest_allowed_values(interval, longest):
    org = _acme()
    product = make_product(organization=org)
    _, client = _client(org)
    largest = 2**63 - 1

    response = client.post(
        URL,
        _body(
            product,
            unit_amount=largest,
            type="recurring",
            interval=interval,
            interval_count=longest,
        ),
    )

    assert response.status_code == 201
    price = _price_model().objects.get()
    assert (price.unit_amount, price.interval_count) == (largest, longest)


def test_product_of_another_organization_or_unknown_is_invalid_pk():
    org = _acme()
    beta = make_org(slug="beta")
    beta_product = make_product(organization=beta)
    admin, client = _client(org)
    make_membership(user=admin.user, organization=beta, role="admin")
    unknown_id = beta_product.pk + 1000

    foreign = client.post(URL, _body(beta_product))
    unknown = client.post(URL, {**_body(beta_product), "product": unknown_id})

    assert foreign.status_code == 400
    assert foreign.json() == _invalid_pk(beta_product.pk)
    assert unknown.status_code == 400
    assert unknown.json() == _invalid_pk(unknown_id)
    assert _price_model().objects.count() == 0


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_member_and_viewer_create_is_refused(role):
    org = _acme()
    product = make_product(organization=org)
    _, client = _client(org, role=role)

    response = client.post(URL, _body(product))

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _price_model().objects.count() == 0


# --- tenant scoping ---------------------------------------------------------------------------


def test_other_organizations_price_is_not_found_through_own_slug():
    org = _acme()
    beta = make_org(slug="beta")
    beta_price = make_price(make_product(organization=beta))
    member, member_client = _client(org, role="member")
    make_membership(user=member.user, organization=beta, role="member")
    admin, admin_client = _client(org)
    make_membership(user=admin.user, organization=beta, role="admin")
    audit_before = _audit_count()

    foreign = member_client.get(_url(beta_price))
    unknown = member_client.get(f"{URL}{beta_price.pk + 1000}/")
    foreign_patch = admin_client.patch(_url(beta_price), {"active": False})

    assert foreign.status_code == 404
    assert foreign.json() == NOT_FOUND
    assert foreign.content == unknown.content
    assert foreign_patch.status_code == 404
    assert foreign_patch.content == unknown.content
    assert _fields(beta_price)["active"] is True
    assert _audit_count() == audit_before


def test_list_never_mixes_organizations():
    org = _acme()
    beta = make_org(slug="beta")
    acme_price = make_price(make_product(organization=org))
    make_price(make_product(organization=beta))
    member, client = _client(org, role="member")
    make_membership(user=member.user, organization=beta, role="member")

    response = client.get(URL)

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert (body["next"], body["previous"]) == (None, None)
    assert [row["id"] for row in body["results"]] == [acme_price.pk]
    assert body["results"][0]["currency"] == "USD"


# --- PATCH ------------------------------------------------------------------------------------


def test_admin_deactivates_a_price():
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)

    response = client.patch(_url(price), {"active": False})

    assert response.status_code == 200
    assert response.json() == {
        "id": price.pk,
        "product": price.product_id,
        "currency": "USD",
        "unit_amount": 1999,
        "type": "one_off",
        "interval": None,
        "interval_count": None,
        "active": False,
    }
    assert _fields(price)["active"] is False
    assert client.get(_url(price)).json() == response.json()


@pytest.mark.parametrize(
    "body",
    [
        {"unit_amount": 2500},
        {"unit_amount": -1},
        {"currency": "US1"},
        {"currency": "EUR", "active": False},
        {"interval_count": 0},
        {"interval": "month"},
        {"type": "recurring"},
        {"unit_amount": 1999.5},
        {"unit_amount": 1999.5, "active": False},
        {"unit_amount": True, "active": False},
        {"unit_amount": 2**63, "active": False},
        {"interval": "", "active": False},
    ],
    ids=repr,
)
def test_change_to_another_field_is_refused(body):
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)
    before = _fields(price)
    audit_before = _audit_count()

    response = client.patch(_url(price), body)

    assert response.status_code == 400
    assert response.json() == IMMUTABLE
    assert _fields(price) == before
    assert before["active"] is True and before["unit_amount"] == 1999
    assert _audit_count() == audit_before


@pytest.mark.parametrize(
    "body",
    [
        {"currency": "usd", "unit_amount": 1999, "active": False},
        {"unit_amount": "1999.0", "active": False},
        {"type": "one_off", "interval": None, "interval_count": None, "active": False},
        {"id": 999999, "organization": 999999, "active": False},
    ],
    ids=repr,
)
def test_value_equal_after_parsing_is_not_a_change(body):
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)

    response = client.patch(_url(price), body)

    assert response.status_code == 200, response.content
    data = response.json()
    assert (data["id"], data["currency"], data["unit_amount"]) == (price.pk, "USD", 1999)
    assert data["active"] is False
    after = _fields(price)
    assert (after["organization_id"], after["currency"], after["unit_amount"]) == (
        org.pk,
        "USD",
        1999,
    )
    assert after["active"] is False


def test_recurring_price_patch_compares_parsed_interval_fields():
    org = _acme()
    price = make_price(
        make_product(organization=org),
        currency="EUR",
        unit_amount=500,
        type="recurring",
        interval="month",
        interval_count=1,
    )
    _, client = _client(org)

    changed = client.patch(_url(price), {"interval": "year", "active": False})
    count_changed = client.patch(_url(price), {"interval_count": None, "active": False})
    same = client.patch(
        _url(price),
        {"type": "recurring", "interval": "month", "interval_count": "1", "active": False},
    )

    for response in (changed, count_changed):
        assert response.status_code == 400
        assert response.json() == IMMUTABLE
    assert same.status_code == 200, same.content
    assert same.json()["active"] is False
    assert _fields(price)["interval"] == "month"


def test_invalid_active_value_gets_the_boolean_error():
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)

    response = client.patch(_url(price), {"active": "maybe"})

    assert response.status_code == 400
    assert response.json() == {"active": ["Must be a valid boolean."]}
    assert _fields(price)["active"] is True


@pytest.mark.parametrize(
    ("body", "type_name"), [(5, "int"), ("active", "str"), (["active"], "list")], ids=repr
)
def test_patch_body_that_is_not_an_object_is_refused(body, type_name):
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)
    before = _fields(price)
    audit_before = _audit_count()

    response = client.patch(_url(price), body, format="json")

    assert response.status_code == 400
    assert response.json() == {
        "non_field_errors": [f"Invalid data. Expected a dictionary, but got {type_name}."]
    }
    assert _fields(price) == before
    assert _audit_count() == audit_before


def test_product_sent_on_patch_is_never_looked_up():
    org = _acme()
    beta = make_org(slug="beta")
    price = _usd_price(org)
    other_acme = make_product(organization=org)
    beta_product = make_product(organization=beta)
    admin, client = _client(org)
    make_membership(user=admin.user, organization=beta, role="admin")
    before = _fields(price)

    responses = [
        client.patch(_url(price), {"product": product_id})
        for product_id in (other_acme.pk, beta_product.pk, beta_product.pk + 1000)
    ]
    same = client.patch(_url(price), {"product": price.product_id})

    for response in responses:
        assert response.status_code == 400
        assert response.json() == IMMUTABLE
    assert _fields(price) == before
    assert same.status_code == 200
    assert same.json()["product"] == price.product_id


def test_reactivating_is_refused_and_active_true_on_active_price_is_not_a_change():
    org = _acme()
    inactive = _usd_price(org, active=False)
    active = _usd_price(org)
    _, client = _client(org)
    audit_before = _audit_count()

    reactivate = client.patch(_url(inactive), {"active": True})
    keep_active = client.patch(_url(active), {"active": True})

    assert reactivate.status_code == 400
    assert reactivate.json() == IMMUTABLE
    assert _fields(inactive)["active"] is False
    assert keep_active.status_code == 200
    assert keep_active.json()["active"] is True
    assert _audit_count() == audit_before


def test_deactivating_an_inactive_price_writes_no_row():
    org = _acme()
    price = _usd_price(org, active=False)
    _, client = _client(org)
    audit_before = _audit_count()

    response = client.patch(_url(price), {"active": False})

    assert response.status_code == 200
    assert response.json()["active"] is False
    assert _audit_count() == audit_before


@pytest.mark.parametrize(("role", "status"), [("owner", 405), ("admin", 405), ("member", 403)])
def test_delete_is_not_offered(role, status):
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org, role=role)
    before = _fields(price)

    response = client.delete(_url(price))

    assert response.status_code == status
    expected = {"detail": 'Method "DELETE" not allowed.'} if status == 405 else FORBIDDEN
    assert response.json() == expected
    assert _fields(price) == before


def test_member_patch_is_refused():
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org, role="member")

    response = client.patch(_url(price), {"active": False})

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _fields(price)["active"] is True


# --- audit rows -------------------------------------------------------------------------------


def test_deactivating_writes_one_price_deactivated_row():
    org = _acme()
    price = _usd_price(org)
    admin, client = _client(org)
    audit_before = _audit_count()

    response = client.patch(_url(price), {"active": False})

    assert response.status_code == 200
    assert _audit_count() == audit_before + 1
    rows = list(
        require("audit.models")
        .AuditLog.objects.filter(action="price.deactivated")
        .values(
            "organization_id",
            "actor_id",
            "object_type",
            "object_id",
            "from_state",
            "to_state",
            "data",
        )
    )
    assert rows == [
        {
            "organization_id": org.pk,
            "actor_id": admin.user.pk,
            "object_type": "price",
            "object_id": price.pk,
            "from_state": "active",
            "to_state": "inactive",
            "data": response.json(),
        }
    ]


def test_unaudited_and_refused_changes_write_nothing():
    org = _acme()
    _, member_client = _client(org, role="member")
    _, admin_client = _client(org)
    audit_before = _audit_count()

    customer = member_client.post(
        "/api/orgs/acme/customers/", {"name": "Buyer", "email": "buyer@example.com"}
    )
    renamed = member_client.patch(
        f"/api/orgs/acme/customers/{customer.json()['id']}/", {"name": "New Name"}
    )
    product = admin_client.post("/api/orgs/acme/products/", {"name": "Hosting"})
    product_id = product.json()["id"]
    price = admin_client.post(
        URL, {"product": product_id, "currency": "usd", "unit_amount": 1999, "type": "one_off"}
    )
    refused = admin_client.patch(f"{URL}{price.json()['id']}/", {"unit_amount": 2500})

    assert [r.status_code for r in (customer, renamed, product, price, refused)] == [
        201,
        200,
        201,
        201,
        400,
    ]
    assert _audit_count() == audit_before


# --- fresh read and lock conflict -------------------------------------------------------------


def _install_hook(monkeypatch, point, action):
    hooks = require("tenancy.hooks")
    calls = []

    def hook(name, **context):
        calls.append(name)
        if name == point:
            action()

    monkeypatch.setattr(hooks, "before_transaction", hook)
    return calls


def _demote(membership):
    return lambda: type(membership).objects.filter(pk=membership.pk).update(role="member")


def test_admin_lowered_to_member_before_create_is_rechecked(monkeypatch):
    org = _acme()
    product = make_product(organization=org)
    admin, client = _client(org)
    audit_before = _audit_count()
    calls = _install_hook(monkeypatch, "catalog.create_price", _demote(admin))

    response = client.post(URL, _body(product))

    assert calls == ["catalog.create_price"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _price_model().objects.count() == 0
    assert _audit_count() == audit_before


def test_admin_lowered_to_member_before_patch_is_rechecked(monkeypatch):
    org = _acme()
    price = _usd_price(org)
    admin, client = _client(org)
    before = _fields(price)
    audit_before = _audit_count()
    calls = _install_hook(monkeypatch, "catalog.update_price", _demote(admin))

    response = client.patch(_url(price), {"active": False})

    assert calls == ["catalog.update_price"]
    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert _fields(price) == before
    assert _audit_count() == audit_before


def test_product_deleted_before_create_gets_invalid_pk(monkeypatch):
    org = _acme()
    product = make_product(organization=org)
    product_id = product.pk
    _, client = _client(org)
    _install_hook(
        monkeypatch,
        "catalog.create_price",
        lambda: type(product).objects.filter(pk=product_id).delete(),
    )

    response = client.post(URL, _body(product))

    assert response.status_code == 400
    assert response.json() == _invalid_pk(product_id)
    assert _price_model().objects.count() == 0


def test_price_deleted_before_patch_gets_404(monkeypatch):
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)
    audit_before = _audit_count()
    _install_hook(
        monkeypatch,
        "catalog.update_price",
        lambda: _price_model().objects.filter(pk=price.pk).delete(),
    )

    response = client.patch(_url(price), {"active": False})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert _audit_count() == audit_before


def test_write_lock_not_taken_in_time_gets_409(monkeypatch):
    locking = require("tenancy.locking")
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)
    rows_before = _price_rows()
    audit_before = _audit_count()

    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    created = client.post(URL, _body(price.product))
    edited = client.patch(_url(price), {"active": False})

    assert created.status_code == 409
    assert created.json() == ORG_LOCKED
    assert edited.status_code == 409
    assert edited.json() == PRICE_LOCKED
    assert _price_rows() == rows_before
    assert _fields(price)["active"] is True
    assert _audit_count() == audit_before


def test_create_locks_the_organization_and_patch_locks_the_price_before_re_reads():
    org = _acme()
    price = _usd_price(org)
    _, client = _client(org)

    with CaptureQueriesContext(connection) as create_ctx:
        created = client.post(URL, _body(price.product))
    with CaptureQueriesContext(connection) as patch_ctx:
        edited = client.patch(_url(price), {"active": False})

    assert created.status_code == 201
    assert edited.status_code == 200
    create_block = block_statements(create_ctx)
    patch_block = block_statements(patch_ctx)
    assert create_block[0].startswith('UPDATE "tenancy_organization"'), create_block[:3]
    assert patch_block[0].startswith('UPDATE "catalog_price"'), patch_block[:3]
    for block in (create_block, patch_block):
        assert any(
            sql.startswith("SELECT") and '"tenancy_membership"' in sql for sql in block[1:]
        ), block
    assert any(
        sql.startswith("SELECT") and '"catalog_product"' in sql for sql in create_block[1:]
    ), create_block
    assert any(sql.startswith("SELECT") and '"catalog_price"' in sql for sql in patch_block[1:]), (
        patch_block
    )


# --- concurrency ------------------------------------------------------------------------------


def test_two_deactivations_at_the_same_time(tmp_path):
    result = run_scenario("catalog.concurrent_price_deactivate", tmp_path)

    assert result["db_name"] == str(tmp_path / "db.sqlite3")
    assert [r["status"] for r in result["responses"]] == [200, 200], result["responses"]
    for response in result["responses"]:
        assert response["body"]["active"] is False
    assert result["deactivated_rows"] == [{"from_state": "active", "to_state": "inactive"}]
    assert result["active"] is False
    assert result["unit_amount"] == 1999


@pytest.mark.parametrize(
    ("interval", "too_long", "longest"), [("month", 1201, 1200), ("year", 101, 100)]
)
def test_periods_over_100_years_are_refused_by_the_database(interval, too_long, longest):
    product = make_product(organization=_acme())
    recurring = {"type": "recurring", "interval": interval}

    with pytest.raises(IntegrityError), transaction.atomic():
        make_price(product, interval_count=too_long, **recurring)
    price = make_price(product, interval_count=longest, **recurring)

    assert _fields(price)["interval_count"] == longest
