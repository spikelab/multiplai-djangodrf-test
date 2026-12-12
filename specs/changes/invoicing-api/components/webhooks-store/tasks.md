## 2. `record_attempt`: success, exponential backoff and S6 refusal of finished deliveries

This block adds `webhooks.services.record_attempt(delivery, ok, error=None)`. It records the outcome of one delivery attempt against a fresh read taken after SQLite's write lock. A success sets `succeeded`. Failures back off 1, 2, 4, 8 and 16 minutes, and the fifth makes the delivery `failed`. A delivery that is already `succeeded` or `failed` is refused (S6). The block also adds the delivery read serializer, which supplies the audit `data`.

**`webhooks/messages.py`.** Add `DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`.

**`webhooks/serializers.py`.** `WebhookDeliverySerializer(ModelSerializer)` has `fields = ("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, and `read_only_fields` is the same tuple.

**`webhooks/services.py`:**
- `MAX_ATTEMPTS = 5`.
- `class DeliveryNotPending(Exception)`, raised with `DELIVERY_NOT_PENDING.format(id=fresh.pk, status=fresh.status)`.
- `record_attempt` runs these steps:
  1. `hooks.before_transaction("webhooks.record_attempt", delivery_id=delivery.pk)`, then open `transaction.atomic()`.
  2. `locking.lock_row(WebhookDelivery, delivery.pk)` (through `from tenancy import hooks, locking`).
  3. Re-read with `fresh = WebhookDelivery.objects.select_related("endpoint__organization").get(pk=delivery.pk)`. It never uses `select_for_update` or the passed instance's fields.
  4. If `fresh.status != DeliveryStatus.PENDING`, raise `DeliveryNotPending`.
  5. Set `fresh.attempts += 1`.
  6. If `ok`: set `status = SUCCEEDED` and `next_attempt_at = None`. Save `update_fields=["attempts", "status", "next_attempt_at"]`. Record `record_event(org, None, "webhook_delivery.succeeded", fresh, "pending", "succeeded", WebhookDeliverySerializer(fresh).data)`.
  7. If not `ok`: set `last_error = error or ""` and `next_attempt_at = timezone.now() + timedelta(minutes=2 ** (fresh.attempts - 1))`. If `fresh.attempts >= MAX_ATTEMPTS`, set `status = FAILED`, which keeps `next_attempt_at`, and record `"webhook_delivery.failed"` from `"pending"` to `"failed"` with a `None` actor. Otherwise write no audit row. Save `update_fields=["attempts", "status", "next_attempt_at", "last_error"]`.
  8. Return `fresh`. `org` is `fresh.endpoint.organization`.
- It never catches `OperationalError`. A locked database reaches the caller unchanged.

**`tests/concurrent_scenarios/__init__.py`** gains `race_calls(*calls) -> list[dict]`. It works like `race`: a `threading.Barrier(len(calls))`, daemon threads, `connections.close_all()` in `finally`, and a `RuntimeError` for hung or missing results. Each result is `{"returned": bool, "error_type": str | None, "error": str | None}`, with `type(exc).__name__` and `str(exc)` for a raised exception.

**`tests/concurrent_scenarios/webhooks.py`:**
- `concurrent_final_attempts() -> dict` builds a pending delivery with `attempts=0`. Two threads each load their own instance with `WebhookDelivery.objects.get(pk=...)` and call `record_attempt(instance, ok=True)`. It returns `{"results": [...], "status": str, "attempts": int, "succeeded_rows": int}`.
- `concurrent_failures() -> dict` does the same with `record_attempt(instance, ok=False, error="x")`. It returns `{"results": [...], "status": str, "attempts": int}`.

**Tests in `tests/test_webhook_delivery_retry.py`:**

*Success and backoff:*
- **Success on first attempt.** Gives `succeeded`, `attempts == 1` and `next_attempt_at is None`.
- **Success after earlier failures.** `attempts=2` pending → `succeeded`, 3, `None`.
- **Five failures.** With `tests.clock.freeze` at T, five calls `record_attempt(d, ok=False, error=f"timeout {n}")`, re-reading the row after each. After calls 1–4 the row is `pending`, with attempts 1–4, `next_attempt_at` T+1, T+2, T+4 and T+8 minutes, and `last_error` `timeout 1`…`timeout 4`. After call 5 it is `failed`, `attempts == 5`, `next_attempt_at == T + 16 min` and `last_error == "timeout 5"`.

*Audit of the final outcomes:*
- One `ok=True` delivery and one delivery with five failures. Exactly one `webhook_delivery.succeeded` row exists for the first, from `pending` to `succeeded`. Exactly one `webhook_delivery.failed` row exists for the second, from `pending` to `failed`. Both have `object_type == "webhookdelivery"` and a null actor.
- The first four failures wrote no row.
- Neither action created a `WebhookDelivery`, even with an active endpoint subscribed to all 13 types in that organization.

*S6 and stale reads:*
- `test_S6_record_attempt_on_succeeded_delivery` and `test_S6_record_attempt_on_failed_delivery`: the test captures `status`, `attempts`, `next_attempt_at` and `last_error` from the database. A call with `ok=True` and a call with `ok=False` each raise `DeliveryNotPending` with message `f"Delivery {id} is succeeded; only pending deliveries accept attempts."`, or the `failed` equivalent. The re-read values equal the captured ones, and the audit count is unchanged.
- **Stale instance.** The test loads a pending delivery, then runs `WebhookDelivery.objects.filter(pk=...).update(status="succeeded")`. `record_attempt(stale, ok=True)` raises `DeliveryNotPending`, and the stored row is unchanged.

*Lock order and locked database:*
- **Lock first.** With `CaptureQueriesContext` and `tests.sql.block_statements`, the first statement starts with `UPDATE "webhooks_webhookdelivery"`. Every `SELECT` of `webhooks_webhookdelivery` in the block comes after it.
- **Write lock not taken.** With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, `record_attempt(d, ok=True)` raises `django.db.OperationalError` whose message contains `database is locked`. The four fields and the audit count are unchanged.

*Concurrency on a file database (subprocess):*
- `test_S6_concurrent_final_attempts`: `run_scenario("webhooks.concurrent_final_attempts", tmp_path)` gives exactly one result with `returned` true, and one with `error_type == "DeliveryNotPending"` and that message. Neither error is `OperationalError`. The final row is `succeeded`, `attempts == 1` and `succeeded_rows == 1`.
- `test_S6_concurrent_failures_both_count`: both results returned, the status is `pending` and `attempts == 2`.

*Network blocked:*
- **Fan-out with network blocked.** `monkeypatch.setattr(socket.socket, "connect", <recorder that appends and raises OSError>)`. Then the test runs `record_event(org, None, T, org, None, None, {})` for each of the 13 types, with one active endpoint subscribed to all 13. It then calls `record_attempt(ok=True)` on one resulting delivery and `record_attempt(ok=False, error="x")` on another. The recorder list is empty, 13 deliveries exist, and they are `succeeded` with attempts 1, and `pending` with attempts 1.

**Exercise:** `uv run pytest tests/test_webhook_delivery_retry.py -q`

Interfaces:
- Produces: `webhooks.messages.DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`
- Produces: `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only)
- Produces: `webhooks.services.MAX_ATTEMPTS = 5`
- Produces: `webhooks.services.DeliveryNotPending(Exception)`
- Produces: `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`
- Produces: `tests.concurrent_scenarios.race_calls(*calls) -> list[dict]` (each `{"returned": bool, "error_type": str | None, "error": str | None}`)
- Produces: `tests.concurrent_scenarios.webhooks.concurrent_final_attempts() -> dict`, `tests.concurrent_scenarios.webhooks.concurrent_failures() -> dict`
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`
- Consumes: Block 1: `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies: webhook-delivery-retry ("Recording a successful attempt": "Success on first attempt"; "Exponential backoff on failure": "Five failures follow the schedule", "Success after earlier failures"; "S6 – attempts on a finished delivery are refused": "test_S6_record_attempt_on_succeeded_delivery", "test_S6_record_attempt_on_failed_delivery", "Stale in-memory instance cannot bypass the check", "test_S6_concurrent_final_attempts", "test_S6_concurrent_failures_both_count", "Write lock not taken in time"); webhook-endpoints ("Webhook state changes are audited": "Final attempt outcomes are audited"); webhook-event-fanout ("Nothing is sent": "Fan-out with network blocked")

