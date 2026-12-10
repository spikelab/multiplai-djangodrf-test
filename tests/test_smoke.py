from django.core.management import call_command
from rest_framework.test import APIClient


def test_system_check_passes() -> None:
    call_command("check", fail_level="WARNING")


def test_health_answers_without_login() -> None:
    response = APIClient().get("/api/health/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
