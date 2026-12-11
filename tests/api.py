from rest_framework.test import APIClient

from tests.support import require


def token_model():
    try:
        return require("rest_framework.authtoken.models").Token
    except RuntimeError:
        # Raised by Django when the model's app is not in INSTALLED_APPS.
        raise AssertionError("Add rest_framework.authtoken to INSTALLED_APPS") from None


def client_for(user) -> APIClient:
    """An APIClient that sends `Authorization: Token <key>` for `user`."""
    token, _ = token_model().objects.get_or_create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
    return client
