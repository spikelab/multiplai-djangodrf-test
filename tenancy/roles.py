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


def may_manage_membership(caller_role: str, *roles: str | None) -> bool:
    """The one membership-scope rule: owners manage every role; admins manage only memberships
    whose roles (current and requested, `None` when absent) all rank below admin."""
    if role_at_least(caller_role, Role.OWNER):
        return True
    return role_at_least(caller_role, Role.ADMIN) and not any(
        role_at_least(role, Role.ADMIN) for role in roles if role is not None
    )
