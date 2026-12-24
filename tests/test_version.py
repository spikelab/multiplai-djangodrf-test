import tomllib

from django.conf import settings
from rest_framework.test import APIClient


def test_version_answers_without_login() -> None:
    with (settings.BASE_DIR / "pyproject.toml").open("rb") as pyproject:
        declared = tomllib.load(pyproject)["project"]["version"]

    response = APIClient().get("/api/version/")

    assert response.status_code == 200
    assert response.json() == {"name": "multiplai-djangodrf-test", "version": declared}
    assert declared


def test_version_only_allows_reading() -> None:
    client = APIClient()

    for method in (client.post, client.put, client.patch, client.delete):
        assert method("/api/version/").status_code == 405
