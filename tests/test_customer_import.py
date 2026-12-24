"""The customer CSV import: `POST customers/import/` and `manage.py import_customers`."""

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from customers import csv_import
from customers.management.commands.import_customers import Command
from customers.models import Customer
from tenancy import hooks, locking
from tenancy.models import Membership
from tests.api import client_for
from tests.factories import make_customer, make_membership, make_org
from tests.sql import block_statements

pytestmark = pytest.mark.django_db

URL = "/api/orgs/acme/customers/import/"
LIST = "/api/orgs/acme/customers/"
TWO_ROWS = "name,email\nAna,ana@example.com\nBo,bo@example.com\n"
BAD_LINE_3 = "name,email\nAna,ana@example.com\nBo,not-an-email\n"


@pytest.fixture
def org():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def client(org):
    return client_for(make_membership(organization=org, role="member").user)


def _post(client, text):
    return client.post(URL, {"csv": text})


def _counts(created=0, updated=0, unchanged=0):
    return {"created": created, "updated": updated, "unchanged": unchanged}


def _listed(client):
    return [(c["name"], c["email"]) for c in client.get(LIST).json()["results"]]


def _stored():
    return list(Customer.objects.order_by("id").values_list("name", "email"))


def _assert_refused(response, *lines):
    assert response.status_code == 400, response.content
    assert set(response.json()) == {"errors"}
    errors = response.json()["errors"]
    assert [error["line"] for error in errors] == list(lines)
    assert all(error["message"] for error in errors)
    return [error["message"] for error in errors]


# --- API scenarios ----------------------------------------------------------------------------


def test_new_customers_are_created(client):
    response = _post(client, TWO_ROWS)

    assert response.status_code == 200
    assert response.json() == _counts(created=2)
    assert _listed(client) == [("Ana", "ana@example.com"), ("Bo", "bo@example.com")]


def test_the_same_file_twice_changes_nothing(client):
    _post(client, TWO_ROWS)
    before = list(Customer.objects.order_by("id").values())

    response = _post(client, TWO_ROWS)

    assert response.status_code == 200
    assert response.json() == _counts(unchanged=2)
    assert _listed(client) == [("Ana", "ana@example.com"), ("Bo", "bo@example.com")]
    assert list(Customer.objects.order_by("id").values()) == before


def test_a_new_name_updates_the_customer_with_that_email(org, client):
    customer = make_customer(organization=org, name="Ana", email="ana@example.com")

    response = _post(client, "name,email\nAna Maria,ANA@Example.com\n")

    assert response.status_code == 200
    assert response.json() == _counts(updated=1)
    customer.refresh_from_db()
    assert (customer.name, customer.email) == ("Ana Maria", "ana@example.com")
    assert Customer.objects.count() == 1


def test_a_viewer_may_not_import(org):
    viewer = client_for(make_membership(organization=org, role="viewer").user)

    response = _post(viewer, TWO_ROWS)

    assert response.status_code == 403
    assert _stored() == []


def test_one_bad_row_saves_nothing(client):
    _assert_refused(_post(client, BAD_LINE_3), 3)

    assert _listed(client) == []


def test_an_email_repeated_in_the_file(client):
    response = _post(client, "name,email\nBo,bo@example.com\nBob,BO@example.com\n")

    _assert_refused(response, 3)
    assert _stored() == []


def test_an_archived_customers_email(org, client):
    archived_at = timezone.now()
    customer = make_customer(
        organization=org, name="Old", email="old@example.com", archived_at=archived_at
    )
    client.raise_request_exception = False  # a crash is answered with a 500, as in production

    response = _post(client, "name,email\nNew,OLD@example.com\nBo,bo@example.com\n")

    assert "archived" in _assert_refused(response, 2)[0]
    customer.refresh_from_db()
    assert (customer.name, customer.archived_at) == ("Old", archived_at)
    assert Customer.objects.count() == 1


def test_an_archived_customers_email_is_reported_with_the_rows_other_problems(org, client):
    make_customer(organization=org, email="old@example.com", archived_at=timezone.now())

    messages = _assert_refused(_post(client, "name,email\n,old@example.com\nBo,nope\n"), 2, 3)

    assert "name:" in messages[0] and "archived" in messages[0]


# --- which rows are invalid -------------------------------------------------------------------


@pytest.mark.parametrize(
    "row",
    [
        ",ana@example.com",
        "   ,ana@example.com",
        "Ana,",
        "Ana",
        "Ana,ana@example.com,extra",
        "x" * 201 + ",ana@example.com",
        "Ana,ana\u00e9@example.com",
        'Ana,"ana@example.com',
        '"Ana"x,ana@example.com',
    ],
)
def test_an_invalid_row_is_one_error_and_saves_nothing(client, row):
    _assert_refused(_post(client, f"name,email\nBo,bo@example.com\n{row}"), 3)

    assert _stored() == []


