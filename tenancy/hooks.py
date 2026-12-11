"""Seams that tests patch to inject a concurrent change.

Services call `hooks.before_transaction(...)` through the module, never an imported name, so
a monkeypatched function is the one that runs.
"""


def before_transaction(point: str, **context) -> None:
    """Called by every guarded service immediately before it opens its transaction."""
    return None