## 3. Read-only webhook delivery API for admins and owners

This block serves `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/` to admins and owners. Each item is the eight-field delivery read form, including `payload` and `last_error`. Members and viewers get 403, non-members and other organizations' ids get 404, and every write method gets 405.

**`webhooks/views.py`:**
- `WebhookDeliveryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`.
- `serializer_class = WebhookDeliverySerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN}`. Because the viewset is read-only, `write_min_role()` is `admin`, so a member gets 403 and an admin or owner gets 405 on unoffered methods.
- `get_queryset` returns `WebhookDelivery.objects.filter(endpoint__organization=self.organization).select_related("endpoint").order_by("-id")`.

**Routing.** `config/urls.py` adds `tenant_router.register("webhook-deliveries", WebhookDeliveryViewSet, basename="webhook-deliveries")`.

**Tests in `tests/test_webhook_deliveries_api.py`.** Every 404 assertion checks the JSON body `{"detail": "Not found."}`, not just the status.

*Reads:*
- **Owner reads.** An owner lists while a `failed` delivery with `last_error = "timeout"` exists. The response is 200 with `count`, `next` and `previous`. The delivery's item has exactly the keys `{"id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error"}`, with `payload` equal to the stored payload and `last_error == "timeout"`.
- An admin's `GET` on the detail returns 200 with the same eight keys.
- **Lists are scoped.** With endpoints and deliveries in `acme` and `beta`, an `acme` admin's list contains only deliveries whose endpoint belongs to `acme`.
- **Query count.** Constant with `django_assert_num_queries` for 1 and for 10 deliveries.

