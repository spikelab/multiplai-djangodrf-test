import tomllib

from django.conf import settings
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.validation import MAX_PERIOD_MONTHS, MONTHS_PER_INTERVAL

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


class PriceLimits(APIView):
    """Report the longest period a recurring price may have. Needs no login."""

    # A class rather than @api_view, which always answers OPTIONS; only GET is allowed here.
    http_method_names = ["get"]
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        return Response(
            {
                "max_months": MAX_PERIOD_MONTHS,
                "max_years": MAX_PERIOD_MONTHS // MONTHS_PER_INTERVAL["year"],
            }
        )


price_limits = PriceLimits.as_view()
