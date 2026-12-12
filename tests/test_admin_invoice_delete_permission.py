"""The admin draft delete still requires Django's `invoicing.delete_invoice` model permission:
being staff is not enough."""

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.test import Client
from django.urls import reverse

from tests.factories import make_invoice, make_line, make_org, make_user
from tests.support import require

pytestmark = pytest.mark.django_db


def _models():
    return require("invoicing.models")


def _delete_url(invoice):
    return f"/admin/invoicing/invoice/{invoice.pk}/delete/"


def _draft_with_line(org):
    draft = make_invoice(organization=org, currency="EUR")
    line = make_line(invoice=draft, quantity=1, unit_amount=1000)
    draft.refresh_from_db()
    return draft, line


def _state(obj):
    return model_to_dict(type(obj).objects.get(pk=obj.pk))


@pytest.fixture
def acme():
    return make_org(name="Acme", slug="acme")


@pytest.fixture
def staff():
    return make_user(username="operator", is_staff=True, is_active=True)


@pytest.fixture
def staff_client(staff):
    client = Client()
    client.force_login(staff)
    return client


def _grant_delete_invoice(user):
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="invoicing", codename="delete_invoice")
    )


def test_staff_without_delete_invoice_cannot_delete_a_draft(staff, staff_client, acme):
    assert not staff.is_superuser
    draft, line = _draft_with_line(acme)
    draft_before, line_before = _state(draft), _state(line)
    log_entries = LogEntry.objects.count()

    response = staff_client.post(_delete_url(draft), {"post": "yes"})

    assert response.status_code == 403
    assert _models().Invoice.objects.filter(pk=draft.pk).exists()
    assert _models().LineItem.objects.filter(pk=line.pk).exists()
    assert staff_client.get(_delete_url(draft)).status_code == 403
    assert _state(draft) == draft_before
    assert _state(line) == line_before
    assert LogEntry.objects.count() == log_entries


def test_staff_with_delete_invoice_deletes_a_draft_with_its_lines(staff, staff_client, acme):
    _grant_delete_invoice(staff)
    draft, line = _draft_with_line(acme)
    other, other_line = _draft_with_line(acme)

    page = staff_client.get(_delete_url(draft))
    assert page.status_code == 200
    # Holding delete_invoice alone is enough: the draft's lines must not show as lacking perms.
    assert not page.context["perms_lacking"], page.context["perms_lacking"]
    assert not page.context["protected"]

    response = staff_client.post(_delete_url(draft), {"post": "yes"})

    assert response.status_code == 302
    assert response.url == reverse("admin:invoicing_invoice_changelist")
    assert not _models().Invoice.objects.filter(pk=draft.pk).exists()
    assert not _models().LineItem.objects.filter(pk=line.pk).exists()
    assert _models().Invoice.objects.filter(pk=other.pk).exists()
    assert _models().LineItem.objects.filter(pk=other_line.pk).exists()


def test_delete_invoice_permission_does_not_open_issued_invoices(staff, staff_client, acme):
    _grant_delete_invoice(staff)
    issued = make_invoice(organization=acme, currency="EUR", status="open", number="INV-000001")
    line = make_line(invoice=issued, quantity=1, unit_amount=1000)
    issued_before, line_before = _state(issued), _state(line)

    assert staff_client.get(_delete_url(issued)).status_code == 403
    assert staff_client.post(_delete_url(issued), {"post": "yes"}).status_code == 403

    assert _state(issued) == issued_before
    assert _state(line) == line_before
