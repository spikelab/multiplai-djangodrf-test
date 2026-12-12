"""The one way audit rows are written."""

import json

from rest_framework.renderers import JSONRenderer

from audit.models import AuditLog


def record_event(
    organization,
    actor,
    action: str,
    obj,
    from_state: str | None,
    to_state: str | None,
    data: dict,
    *,
    object_id: int | None = None,
) -> AuditLog:
    """Write one row in the caller's transaction.

    Pass `object_id` for a delete: Django has already cleared the deleted instance's pk.
    Events in the webhook event list also get their pending deliveries in the same transaction.
    """
    # Imported here: the one sanctioned upward edge (design D7), kept out of module load.
    from webhooks.services import enqueue_deliveries

    entry = AuditLog.objects.create(
        organization=organization,
        actor=actor,
        action=action,
        object_type=obj._meta.model_name,
        object_id=object_id or obj.pk,
        from_state=from_state,
        to_state=to_state,
        # Stored exactly as the API renders it, so dates and decimals match a response body.
        data=json.loads(JSONRenderer().render(data)),
    )
    enqueue_deliveries(entry)
    return entry
