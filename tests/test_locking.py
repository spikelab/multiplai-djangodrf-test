"""The write-lock helpers shared by every guarded change."""

import pytest
from django.db import OperationalError

from tests.factories import make_org
from tests.support import require


def _locking():
    return require("tenancy.locking")


@pytest.mark.django_db
def test_lock_row_updates_the_row_to_its_own_values():
    locking = _locking()
    org = make_org(name="Acme", slug="acme", payment_terms_days=17)
    created_at = org.created_at

    assert locking.lock_row(type(org), org.pk) == 1
    assert locking.lock_row(type(org), org.pk + 1000) == 0

    org.refresh_from_db()
    assert (org.name, org.slug, org.payment_terms_days, org.created_at) == (
        "Acme", "acme", 17, created_at,
    )


def test_is_database_locked_matches_only_the_locked_operational_error():
    locking = _locking()

    assert locking.is_database_locked(OperationalError("database is locked")) is True
    assert locking.is_database_locked(OperationalError("disk I/O error")) is False
    assert locking.is_database_locked(RuntimeError("database is locked")) is False


def test_api_lock_conflict_converts_only_a_locked_database_to_409():
    locking = _locking()
    conflict = require("tenancy.exceptions").Conflict
    detail = "The organization is being changed by another request. Try again."

    with pytest.raises(conflict) as caught, locking.api_lock_conflict(detail):
        raise OperationalError("database is locked")
    assert caught.value.status_code == 409
    assert caught.value.default_code == "conflict"
    assert str(caught.value.detail) == detail

    with pytest.raises(OperationalError, match="disk I/O error"), locking.api_lock_conflict(
        detail
    ):
        raise OperationalError("disk I/O error")


def test_bad_request_is_a_400_api_exception():
    bad_request = require("tenancy.exceptions").BadRequest

    error = bad_request("Nope.")

    assert error.status_code == 400
    assert str(error.detail) == "Nope."