*Refusals:*
- A member's `GET` on the list and a viewer's `GET` on a delivery detail each return 403 with `{"detail": "You do not have permission to perform this action."}`.
- A `beta` admin's `GET /api/orgs/acme/webhook-deliveries/` returns 404, with a body equal to the response for `/api/orgs/no-such-org/webhook-deliveries/`.
- A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/<acme delivery id>/` returns 404.
- An unauthenticated `GET` returns 401.
- An owner's `PATCH {"status": "succeeded"}` returns 405 with `{"detail": "Method \"PATCH\" not allowed."}`, and the delivery is unchanged. `PUT` and `DELETE` return 405 too. An owner's `POST` to the list returns 405, and the `WebhookDelivery` count is unchanged.
- A member's `POST` to the list returns 403, because the role check runs before the 405.

**Exercise:** `uv run pytest tests/test_webhook_deliveries_api.py -q`, or `GET /api/orgs/<slug>/webhook-deliveries/` with an owner token.

Interfaces:
- Produces: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 2: `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only)
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies: webhook-access ("Admins and owners read and manage webhooks (R18)": "Owner reads deliveries with payload and last error"; "Members and viewers are refused (R18)": the delivery-list part of "Member is refused" and the delivery-detail part of "Viewer is refused"; "Non-members and other organizations' objects get 404 (R18)": the deliveries part of "Non-member gets 404" and "Lists are scoped"); webhook-redelivery ("Deliveries are otherwise read-only": "Owner cannot edit a delivery", "Owner cannot create a delivery")

## 4. Redeliver a failed webhook delivery

This block adds `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/` for admins and owners. It resets a `failed` delivery to `pending` with `attempts = 0`, `last_error = ""` and `next_attempt_at = now`, and returns 200 with the delivery read form. Every check runs on a fresh read taken after the delivery's write lock. A delivery that is not failed gets 409, and the change and its `webhook_delivery.redelivered` audit row are written together.

**`webhooks/messages.py`** gains:
- `ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`
- `DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`

**`webhooks/services.py`.** `redeliver(*, delivery, actor)` runs these steps:
1. `hooks.before_transaction("webhooks.redeliver", delivery_id=delivery.pk)`, then `transaction.atomic()`.
2. `locking.lock_row(WebhookDelivery, delivery.pk)`.
3. `recheck_caller(organization_id=delivery.endpoint.organization_id, user=actor, min_role=Role.ADMIN)`. This gives 404 when the membership is gone and 403 when the role is below admin.
4. `fresh = WebhookDelivery.objects.select_for_update().select_related("endpoint__organization").filter(pk=delivery.pk).first()`. If it is `None`, raise `NotFound()`.
5. If `fresh.status != DeliveryStatus.FAILED`, raise `tenancy.exceptions.Conflict(ONLY_FAILED_REDELIVER)`.
6. Set `status = PENDING`, `attempts = 0`, `last_error = ""` and `next_attempt_at = timezone.now()`, then save `update_fields=["status", "attempts", "last_error", "next_attempt_at"]`.
7. `record_event(fresh.endpoint.organization, actor, "webhook_delivery.redelivered", fresh, "failed", "pending", WebhookDeliverySerializer(fresh).data)`.
8. Return `fresh`.

**`webhooks/views.py`.** `WebhookDeliveryViewSet` gains `@action(detail=True, methods=["post"]) def redeliver`:
- It calls `self.get_object()`, so a foreign or unknown id gets 404.
- It calls the service inside `locking.api_lock_conflict(DELIVERY_LOCKED)` and returns `Response(WebhookDeliverySerializer(result).data)`.
- `min_roles["redeliver"] = Role.ADMIN`.

**`tests/concurrent_scenarios/webhooks.py`** gains `concurrent_redelivers() -> dict`. It builds a `failed` delivery with `attempts=5` and two admins. Two threads POST `redeliver/` through `race`. It returns `{"statuses": [...], "bodies": [...], "status": str, "attempts": int, "redelivered_rows": int}`.

**Tests in `tests/test_webhook_redelivery.py`:**

*Successful redeliver:*
- An admin redelivers a `failed` delivery with `attempts=5`. The response is 200, and both the response and the stored row show `status == "pending"` and `attempts == 0`. The stored row also has `last_error == ""` and `next_attempt_at` equal to the frozen request time.
- **Redelivered delivery accepts attempts again.** After a redeliver, `record_attempt(d, ok=False, error="x")` at frozen time T2 gives `pending`, `attempts == 1` and `next_attempt_at == T2 + 1 min`.
- **Audited.** After an owner redelivers, exactly one new `webhook_delivery.redelivered` row exists for the delivery, with the owner as actor, `from_state == "failed"` and `to_state == "pending"`. The `WebhookDelivery` count is unchanged.