def test_every_invalid_row_is_reported_once_and_in_order(client):
    text = "name,email\n,nope\n,old@example\nAna,ana@example.com\nBo\n,ANA@example.com\n"

    messages = _assert_refused(_post(client, text), 2, 3, 5, 6)

    assert "name:" in messages[0] and "email:" in messages[0]
    assert "name:" in messages[1] and "email:" in messages[1]
    assert "already on line 4" in messages[3]
    assert not Customer.objects.exists()


def test_an_email_first_seen_on_an_invalid_row_is_still_a_repeat(client):
    _assert_refused(_post(client, "name,email\n,bo@example.com\nBo,bo@example.com\n"), 2, 3)


def test_non_ascii_emails_match_regardless_of_case(org, client):
    customer = make_customer(organization=org, name="Old", email="a@b\u00fccher.de")

    updated = _post(client, "name,email\nNew,A@B\u00dcCHER.de\n")
    repeated = _post(client, "name,email\nX,x@b\u00fccher.de\nY,x@B\u00dcCHER.de\n")

    assert updated.json() == _counts(updated=1)
    _assert_refused(repeated, 3)
    customer.refresh_from_db()
    assert customer.name == "New"


@pytest.mark.parametrize(
    "text", [" ", "\nname,email\n", "Ana,ana@example.com\n", "email,name\n", "name;email\n", '"na']
)
def test_a_missing_header_is_an_error_on_line_1(client, text):
    _assert_refused(_post(client, text), 1)
    assert _stored() == []


@pytest.mark.parametrize("body", [{}, {"csv": ""}, {"csv": None}, {"csv": ["x"]}, ["x"]])
def test_a_body_without_csv_text_is_a_400(client, body):
    assert client.post(URL, body).status_code == 400


# --- reading the file -------------------------------------------------------------------------


def test_a_header_alone_imports_nothing(client):
    response = _post(client, "name,email")

    assert response.status_code == 200
    assert response.json() == _counts()


def test_quoted_cells_blank_lines_and_spaces(client):
    response = _post(client, 'name,email\n\n"Diaz, Ana", ana@example.com \n\n')

    assert response.json() == _counts(created=1)
    assert _stored() == [("Diaz, Ana", "ana@example.com")]


@pytest.mark.parametrize("header", ["name,email", '"name","email"'])
def test_a_byte_order_mark_is_skipped_by_the_api(client, header):
    response = _post(client, f"\ufeff{header}\r\nAna,ana@example.com\r\n")

    assert (response.status_code, response.json()) == (200, _counts(created=1))
    assert _stored() == [("Ana", "ana@example.com")]


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_errors_name_the_line_a_row_starts_on(client, end):
    lines = ["name,email", "", '"Ana', 'Maria",ana@example.com', '"Bo', 'B",nope', "Cy,nope"]

    _assert_refused(_post(client, end.join(lines)), 5, 7)


def test_created_updated_and_unchanged_together_across_batches(org, client):
    size = csv_import.WRITE_BATCH_SIZE + 10
    Customer.objects.bulk_create(
        Customer(organization=org, name="Old", email=f"{kind}{n}@example.com")
        for kind in ("same", "changed")
        for n in range(size)
    )
    rows = [f"Old,same{n}@example.com" for n in range(size)]
    rows += [f"New {n},changed{n}@example.com" for n in range(size)]
    rows += [f"New {n},new{n}@example.com" for n in range(size)]
    text = "\n".join(["name,email", *rows])

    assert _post(client, text).json() == _counts(size, size, size)
    assert _post(client, text).json() == _counts(unchanged=3 * size)
    assert sorted(_stored()) == sorted(tuple(row.split(",")) for row in rows)


# --- tenancy, permissions and locking ---------------------------------------------------------


def test_a_non_member_gets_404(org):
    outsider = client_for(make_membership(role="owner").user)

    assert _post(outsider, TWO_ROWS).status_code == 404
    assert _stored() == []


@pytest.mark.parametrize("archived", [False, True])
def test_another_organizations_customer_with_the_email_is_not_matched(client, archived):
    other = make_customer(
        organization=make_org(name="Beta", slug="beta"),
        name="Ana",
        email="ana@example.com",
        archived_at=timezone.now() if archived else None,
    )

    response = _post(client, "name,email\nAna Maria,ana@example.com\n")

    assert (response.status_code, response.json()) == (200, _counts(created=1))
    assert _listed(client) == [("Ana Maria", "ana@example.com")]
    other.refresh_from_db()
    assert other.name == "Ana"


