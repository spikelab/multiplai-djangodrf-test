import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings

BASE_DIR = Path(__file__).resolve().parent.parent

MAIN_MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


def test_rest_framework_is_token_only_json_only_and_paginated():
    rf = settings.REST_FRAMEWORK
    assert rf["DEFAULT_AUTHENTICATION_CLASSES"] == [
        "rest_framework.authentication.TokenAuthentication"
    ]
    assert rf["DEFAULT_RENDERER_CLASSES"] == ["rest_framework.renderers.JSONRenderer"]
    assert rf["DEFAULT_PERMISSION_CLASSES"] == ["rest_framework.permissions.IsAuthenticated"]
    assert rf["DEFAULT_FILTER_BACKENDS"] == ["django_filters.rest_framework.DjangoFilterBackend"]
    assert rf["DEFAULT_PAGINATION_CLASS"] == "rest_framework.pagination.PageNumberPagination"
    assert rf["PAGE_SIZE"] == 50
    assert rf["TEST_REQUEST_DEFAULT_FORMAT"] == "json"
    assert rf == {
        "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
        "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
        "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"],
        "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
        "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
        "PAGE_SIZE": 50,
        "TEST_REQUEST_DEFAULT_FORMAT": "json",
    }


def test_installed_apps_gain_authtoken_then_tenancy_after_django_filters():
    apps = list(settings.INSTALLED_APPS)
    for kept in (
        "django.contrib.admin",
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django.contrib.sessions",
        "django.contrib.messages",
        "django.contrib.staticfiles",
        "rest_framework",
        "django_filters",
    ):
        assert kept in apps
    after = apps.index("django_filters") + 1
    assert apps[after : after + 2] == ["rest_framework.authtoken", "tenancy"]


def test_middleware_is_the_list_on_main():
    assert settings.MIDDLEWARE == MAIN_MIDDLEWARE


def test_user_model_is_the_default():
    assert settings.AUTH_USER_MODEL == "auth.User"


def test_database_is_sqlite():
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"


def test_database_path_follows_django_db_path(tmp_path):
    db_path = str(tmp_path / "chosen.sqlite3")
    env = {**os.environ, "DJANGO_DB_PATH": db_path, "DJANGO_SETTINGS_MODULE": "config.settings"}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "print(settings.DATABASES['default']['NAME'])",
        ],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == db_path


TENANT_FOUNDATION_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "rest_framework.authtoken",
    "tenancy",
    "customers",
    "catalog",
    "audit",
]


LATER_COMPONENT_APPS = ["invoicing", "payments", "subscriptions", "webhooks", "demo"]


def test_installed_apps_are_the_tenant_foundation_then_later_apps_in_order():
    # Later components append their own apps (plan R1), so the list is the
    # exact foundation followed by a leading slice of the later apps' order.
    apps = list(settings.INSTALLED_APPS)
    foundation, appended = apps[: len(TENANT_FOUNDATION_APPS)], apps[len(TENANT_FOUNDATION_APPS) :]
    assert foundation == TENANT_FOUNDATION_APPS
    assert appended == LATER_COMPONENT_APPS[: len(appended)]