*Refusals:*
- A `pending` delivery (admin) and a `succeeded` delivery (owner) each return 409 with `{"detail": "Only failed deliveries can be redelivered."}`. Their `status`, `attempts`, `next_attempt_at` and `last_error` equal the values captured before.
- **Refused changes write no audit row.** An admin redelivers a `pending` delivery and gets 409. Then `record_attempt` on a `succeeded` delivery raises `DeliveryNotPending`. The audit count is unchanged.
- A member's and a viewer's POST to `redeliver/` on a `failed` delivery return 403 with the permission body, and the delivery stays `failed`.
- A `beta` admin's `POST /api/orgs/beta/webhook-deliveries/<failed acme delivery id>/redeliver/` returns 404 with `{"detail": "Not found."}`, and the `acme` delivery stays `failed`.

*Lock order and races:*
- **Lock first.** With `block_statements`, the first statement starts with `UPDATE "webhooks_webhookdelivery"`. Every `SELECT` of `tenancy_membership` and `webhooks_webhookdelivery` in the block comes after it.
- **Demoted.** A hook on `tenancy.hooks.before_transaction` at point `"webhooks.redeliver"` sets the admin's membership role to `member`. The response is 403 with the permission body. The delivery is still `failed` with the captured `attempts`, `next_attempt_at` and `last_error`, and the audit count is unchanged.
- **Removed.** The same hook deletes the admin's membership. The response is 404 with `{"detail": "Not found."}`, with the same unchanged checks.
- **Write lock not taken.** With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the response is 409 with `{"detail": "The delivery is being changed by another request. Try again."}`. The delivery is still `failed`, unchanged, and the audit count is unchanged.
- **Two redelivers at once.** `run_scenario("webhooks.concurrent_redelivers", tmp_path)` gives statuses that sort to `[200, 409]`. The 409 body is `{"detail": "Only failed deliveries can be redelivered."}`, and neither status is 500. The final status is `pending` with `attempts == 0`, and `redelivered_rows == 1`.

**Exercise:** `uv run pytest tests/test_webhook_redelivery.py -q`, or `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/` with an admin token.

