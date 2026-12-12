import pytest
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from tests.factories import make_membership, make_org, make_user
from tests.support import require


def test_role_values_and_ranks():
    roles = require("tenancy.roles")

    assert {r.value for r in roles.Role} == {"owner", "admin", "member", "viewer"}
    assert roles.Role.OWNER == "owner"
    assert roles.Role.VIEWER == "viewer"
    assert roles.ROLE_RANK == {"viewer": 0, "member": 1, "admin": 2, "owner": 3}


def test_role_at_least_follows_the_rank_order():
    roles = require("tenancy.roles")
    order = ["viewer", "member", "admin", "owner"]

    for i, role in enumerate(order):
        for j, minimum in enumerate(order):
            assert roles.role_at_least(role, minimum) is (i >= j), (role, minimum)


@pytest.mark.django_db
def test_duplicate_membership_is_refused_by_the_database():
    membership = make_membership(role="member")
    membership_model = type(membership)

    with pytest.raises(IntegrityError), transaction.atomic():
        membership_model.objects.create(
            user=membership.user, organization=membership.organization, role="viewer"
        )

    assert membership_model.objects.filter(user=membership.user).count() == 1


@pytest.mark.django_db
def test_user_with_a_membership_cannot_be_deleted():
    user = make_user()
    membership = make_membership(user=user)

    with pytest.raises(ProtectedError), transaction.atomic():
        user.delete()

    assert type(user).objects.filter(pk=user.pk).exists()
    assert type(membership).objects.filter(pk=membership.pk).exists()


@pytest.mark.django_db
def test_organization_with_a_membership_cannot_be_deleted():
    org = make_org()
    membership = make_membership(organization=org)

    with pytest.raises(ProtectedError), transaction.atomic():
        org.delete()

    assert type(org).objects.filter(pk=org.pk).exists()
    assert type(membership).objects.filter(pk=membership.pk).exists()


@pytest.mark.django_db
def test_payment_terms_above_100_years_are_refused_by_the_database():
    # Writes that skip validation, like `update`, still cannot store a value whose due
    # date would overflow.
    org = make_org(payment_terms_days=30)
    org_model = type(org)

    with pytest.raises(IntegrityError), transaction.atomic():
        org_model.objects.filter(pk=org.pk).update(payment_terms_days=36501)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_org(slug="other", payment_terms_days=36501)
    org_model.objects.filter(pk=org.pk).update(payment_terms_days=36500)

    org.refresh_from_db()
    assert org.payment_terms_days == 36500