def test_only_the_organizations_own_customer_is_renamed(org, client):
    own = make_customer(organization=org, name="Ana", email="ana@example.com")
    # Created last, so that an unscoped lookup by email would end on this one.
    other = make_customer(
        organization=make_org(name="Beta", slug="beta"), name="Ana", email="ana@example.com"
    )

    response = _post(client, "name,email\nAna Maria,ana@example.com\n")

    assert (response.status_code, response.json()) == (200, _counts(updated=1))
    own.refresh_from_db()
    other.refresh_from_db()
    assert (own.name, other.name) == ("Ana Maria", "Ana")


def test_the_callers_role_is_checked_again_under_the_lock(org, client, monkeypatch):
    calls = []

    def lower_role(point, **context):
        calls.append(point)
        Membership.objects.filter(organization=org).update(role="viewer")

    monkeypatch.setattr(hooks, "before_transaction", lower_role)

    assert _post(client, TWO_ROWS).status_code == 403
    assert calls == ["customers.import_customers"]
    assert _stored() == []


def test_the_write_lock_comes_before_the_reads(client):
    with CaptureQueriesContext(connection) as ctx:
        _post(client, TWO_ROWS)

    block = block_statements(ctx)
    assert block[0].startswith('UPDATE "tenancy_organization"'), block
    assert any('FROM "customers_customer"' in sql for sql in block[1:]), block


def test_a_lock_not_taken_in_time_gets_409(client, monkeypatch):
    def locked(model, pk):
        raise OperationalError("database is locked")

    monkeypatch.setattr(locking, "lock_row", locked)

    assert _post(client, TWO_ROWS).status_code == 409
    assert _stored() == []


# --- command line -----------------------------------------------------------------------------


@pytest.fixture
def run(capsys, tmp_path):
    """Run the command as `manage.py` does; returns the exit code, stdout and stderr."""

    def _run(content, *options, slug="acme", path=None):
        if path is None:
            path = tmp_path / "customers.csv"
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        command = Command()
        code = 0
        try:
            command.run_from_argv(["manage.py", "import_customers", slug, str(path), *options])
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


def test_the_command_imports_a_file(org, run):
    assert run(TWO_ROWS) == (0, "created=2 updated=0 unchanged=0\n", "")
    assert _stored() == [("Ana", "ana@example.com"), ("Bo", "bo@example.com")]
    assert run(TWO_ROWS) == (0, "created=0 updated=0 unchanged=2\n", "")


def test_a_dry_run_counts_creates_and_renames_but_saves_nothing(org, run):
    make_customer(organization=org, name="Ana", email="ana@example.com")
    text = "name,email\nAna Maria,ana@example.com\nBo,bo@example.com\n"

    assert run(text, "--dry-run") == (0, "created=1 updated=1 unchanged=0\n", "")
    assert _stored() == [("Ana", "ana@example.com")]
    assert run(text) == (0, "created=1 updated=1 unchanged=0\n", "")
    assert _stored() == [("Ana Maria", "ana@example.com"), ("Bo", "bo@example.com")]


def test_a_byte_order_mark_is_skipped_by_the_command(org, run):
    content = b"\xef\xbb\xbfname,email\r\nAna,ana@example.com\r\n"

    assert run(content) == (0, "created=1 updated=0 unchanged=0\n", "")
    assert _stored() == [("Ana", "ana@example.com")]


def test_an_unknown_organization(org, run):
    code, out, err = run(TWO_ROWS, slug="no-such-org")

    assert (code, out) == (1, "")
    assert "no-such-org" in err
    assert _stored() == []


@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_a_bad_row_on_the_command_line(org, run, options):
    code, out, err = run(BAD_LINE_3, *options)

    assert (code, out) == (1, "")
    assert "line 3" in err
    assert _stored() == []
    assert run("name,email\nAna,ana@example.com\n")[:2] == (
        0,
        "created=1 updated=0 unchanged=0\n",
    )


def test_an_archived_customers_email_on_the_command_line(org, run):
    make_customer(organization=org, name="Old", email="old@example.com", archived_at=timezone.now())

    for options in (["--dry-run"], []):
        code, out, err = run("name,email\nNew,old@example.com\n", *options)

        assert (code, out) == (1, "")
        assert "line 2" in err
    assert _stored() == [("Old", "old@example.com")]


def test_a_file_that_cannot_be_read_exits_1(org, run, tmp_path):
    missing = run(None, path=tmp_path / "missing.csv")
    latin1 = run("name,email\nJos\u00e9,jose@example.com\n".encode("latin-1"))

    for code, out, err in (missing, latin1):
        assert (code, out) == (1, "")
        assert "customers.csv" in err or "missing.csv" in err
    assert _stored() == []


def test_a_nul_character_is_refused_by_both(org, client, run):
    text = "name,email\nAna,ana@example.com\nB\x00o,bo@example.com\n"

    assert _post(client, text).status_code == 400
    code, _, err = run(text)
    assert code == 1
    assert "line 3" in err
    assert _stored() == []