Interfaces:
- Produces: `webhooks.messages.ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`, `webhooks.messages.DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`
- Produces: `webhooks.services.redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery`
- Produces: route `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/`
- Produces: `tests.concurrent_scenarios.webhooks.concurrent_redelivers() -> dict`
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 2: `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`
- Consumes: Block 2: `webhooks.services.DeliveryNotPending(Exception)`
- Consumes: Block 2: `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only)
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies: webhook-redelivery ("Redeliver a failed delivery": "Failed delivery becomes pending again", "Redelivered delivery accepts attempts again"; "Only failed deliveries can be redelivered": "Redeliver a pending delivery", "Redeliver a succeeded delivery", "Two redelivers at the same time", "Caller's role is re-checked on the fresh read", "Caller removed before the redeliver is made", "Write lock not taken in time"); webhook-endpoints ("Webhook state changes are audited": "Redelivery is audited", "Refused changes write no audit row"); webhook-access (the redeliver part of "Member is refused" and of "Foreign id under own slug gets 404")

## 5. Webhook endpoint API: create with a one-time secret, read, PUT and PATCH

This block serves `GET` and `POST /api/orgs/<slug>/webhook-endpoints/`, and `GET`, `PUT` and `PATCH /api/orgs/<slug>/webhook-endpoints/<id>/`, to admins and owners.
- Create generates the signing secret with `secrets` and returns it only in the 201 response.
- `event_types` must be a non-empty set of the 13 names, with no repeats, and is stored in list order.
- Every write runs as a guarded change with its audit row.
- Edits and deactivation apply only to future events; existing deliveries stay listed.

There is no DELETE.

**`webhooks/messages.py`** gains:
- `ENDPOINT_LOCKED = "The webhook endpoint is being changed by another request. Try again."`
- `EVENT_TYPES_NOT_LIST = "Enter a list of event type names."`
- `EVENT_TYPES_EMPTY = "Select at least one event type."`
- `UNKNOWN_EVENT_TYPE = "Unknown event type: {name}."`
- `DUPLICATE_EVENT_TYPE = "Duplicate event type: {name}."`

**`webhooks/events.py`: `normalize_event_types(value)`.** It raises `django.core.exceptions.ValidationError(message)` and applies these checks in order:
1. Not a `list`, or any item not a `str`: `EVENT_TYPES_NOT_LIST`.
2. Empty: `EVENT_TYPES_EMPTY`.
3. Walk the names in the order sent. The first name not in `EVENT_TYPES` gets `UNKNOWN_EVENT_TYPE.format(name=name)`. The first name already seen gets `DUPLICATE_EVENT_TYPE.format(name=name)`.
4. Return `sorted(value, key=EVENT_TYPES.index)`.

**`webhooks/serializers.py`:**
- `WebhookEndpointSerializer(ModelSerializer)` has `fields = ("id", "organization", "url", "event_types", "active", "created_at")`, all read-only. It is the read form and the audit `data`, and it never includes `signing_secret`.
- `WebhookEndpointCreateSerializer(WebhookEndpointSerializer)` has `fields = (*WebhookEndpointSerializer.Meta.fields, "signing_secret")`, all read-only. It is used only for the 201 body.
- `WebhookEndpointWriteSerializer(serializers.Serializer)`:
  - `url = URLField(max_length=200)`
  - `event_types = ListField(child=CharField())`
  - `active = BooleanField(required=False)`
  - `validate_event_types` returns `normalize_event_types(value)`. DRF maps the Django `ValidationError` to `{"event_types": [msg]}`.
  - It has no `organization` or `signing_secret` field, so client values for them are ignored.

**`webhooks/services.py`:**
- `generate_signing_secret() -> str` returns `secrets.token_urlsafe(32)`.
- `create_endpoint(*, organization, actor, url, event_types, active=True)`:
  1. `hooks.before_transaction("webhooks.create_endpoint", organization_id=organization.pk)`, then `atomic()`.
  2. `locking.lock_row(Organization, organization.pk)`.
  3. `recheck_caller(..., min_role=Role.ADMIN)`.
  4. Create the endpoint with `signing_secret=generate_signing_secret()`.
  5. `record_event(organization, actor, "webhook_endpoint.created", ep, None, "active" if ep.active else "inactive", WebhookEndpointSerializer(ep).data)`.
- `update_endpoint(*, endpoint, actor, data)`:
  1. `hooks.before_transaction("webhooks.update_endpoint", endpoint_id=endpoint.pk)`, then `atomic()`.
  2. `locking.lock_row(WebhookEndpoint, endpoint.pk)`.
  3. `recheck_caller(organization_id=endpoint.organization_id, ..., min_role=Role.ADMIN)`.
  4. `fresh = WebhookEndpoint.objects.select_for_update().filter(pk=endpoint.pk, organization_id=endpoint.organization_id).first()`. If it is `None`, raise `NotFound()`.
  5. Collect the changes: for each of `url`, `event_types` and `active` in `data`, the value differs from `fresh`. `event_types` is compared with `set(...)`.
  6. If there are no changes, return `fresh`: no write and no audit row.
  7. Otherwise set `old_active = fresh.active`, apply the changes, and save `update_fields=list(changes)`. Record `"webhook_endpoint.updated"` with `from_state` and `to_state` set to `"active"` or `"inactive"` from `old_active` and `fresh.active`, and `data=WebhookEndpointSerializer(fresh).data`.

**`webhooks/views.py`.** `WebhookEndpointViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`:
- `serializer_class = WebhookEndpointSerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN, "create": Role.ADMIN, "update": Role.ADMIN, "partial_update": Role.ADMIN}`.
- `get_queryset` returns `WebhookEndpoint.objects.filter(organization=self.organization).order_by("-id")`.
- `get_serializer_class` returns `WebhookEndpointWriteSerializer` for `create`, `update` and `partial_update`.
- `create` validates, calls `create_endpoint` inside `api_lock_conflict(tenancy.locking.ORGANIZATION_LOCKED)`, and returns 201 with `WebhookEndpointCreateSerializer`.
- `update` (PUT, full validation) and `partial_update` (PATCH, `partial=True`) call `get_object()`, validate, and call `update_endpoint` inside `api_lock_conflict(ENDPOINT_LOCKED)`. They return 200 with `WebhookEndpointSerializer`.
- There is no `destroy`.

**Routing.** `config/urls.py` adds `tenant_router.register("webhook-endpoints", WebhookEndpointViewSet, basename="webhook-endpoints")`.

**`tests/concurrent_scenarios/webhooks.py`** gains `concurrent_endpoint_deactivations() -> dict`. It builds an active endpoint and two admins, and two threads send `PATCH {"active": false}` through `race`. It returns `{"statuses": [...], "bodies": [...], "active": bool, "updated_rows": [[from_state, to_state], ...]}`.

**Tests in `tests/test_webhook_endpoints_api.py`.** Every 404 assertion checks the JSON body `{"detail": "Not found."}`.

*Create:*
- An `acme` admin posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "organization": <beta id>}`. The response is 201, the stored endpoint belongs to `acme`, and `active` is true.
- `url` `not a url` returns 400 with `{"url": ["Enter a valid URL."]}`, and nothing is created.
- All 13 names give 201, and the response lists all 13.

*Signing secret:*
- The 201 body has a non-empty `signing_secret` equal to the stored value.
- A client-sent `"signing_secret": "chosen-by-client"` is neither stored nor returned.
- Two creates return different secrets.
- An admin and an owner each `GET` the detail, `GET` the list and `PATCH {"url": "https://example.com/new"}`. None of the six bodies, list items included, has a `signing_secret` key.

*Event type validation.* Each of these leaves no endpoint created or changed:

| Request | Response |
|---|---|
| Create, and PATCH, with `event_types` containing `invoice.deleted` | 400 `{"event_types": ["Unknown event type: invoice.deleted."]}` |
| Create with `webhook_endpoint.updated` | 400 `{"event_types": ["Unknown event type: webhook_endpoint.updated."]}` |
| Create with `[]`, and PATCH and PUT with `[]` | 400 `{"event_types": ["Select at least one event type."]}` |
| Create with `["invoice.paid", "invoice.paid"]` | 400 `{"event_types": ["Duplicate event type: invoice.paid."]}` |
| Create with `["payment.created", "invoice.paid"]` | 201, and `event_types` is `["invoice.paid", "payment.created"]` in the response and in a later GET |

