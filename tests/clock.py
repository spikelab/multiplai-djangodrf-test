"""Freezing the clock that application code reads through `django.utils.timezone.now`."""

from datetime import datetime


def freeze(monkeypatch, at: datetime) -> None:
    """Make `timezone.now()` return `at` for the rest of the test."""
    monkeypatch.setattr("django.utils.timezone.now", lambda: at)
