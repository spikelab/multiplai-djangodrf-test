from rest_framework.test import APIClient

URL = "/api/price-limits/"


def test_price_limits_answer_without_login() -> None:
    response = APIClient().get(URL)

    assert response.status_code == 200
    assert response.json() == {"max_months": 1200, "max_years": 100}


def test_price_limits_only_allow_reading() -> None:
    client = APIClient()

    for name in ("post", "put", "patch", "delete", "head", "options"):
        assert getattr(client, name)(URL).status_code == 405