*Edits:*
- **Deactivating keeps deliveries.** The test records the ids, statuses and attempts of the endpoint's deliveries from `GET /api/orgs/acme/webhook-deliveries/`, then an admin sends `PATCH {"active": false}`. The list still shows every recorded id with the same status and attempts.
- **Changing event types keeps deliveries.** An endpoint subscribed to `invoice.paid` has one `invoice.paid` delivery. After `PATCH {"event_types": ["payment.created"]}` that delivery is still listed, and a following `record_event(..., "invoice.paid", ...)` creates no delivery for the endpoint.
- **Reordered event types change nothing.** On `["invoice.paid", "payment.created"]`, `PATCH ["payment.created", "invoice.paid"]` returns 200 with `["invoice.paid", "payment.created"]`, and the audit count is unchanged.
- **PUT.** A full body with a new `url` returns 200 and stores the change. A PUT that repeats the stored values returns 200 and writes no audit row.
- **Delete is not offered.** An owner's `DELETE` returns 405 with `{"detail": "Method \"DELETE\" not allowed."}`, and the endpoint exists.

*Audit:*
- A create writes exactly one `webhook_endpoint.created` row with the admin as actor, `from_state` null and `to_state` `active`.
- `PATCH {"active": false}` writes exactly one `webhook_endpoint.updated` row with the admin as actor, from `active` to `inactive`. Its `data` has no `signing_secret` key, and `json.dumps(row.data)` does not contain the secret value. The `WebhookDelivery` count is unchanged.
- An owner's URL change writes one `updated` row from `active` to `active`.
- A PATCH with the current `url` and `event_types` returns 200, and the audit count is unchanged.

*Lock order and races:*
- **Lock first.** With `block_statements`, the create's first statement starts with `UPDATE "tenancy_organization"` and the PATCH's with `UPDATE "webhooks_webhookendpoint"`. Every `SELECT` of `tenancy_membership` and `webhooks_webhookendpoint` in each block comes after it.
- **Hooks:**
  - At point `"webhooks.update_endpoint"`, a hook demotes the admin to `member`: the PATCH returns 403 with the permission body.
  - At point `"webhooks.create_endpoint"`, a hook deletes the admin's membership: the create returns 404 with `{"detail": "Not found."}`.
  - In both cases the endpoint is still active, no new endpoint exists, and the audit count is unchanged.
- **Write lock not taken.** With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the create returns 409 with `{"detail": "The organization is being changed by another request. Try again."}`. The PATCH returns 409 with `{"detail": "The webhook endpoint is being changed by another request. Try again."}`. Neither is 500, and the endpoint count, the fields and the audit count are unchanged.
- **Two deactivations at once.** `run_scenario("webhooks.concurrent_endpoint_deactivations", tmp_path)` gives two 200s, both bodies with `active` false, and neither status 500. `active` is false, and `updated_rows == [["active", "inactive"]]`.

**Tests in `tests/test_webhook_access.py`:**
- **Admin manages an endpoint.** An admin's create, retrieve and PATCH give 201, 200 and 200.
- **Member is refused.** A member's `GET` on the endpoint list, `GET` on the delivery list, `POST` on the endpoint list and `POST` on `redeliver/` for a `failed` delivery each return 403 with `{"detail": "You do not have permission to perform this action."}`. The endpoint and delivery rows are unchanged.
- **Viewer is refused.** A viewer's `GET` on the endpoint list and `GET` on a delivery detail each return 403 with the same body.
- **Non-member.** A `beta` admin's `GET` on `/api/orgs/acme/webhook-endpoints/` and `/api/orgs/acme/webhook-deliveries/` each return 404 with `{"detail": "Not found."}`, equal to the response for slug `no-such-org`.
- **Foreign id.** A `beta` admin's `GET /api/orgs/beta/webhook-endpoints/<acme endpoint id>/` returns 404 with `{"detail": "Not found."}`. Their `POST /api/orgs/beta/webhook-deliveries/<failed acme delivery id>/redeliver/` returns 404, and the delivery stays `failed`.
- **Lists are scoped.** An `acme` admin's lists on both viewsets contain only `acme` items.

**Exercise:** `uv run pytest tests/test_webhook_endpoints_api.py tests/test_webhook_access.py -q`, or `POST /api/orgs/<slug>/webhook-endpoints/` with an admin token.

