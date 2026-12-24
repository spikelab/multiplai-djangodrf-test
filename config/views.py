import tomllib

from django.conf import settings
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

with (settings.BASE_DIR / "pyproject.toml").open("rb") as pyproject:
    PROJECT = tomllib.load(pyproject)["project"]


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request: Request) -> Response:
    """Report that the app is up. Needs no login."""
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
def version(request: Request) -> Response:
    """Report the app's name and version from pyproject.toml. Needs no login."""
    return Response({"name": PROJECT["name"], "version": PROJECT["version"]})
