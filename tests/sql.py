"""Helpers for asserting on captured SQL."""

from django.test.utils import CaptureQueriesContext

_MARKERS = ("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT", "BEGIN")


def block_statements(ctx: CaptureQueriesContext) -> list[str]:
    """The statements of the first transaction block in `ctx`, without its markers.

    pytest-django's outer transaction turns a service's `atomic()` into a savepoint, so the
    slice runs from the first `SAVEPOINT` to its matching `RELEASE SAVEPOINT`. After a `BEGIN`
    it runs to the end. Reads the request makes before the block fall outside it.
    """
    sqls = [query["sql"] for query in ctx.captured_queries]
    start = next((i for i, sql in enumerate(sqls) if sql.startswith(("SAVEPOINT", "BEGIN"))), None)
    if start is None:
        return []
    end = len(sqls)
    if sqls[start].startswith("SAVEPOINT"):
        name = sqls[start].split(None, 1)[1]
        end = next(
            (i for i in range(start + 1, end) if sqls[i] == f"RELEASE SAVEPOINT {name}"), end
        )
    return [sql for sql in sqls[start + 1 : end] if not sql.startswith(_MARKERS)]
