import base64

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from rest_framework.test import APIClient

from tests.api import client_for, token_model
from tests.factories import make_membership, make_org, make_user

pytestmark = pytest.mark.django_db

TOKEN_URL = "/api/auth/token/"
BAD_CREDENTIALS = {"non_field_errors": ["Unable to log in with provided credentials."]}
NO_CREDENTIALS = {"detail": "Authentication credentials were not provided."}
BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"


def login(username, password):
    return APIClient().post(
        TOKEN_URL, {"username": username, "password": password}, format="json"
    )


def media_type(response):
    return response["Content-Type"].split(";")[0].strip()


# --- Token login ---------------------------------------------------------------


def test_valid_credentials_return_the_users_token_and_the_same_one_again():
    user = make_user(password="pw")

    first = login(user.username, "pw")
    second = login(user.username, "pw")

    assert first.status_code == 200
    assert first.json() == {"token": token_model().objects.get(user=user).key}
    assert second.status_code == 200
    assert second.json() == first.json()


@pytest.mark.parametrize("case", ["wrong_password", "unknown_username", "inactive_user"])
def test_bad_credentials_are_refused_with_400(case):
    user = make_user(username="alice", password="pw", is_active=case != "inactive_user")
    username, password = {
        "wrong_password": ("alice", "not-pw"),
        "unknown_username": ("nobody", "pw"),
        "inactive_user": ("alice", "pw"),
    }[case]

    response = login(username, password)

    assert response.status_code == 400
    assert response.json() == BAD_CREDENTIALS
    assert not token_model().objects.filter(user=user).exists()


def test_missing_password_is_refused():
    make_user(username="alice")

    response = APIClient().post(TOKEN_URL, {"username": "alice"}, format="json")

    assert response.status_code == 400
    assert response.json() == {"password": ["This field is required."]}


def test_get_on_token_login_is_not_allowed():
    response = APIClient().get(TOKEN_URL)

    assert response.status_code == 405
    assert response.json() == {"detail": 'Method "GET" not allowed.'}


def test_unknown_token_key_is_refused():
    org = make_org(slug="acme")
    make_membership(organization=org, role="owner")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Token notarealkey")

    response = client.get("/api/orgs/acme/")

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid token."}


def test_account_created_with_createsuperuser_can_log_in(monkeypatch):
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", "s3cret-pass")  # gitleaks:allow
    call_command(
        "createsuperuser", interactive=False, username="root", email="root@example.com"
    )

    response = login("root", "s3cret-pass")  # gitleaks:allow

    assert response.status_code == 200
    assert response.json()["token"] == token_model().objects.get(user__username="root").key


@pytest.mark.parametrize("url", ["/api/auth/register/", "/api/users/", "/api/signup/"])
def test_no_signup_route(url):
    before = get_user_model().objects.count()

    response = APIClient().post(url, {"username": "new", "password": "pw"}, format="json")

    assert response.status_code == 404
    assert get_user_model().objects.count() == before
    assert not get_user_model().objects.filter(username="new").exists()


# --- Authentication is token-only ----------------------------------------------


def test_admin_session_cookie_alone_does_not_authenticate_the_api():
    superuser = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
    make_membership(user=superuser, organization=make_org(slug="acme"), role="owner")
    browser = Client()
    login_response = browser.post(
        "/admin/login/", {"username": "boss", "password": "pw", "next": "/admin/"}
    )
    assert login_response.status_code == 302
    assert "sessionid" in browser.cookies

    response = browser.get("/api/orgs/acme/")

    assert response.status_code == 401
    assert response.json() == NO_CREDENTIALS
    assert response["WWW-Authenticate"] == "Token"


def test_basic_credentials_alone_do_not_authenticate_the_api():
    user = make_user(username="alice", password="pw")
    make_membership(user=user, organization=make_org(slug="acme"), role="owner")
    client = APIClient()
    basic = base64.b64encode(b"alice:pw").decode()
    client.credentials(HTTP_AUTHORIZATION=f"Basic {basic}")

    response = client.get("/api/orgs/acme/")

    assert response.status_code == 401
    assert response.json() == NO_CREDENTIALS
    assert response["WWW-Authenticate"] == "Token"


def test_anonymous_request_to_organization_settings_gets_401():
    make_membership(organization=make_org(slug="acme"), role="owner")

    response = APIClient().get("/api/orgs/acme/")

    assert response.status_code == 401
    assert response.json() == NO_CREDENTIALS
    assert response["WWW-Authenticate"] == "Token"


# --- Rendering is JSON-only ----------------------------------------------------


def test_browser_accept_header_gets_json():
    member = make_membership(organization=make_org(slug="acme"), role="member")

    response = client_for(member.user).get("/api/orgs/acme/", HTTP_ACCEPT=BROWSER_ACCEPT)

    assert response.status_code == 200
    assert media_type(response) == "application/json"
    assert response.json()["slug"] == "acme"


def test_html_only_accept_header_gets_406_as_json():
    member = make_membership(organization=make_org(slug="acme"), role="member")

    response = client_for(member.user).get("/api/orgs/acme/", HTTP_ACCEPT="text/html")

    assert response.status_code == 406
    assert media_type(response) == "application/json"
    assert b"<html" not in response.content.lower()
    assert response.json() == {"detail": "Could not satisfy the request Accept header."}


# --- Django admin and health keep working --------------------------------------


def test_admin_session_login_still_works():
    get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
    browser = Client()

    login_response = browser.post(
        "/admin/login/", {"username": "boss", "password": "pw", "next": "/admin/"}
    )
    response = browser.get("/admin/")

    assert login_response.status_code == 302
    assert response.status_code == 200


def test_anonymous_health_check_is_json():
    response = APIClient().get("/api/health/")

    assert response.status_code == 200
    assert media_type(response) == "application/json"
    assert response.json() == {"status": "ok"}