Interfaces:
- Produces: `webhooks.messages.ENDPOINT_LOCKED`, `EVENT_TYPES_NOT_LIST`, `EVENT_TYPES_EMPTY`, `UNKNOWN_EVENT_TYPE`, `DUPLICATE_EVENT_TYPE` (values above)
- Produces: `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`)
- Produces: `webhooks.serializers.WebhookEndpointSerializer` (fields `("id", "organization", "url", "event_types", "active", "created_at")`), `WebhookEndpointCreateSerializer` (adds `"signing_secret"`), `WebhookEndpointWriteSerializer` (`url`, `event_types`, `active`)
- Produces: `webhooks.services.generate_signing_secret() -> str`
- Produces: `webhooks.services.create_endpoint(*, organization: Organization, actor, url: str, event_types: list[str], active: bool = True) -> WebhookEndpoint`
- Produces: `webhooks.services.update_endpoint(*, endpoint: WebhookEndpoint, actor, data: dict) -> WebhookEndpoint`
- Produces: `webhooks.views.WebhookEndpointViewSet`, routes `GET`/`POST /api/orgs/<slug>/webhook-endpoints/` and `GET`/`PUT`/`PATCH /api/orgs/<slug>/webhook-endpoints/<id>/`
- Produces: `tests.concurrent_scenarios.webhooks.concurrent_endpoint_deactivations() -> dict`
- Consumes: Block 4: route `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/`
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 1: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Consumes: Block 1: `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies: webhook-endpoints:
- "Closed list of event types": "Every known type is accepted", "Unknown event type is refused", "Webhook audit action is not an event type", "Empty event type list is refused", "Duplicate event type is refused", "Event types are stored in list order".
- "Create a webhook endpoint": "Endpoint is created in the caller's organization", "Invalid URL is refused".
- "Signing secret is generated and shown once": all four scenarios.
- "Edit and deactivate an endpoint without touching existing deliveries": "Deactivating keeps existing deliveries", "Changing event types keeps existing deliveries", "Reordered event types change nothing", "Delete is not offered", "Endpoint writes take the write lock first", "Two deactivations at the same time", "Caller demoted or removed before the change is made", "Write lock not taken in time".
- "Webhook state changes are audited": "Deactivating an endpoint is audited", "Endpoint creation is audited with its states", "URL change keeps the same states", "PATCH that changes nothing writes no row".

Satisfies: webhook-access:
- "Admins and owners read and manage webhooks (R18)": "Admin manages an endpoint".
- "Members and viewers are refused (R18)": "Member is refused", "Viewer is refused".
- "Non-members and other organizations' objects get 404 (R18)": "Non-member gets 404", "Foreign id under own slug gets 404", "Lists are scoped".

## 6. Operator admin for webhooks, and the final build verification report

This block registers both webhook models in Django admin, without tenant scoping. Endpoints can be added, edited and deleted there under the API's field rules. The signing secret is never shown, and `organization` is fixed after the endpoint is added. Deliveries are view-only. Admin writes no audit rows.

The block then produces the final verification report for the whole build. It runs the five commands from a fresh clone and measures the app size with `cloc`.

**`webhooks/admin.py`:**
- `WebhookEndpointAdminForm(forms.ModelForm)`:
  - `Meta.model = WebhookEndpoint`, `Meta.fields = ("organization", "url", "event_types", "active")`.
  - `clean_event_types` returns `normalize_event_types(self.cleaned_data["event_types"])`, so the admin shows the API's exact messages.
- `@admin.register(WebhookEndpoint) class WebhookEndpointAdmin(admin.ModelAdmin)`:
  - `form = WebhookEndpointAdminForm` and `fields = ("organization", "url", "event_types", "active")`.
  - `list_display = ("__str__", "organization", "url", "active", "created_at")` and `list_select_related = ("organization",)`.
  - `get_readonly_fields` returns `("organization",)` when `obj` is not `None`, and `()` otherwise.
  - `save_model` sets `obj.signing_secret = generate_signing_secret()` when `not change`, then calls `super().save_model(...)`.
  - `signing_secret` appears in no `fields`, `list_display`, `readonly_fields` or `search_fields`. The model field is `editable=False`.
  - Django's own delete view refuses an endpoint that has deliveries, because `WebhookDelivery.endpoint` is `PROTECT`. An endpoint with no deliveries is deleted.
  - No `record_event` call.
- `@admin.register(WebhookDelivery) class WebhookDeliveryAdmin(ViewOnlyAdmin)`, with `ViewOnlyAdmin` from `invoicing.admin`:
  - `list_display = ("__str__", "endpoint", "event_type", "status", "attempts", "next_attempt_at")`
  - `list_filter = ("status",)` and `list_select_related = ("endpoint",)`

**Tests in `tests/test_admin_webhooks.py`.** They use a superuser on a Django test `Client` with `force_login`.

*Registration and visibility:*
- `admin.site.is_registered(WebhookEndpoint)` and `admin.site.is_registered(WebhookDelivery)` are both true. `call_command("check", fail_level="WARNING")` raises nothing.
- The `/admin/webhooks/webhookendpoint/` changelist returns 200 and lists the endpoints of `acme` and `beta`. The `/admin/webhooks/webhookdelivery/` changelist returns 200 and lists deliveries of both organizations.

*Signing secret:*
- The endpoint changelist and change page both return 200. Neither body contains the stored `signing_secret` value or `name="signing_secret"`.
- **Add form.** A GET of the add page has no `signing_secret` field. Posting it with `organization`, `url` `https://example.com/hook`, `event_types` `'["invoice.paid"]'` and `active` `on` returns 302. The created endpoint has a non-empty `signing_secret`.

