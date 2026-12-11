"""Membership roles and their rank order."""

from django.db import models


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Admin"
    MEMBER = "member", "Member"
    VIEWER = "viewer", "Viewer"


ROLE_RANK: dict[str, int] = {
    Role.VIEWER: 0,
    Role.MEMBER: 1,
    Role.ADMIN: 2,
    Role.OWNER: 3,
}


def role_at_least(role: str, minimum: str) -> bool:
    """True when `role` ranks at or above `minimum`."""
    return ROLE_RANK[role] >= ROLE_RANK[minimum]
