"""SQLite's database write lock, taken by updating a row to its own values.

SQLite has no row locks and Django opens deferred transactions, so a guarded change takes the
write lock with its first statement and only then re-reads what it checks.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import OperationalError
from django.db.models import F, Model

from tenancy.exceptions import Conflict

ORGANIZATION_LOCKED = "The organization is being changed by another request. Try again."


def lock_row(model: type[Model], pk: int) -> int:
    """Take the write lock; returns the number of rows matched (0 still takes the lock)."""
    attname = model._meta.pk.attname
    return model.objects.filter(pk=pk).update(**{attname: F(attname)})


def is_database_locked(exc: BaseException) -> bool:
    return isinstance(exc, OperationalError) and "database is locked" in str(exc)


@contextmanager
def api_lock_conflict(detail: str) -> Iterator[None]:
    """Turn a lock that could not be taken in time into a 409; other errors pass through."""
    try:
        yield
    except OperationalError as exc:
        if is_database_locked(exc):
            raise Conflict(detail) from exc
        raise