*Field rules:*
- **Unknown event type.** Posting the add form with `event_types` `'["invoice.deleted"]'` returns 200, with `response.context_data["adminform"].form.errors["event_types"] == ["Unknown event type: invoice.deleted."]`. No endpoint is created. The change form of an endpoint on `["invoice.paid"]`, posted with `'["invoice.deleted"]'`, shows the same error, and its `event_types` is still `["invoice.paid"]`.
- **Invalid URL.** `url` `not a url` returns 200 with `form.errors["url"] == ["Enter a valid URL."]`, and no endpoint is created.
- **Organization is fixed.** An `acme` endpoint has one delivery. Its change page shows `organization` as read-only, with no `name="organization"` input. Posting the change form with `organization` set to `beta`'s id leaves the endpoint in `acme`. A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/` does not include the delivery, and an `acme` admin's list does.

*Deletes:*
- **Endpoint with a delivery.** Posting `{"post": "yes"}` to `/admin/webhooks/webhookendpoint/<id>/delete/` returns 200 with a non-empty `response.context_data["protected"]`. The endpoint and the delivery still exist with the field values read before. `endpoint.delete()` raises `ProtectedError`.
- **Endpoint with no deliveries.** The same POST returns 302, and the endpoint no longer exists.

*Deliveries are view-only:*
- `GET /admin/webhooks/webhookdelivery/add/` returns 403.
- Posting the change form of a pending delivery with `status` `succeeded` returns 403.
- Posting `{"post": "yes"}` to its delete page returns 403.
- A `GET` of its change page returns 200.
- The delivery's `status`, `attempts`, `next_attempt_at` and `last_error` equal the values read before.

*No audit rows:*
- A superuser adds an endpoint, then posts its change form with `active` unchecked. Both changes are stored, and the `AuditLog` count is unchanged.

**Final verification report.** Write it to `specs/changes/invoicing-api/components/webhooks-store/verification.md`. It is produced from a fresh `git clone` of `main` after the merge. Before the merge it is produced from the component branch head, and the report names the cloned commit SHA.

1. Run `uv sync`. This is the only step allowed to use the network.
2. With `UV_OFFLINE=1` and network services unavailable, run each of these and record its exit code and proving output line:
   - `uv run ruff check .`
   - `uv run python manage.py check`
   - `uv run pytest -q`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py migrate`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py makemigrations --check --dry-run`, which must print `No changes detected`
3. Only if `cloc` is already on `PATH`, run `cloc --include-lang=Python tenancy customers catalog audit invoicing payments subscriptions webhooks config --exclude-dir=migrations,tests`.
   - Never install `cloc`, and never add it to `pyproject.toml`.
   - If `cloc` is missing or fails, mark the size `not measured`, quote the error output, and do not claim the 3,000-line goal.
   - If the Python `code` figure is below 3,000, state the exact figure and the shortfall, and add no scope or padding.
4. The report holds a table with exactly six rows: the five commands plus `cloc`.
   - Each command row is marked `pass` or `fail`. The `cloc` row is marked `pass`, `fail` or `not measured`.
   - Each row quotes one output line from that run, such as the `pytest -q` summary line, `No changes detected`, the `cloc` `Python` line, or its error.

**Exercise:** `uv run pytest tests/test_admin_webhooks.py tests/test_smoke.py -q`, then the report commands above from a fresh clone.

Interfaces:
- Produces: `webhooks.admin.WebhookEndpointAdminForm(forms.ModelForm)`, `webhooks.admin.WebhookEndpointAdmin(admin.ModelAdmin)`, `webhooks.admin.WebhookDeliveryAdmin(ViewOnlyAdmin)`
- Produces: `specs/changes/invoicing-api/components/webhooks-store/verification.md` (six-row pass/fail table)
- Consumes: Block 5: `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`)
- Consumes: Block 5: `webhooks.services.generate_signing_secret() -> str`
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 1: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies: webhook-endpoints:
- "Webhook endpoint model and registration": "App and admin check clean" (admin half), "Endpoint is visible in admin across organizations", "Admin pages never show the signing secret", "Endpoint added in admin gets a generated secret", "Admin refuses an unknown event type", "Admin refuses an invalid URL", "Endpoint organization cannot be changed in admin".
- "Edit and deactivate an endpoint without touching existing deliveries": "Admin delete of an endpoint with deliveries is refused" (admin page half), "Endpoint without deliveries can be deleted in admin".
- "Webhook state changes are audited": "Admin changes write no audit row".

Satisfies: webhook-event-fanout ("Webhook delivery model and registration": "Delivery is visible in admin", "Delivery cannot be added, changed or deleted in admin").

Satisfies: build-verification ("Fresh clone passes every check": "All commands pass"; "Measured app size": "cloc count is reported", "cloc is unavailable"; "Verification table": "Table lists every command with proof").