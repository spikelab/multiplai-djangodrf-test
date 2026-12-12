# Tasks: webhooks-store (component D)

## 1. Webhooks app and fan-out: one pending delivery per active subscribed endpoint

This block adds the `webhooks` app, its two models and its migration. It also changes `audit.services.record_event` so that each of the 13 event types writes one pending `WebhookDelivery` per active subscribed endpoint of the event's organization. The deliveries are written in the same transaction as the audit row. Any other audit action writes only the audit row. Once the block is done, any existing action produces stored deliveries, such as `finalize_invoice`, `create_membership` or `manage.py run_billing`. Run `uv run pytest tests/test_webhook_fanout.py tests/test_layering.py tests/test_migrations.py -q` to check it.

**Code from earlier components that this block uses** (checked at this commit):
- `audit.services.record_event(organization, actor, action, obj, from_state, to_state, data, *, object_id=None) -> AuditLog`
- `tenancy.services.create_membership` / `update_membership` / `delete_membership`
- `invoicing.services.finalize_invoice(invoice, *, actor, issued_at=None, require_role=None)`, `void_invoice(*, invoice, actor)`, `mark_uncollectible(*, invoice, actor)`
- `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role=...)`, `record_refund(*, payment, amount, reason, actor)`, `issue_credit_note(*, invoice, amount, reason, actor)`
- `subscriptions.services.create_subscription(*, organization, customer_id, price_id, actor)`, `cancel_subscription(*, subscription, at_period_end, actor, require_role=...)`
- the `run_billing` command
- `tests.factories.make_org`, `make_membership`, `make_customer`, `make_product`, `make_price`, `make_invoice`, `make_line`, `make_subscription`
- `tests.clock.freeze`

**`config/settings.py`.** Append `"webhooks"` to `INSTALLED_APPS`, directly after `"subscriptions"`. `tests/test_settings.py` already expects it in that position in `LATER_COMPONENT_APPS`.

**`webhooks/apps.py`.** `WebhooksConfig(AppConfig)` with `name = "webhooks"`.

**`webhooks/events.py`.** `EVENT_TYPES` is a tuple of the 13 names in this order:
1. `"invoice.finalized"`
2. `"invoice.paid"`
3. `"invoice.voided"`
4. `"invoice.marked_uncollectible"`
5. `"payment.created"`
6. `"refund.created"`
7. `"credit_note.created"`
8. `"subscription.created"`
9. `"subscription.renewed"`
10. `"subscription.canceled"`
11. `"membership.created"`
12. `"membership.updated"`
13. `"membership.deleted"`

**`webhooks/models.py`:**
- `DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`.
- `WebhookEndpoint`:
  - `organization = ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="webhook_endpoints")`
  - `url = URLField(max_length=200)`
  - `event_types = JSONField(default=list)`
  - `active = BooleanField(default=True)`
  - `signing_secret = CharField(max_length=64, editable=False)`
  - `created_at = DateTimeField(auto_now_add=True)`
  - `__str__` returns `f"{self.url} (org {self.organization_id})"`
- `WebhookDelivery`:
  - `endpoint = ForeignKey("webhooks.WebhookEndpoint", on_delete=PROTECT, related_name="deliveries")`
  - `event_type = CharField(max_length=64)`
  - `payload = JSONField()`
  - `status = CharField(max_length=16, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING)`
  - `attempts = PositiveIntegerField(default=0)`
  - `next_attempt_at = DateTimeField(null=True)`
  - `last_error = TextField(default="", blank=True)`
  - `created_at = DateTimeField(auto_now_add=True)`
  - `__str__` returns `f"{self.event_type} -> endpoint {self.endpoint_id} ({self.status})"`
- Generate `webhooks/migrations/0001_initial.py` with `uv run python manage.py makemigrations webhooks`. It depends on `("tenancy", "0004_organization_slug_unique")`.

**`webhooks/services.py`:**
- `generate_signing_secret() -> str` returns `secrets.token_urlsafe(32)`.
- `enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]` works as follows:
  - It returns `[]` without a query unless `entry.action in EVENT_TYPES`.
  - It reads `WebhookEndpoint.objects.filter(organization_id=entry.organization_id, active=True).order_by("id")` and keeps the endpoints where `entry.action in ep.event_types`. The filter runs in Python because SQLite has no JSON `contains`.
  - It builds `payload = {"type": entry.action, "created_at": serializers.DateTimeField().to_representation(entry.created_at), "organization": entry.organization.slug, "data": entry.data}`. It reuses the audit row's snapshot and takes no snapshot of its own.
  - It inserts with `bulk_create`, using `event_type=entry.action`, `status=PENDING`, `attempts=0`, `last_error=""` and `next_attempt_at=timezone.now()` (through `from django.utils import timezone`).

**`audit/services.py`.** `record_event` keeps its signature. It stores the created row as `entry`, then runs `from webhooks.services import enqueue_deliveries` inside the function and calls `enqueue_deliveries(entry)`, then returns `entry`. Because the call runs in the caller's transaction, a rollback removes the audit row and its deliveries together.

**`tests/test_layering.py`:**
- Add `"webhooks"` to `PACKAGES`.
- Add `ALLOWED["webhooks"] = {"tenancy", "customers", "catalog", "audit", "invoicing", "payments", "subscriptions"}`.
- Sanction the single upward edge from `audit` to `webhooks.services` (D7), and record it in the module docstring.
- Add a new test, `test_scan_sees_the_audit_to_webhooks_fanout_edge`. It asserts that `"webhooks.services.enqueue_deliveries"` is among the edges of `audit`.

**`tests/test_migrations.py`.** Add a test that runs `migrate --noinput` on an empty file. It checks that `webhooks_webhookendpoint` and `webhooks_webhookdelivery` exist and that `("webhooks", "0001_initial")` is applied. `test_models_and_migrations_agree` must still print `No changes detected`.

**`tests/factories.py`:**
- `make_webhook_endpoint(organization=None, **kw)`. Defaults: `url=f"https://example.com/hook-{n}"`, `event_types=list(EVENT_TYPES)`, `active=True` and `signing_secret=generate_signing_secret()`.
- `make_webhook_delivery(endpoint=None, **kw)`. Defaults:
  - `event_type="invoice.paid"`
  - `payload={"type": "invoice.paid", "created_at": "2026-01-01T00:00:00Z", "organization": endpoint.organization.slug, "data": {}}`
  - `status="pending"`, `attempts=0`, `next_attempt_at=timezone.now()` and `last_error=""`

**Tests in `tests/test_webhook_fanout.py`.**

*Setup and model rules:*
- `"webhooks"` is the last entry of `INSTALLED_APPS`.
- `call_command("check", fail_level="WARNING")` raises nothing.
- Two `make_webhook_endpoint()` rows have different non-empty secrets.
- An endpoint with one delivery raises `django.db.models.ProtectedError` on `endpoint.delete()`.
- An organization whose only dependent rows are such an endpoint and its delivery raises `ProtectedError` on `org.delete()`. The organization, the endpoint and the delivery all still exist.

*Each of the 13 event types fans out* (parametrized over `EVENT_TYPES`). First build the records the action needs in organization `acme`, with an owner as the actor. Then create these endpoints:
- two active endpoints subscribed to `[T]`;
- one inactive endpoint subscribed to `[T]`;
- one active endpoint subscribed only to a decoy type: `["membership.deleted"]` for the 10 non-membership types, and `["refund.created"]` for the three membership types. The action never produces the decoy type;
- one active endpoint in `beta` subscribed to `[T]`.

Then trigger the event with this action:

| T | Action |
|---|---|
| `invoice.finalized` | `finalize_invoice(draft_with_line, actor=owner)` |
| `invoice.paid` | `record_payment(invoice=open_inv, amount=open_inv.amount_due, method="card", actor=owner)` |
| `invoice.voided` | `void_invoice(invoice=open_inv, actor=owner)` |
| `invoice.marked_uncollectible` | `mark_uncollectible(invoice=open_inv, actor=owner)` |
| `payment.created` | `record_payment(invoice=open_inv, amount=100, method="card", actor=owner)` |
| `refund.created` | `record_refund(payment=p, amount=50, reason="r", actor=owner)` |
| `credit_note.created` | `issue_credit_note(invoice=open_inv, amount=100, reason="r", actor=owner)` |
| `subscription.created` | `create_subscription(organization=acme, customer_id=c.pk, price_id=recurring.pk, actor=owner)` |
| `subscription.renewed` | `call_command("run_billing", f"--now={iso}")`, where the subscription has exactly one period due |
| `subscription.canceled` | `cancel_subscription(subscription=s, at_period_end=False, actor=owner)` |
| `membership.created` | `create_membership(organization=acme, actor=owner, username=u.username, role="member")` |
| `membership.updated` | `update_membership(membership=m, actor=owner, data={"role": "viewer"})` |
| `membership.deleted` | `delete_membership(membership=m, actor=owner)` |

`open_inv` is a draft with one 1000-unit line, finalized before the endpoints are created. After the action:
- Each of the two active subscribed endpoints has exactly one delivery, with `event_type == T`, `status == "pending"`, `attempts == 0` and `last_error == ""`.
- The inactive, decoy and `beta` endpoints have no delivery at all.
- Every payload has exactly the keys `{"type", "created_at", "organization", "data"}`.

*Other fan-out scenarios:*
- **Timing.** With the clock frozen at T0, a new delivery's `next_attempt_at == T0`.
- **`run_billing` renewals fan out.** One active endpoint is subscribed to `subscription.renewed`. A run that bills one period leaves exactly one pending `subscription.renewed` delivery for it.
- **Payload for a finalized invoice.** In `acme`, `type` is `invoice.finalized` and `organization` is `"acme"`. `created_at` equals `DateTimeField().to_representation(audit_row.created_at)`. `data` equals `audit_row.data`, and also equals `json.loads(JSONRenderer().render(InvoiceReadSerializer(fresh_invoice).data))`.
- **Payload for a deleted membership.** The test captures `MembershipSerializer(m).data` before `delete_membership`. The delivery's `data` equals the captured output, including `id`, and equals the `membership.deleted` audit row's `data`. That row's `object_id` equals the deleted id.
- **Audit action outside the list.** `record_event(acme, None, "customer.archived", customer, "active", "archived", {})` runs in an organization whose one active endpoint is subscribed to all 13 types. It writes exactly one `customer.archived` audit row, and the `WebhookDelivery` count is unchanged.
- **Organization with no endpoints.** `record_event(..., "invoice.paid", ...)` writes its audit row, and the `WebhookDelivery` count is unchanged.
- **Rollback.** The test calls `record_event(acme, None, "invoice.paid", invoice, "open", "paid", {})` inside `transaction.atomic()` with one subscribed active endpoint, then raises `RuntimeError` before the block ends. Afterwards, the `AuditLog` and `WebhookDelivery` counts equal those captured before the block.

*Regression check:* the full existing suite (`uv run pytest -q`) still passes after the `record_event` edit. The new `SELECT` of `webhooks_webhookendpoint` comes after the audit `INSERT`, so no existing lock-order test changes.

Interfaces:
- Produces: `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above)
- Produces: `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`
- Produces: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Produces: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Produces: `webhooks.services.generate_signing_secret() -> str`
- Produces: `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`
- Produces: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Produces: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-event-fanout:
  - "One pending delivery per active subscribed endpoint": "Each of the 13 event types fans out", "run_billing renewals fan out", "Organization with no endpoints".
  - "Delivery payload form": "Payload for a finalized invoice", "Payload for a deleted membership".
  - "Deliveries share the audit row's transaction": "Failure after record_event rolls back both".
- webhook-endpoints:
  - "Webhook endpoint model and registration": "App and admin check clean" (the app half).
  - "Closed list of event types": "Audit action outside the list creates no delivery".
  - "Edit and deactivate an endpoint without touching existing deliveries": the `delete()` raises `ProtectedError` parts of "Admin delete of an endpoint with deliveries is refused" and "Admin delete of an organization with deliveries is refused".

## 2. `record_attempt`: success, exponential backoff and S6 refusal of finished deliveries

This block adds `webhooks.services.record_attempt(delivery, ok, error=None)`. It records the outcome of one delivery attempt, checked against a fresh read taken after SQLite's write lock:
- A success sets `succeeded`.
- Failures back off by 1, 2, 4, 8 and 16 minutes, and the fifth failure sets `failed` while keeping `next_attempt_at`.
- A delivery that is already `succeeded` or `failed` is refused (S6).

Only the final outcomes are audited. Run `uv run pytest tests/test_webhook_delivery_retry.py -q` to check it.

**`webhooks/messages.py`.** `DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`

**`webhooks/serializers.py`.** `WebhookDeliverySerializer(serializers.ModelSerializer)` has `fields = ("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, and `read_only_fields` is the same tuple. It is the delivery read form and the audit `data`.

**`webhooks/services.py`:**
- `MAX_ATTEMPTS = 5`
- `class DeliveryNotPending(Exception)`
- `record_attempt(delivery, ok, error=None)`, using `from tenancy import hooks, locking` and `from audit import services as audit_services`:
  1. Call `hooks.before_transaction("webhooks.record_attempt", delivery_id=delivery.pk)`, then open `transaction.atomic()`.
  2. Call `locking.lock_row(WebhookDelivery, delivery.pk)`.
  3. Re-read with `fresh = WebhookDelivery.objects.select_related("endpoint__organization").get(pk=delivery.pk)`. Never use `select_for_update` or any field of the passed instance.
  4. If `fresh.status != DeliveryStatus.PENDING`, raise `DeliveryNotPending(DELIVERY_NOT_PENDING.format(id=fresh.pk, status=fresh.status))` and write nothing.
  5. Set `fresh.attempts += 1`.
  6. If `ok`:
     - set `status = SUCCEEDED` and `next_attempt_at = None`;
     - save with `update_fields=["attempts", "status", "next_attempt_at"]`;
     - call `audit_services.record_event(fresh.endpoint.organization, None, "webhook_delivery.succeeded", fresh, DeliveryStatus.PENDING, DeliveryStatus.SUCCEEDED, WebhookDeliverySerializer(fresh).data)`.
  7. If not `ok`:
     - set `last_error = error or ""` and `next_attempt_at = timezone.now() + timedelta(minutes=2 ** (fresh.attempts - 1))`;
     - if `fresh.attempts >= MAX_ATTEMPTS`, set `status = FAILED` and keep `next_attempt_at`;
     - save with `update_fields=["attempts", "status", "next_attempt_at", "last_error"]`;
     - only on the move to `failed`, call `record_event(..., "webhook_delivery.failed", fresh, DeliveryStatus.PENDING, DeliveryStatus.FAILED, ...)` with a `None` actor. Failures 1–4 write no audit row.
  8. Return `fresh`.
- `record_attempt` never catches or converts `OperationalError`. A locked database reaches the caller unchanged.

**`tests/concurrent_scenarios/__init__.py`.** Add `race_calls(*calls) -> list[dict]`. It works like `race`: one daemon thread per call on a `threading.Barrier(len(calls))`, `connections.close_all()` in `finally`, and a `RuntimeError` for a hung or missing result. Each result is `{"returned": bool, "error_type": str | None, "error": str | None}`, where a raised exception gives `type(exc).__name__` and `str(exc)`.

**`tests/concurrent_scenarios/webhooks.py`:**
- `concurrent_final_attempts() -> dict` builds a pending delivery with `attempts=0`. Two threads each load their own instance with `WebhookDelivery.objects.get(pk=...)` and call `record_attempt(instance, ok=True)`. It returns `{"results": [...], "status": str, "attempts": int, "succeeded_rows": int}`.
- `concurrent_failures() -> dict` does the same with `record_attempt(instance, ok=False, error="x")`. It returns `{"results": [...], "status": str, "attempts": int}`.

**Tests in `tests/test_webhook_delivery_retry.py`.**

*Success and backoff:*
- **Success on first attempt.** The delivery becomes `succeeded` with `attempts == 1` and `next_attempt_at is None`.
- **Success after earlier failures.** A pending delivery with `attempts=2` becomes `succeeded` with `attempts == 3` and `next_attempt_at is None`.
- **Five failures follow the schedule.** The clock is frozen at T with `tests.clock.freeze`. The test makes five calls `record_attempt(d, ok=False, error=f"timeout {n}")` and re-reads the row after each.
  - After calls 1–4 the row is `pending`, with `attempts` 1–4, `next_attempt_at` T+1, T+2, T+4 and T+8 minutes, and `last_error` `timeout 1` to `timeout 4`.
  - After call 5 it is `failed`, with `attempts == 5`, `next_attempt_at == T + 16 min` and `last_error == "timeout 5"`.

*Audit of the final outcomes:*
- One delivery gets `ok=True`; another gets five failures.
- Exactly one `webhook_delivery.succeeded` row exists for the first, from `pending` to `succeeded`. Exactly one `webhook_delivery.failed` row exists for the second, from `pending` to `failed`.
- Both rows have `object_type == "webhookdelivery"` and a null actor, and the first four failures wrote no row.
- Neither action created a `WebhookDelivery`, even with an active endpoint in that organization subscribed to all 13 types.

*S6 and stale reads:*
- `test_S6_record_attempt_on_succeeded_delivery` and `test_S6_record_attempt_on_failed_delivery`:
  - The test captures `status`, `attempts`, `next_attempt_at` and `last_error` from the database.
  - A call with `ok=True` and a call with `ok=False` each raise `DeliveryNotPending`, with message `f"Delivery {id} is succeeded; only pending deliveries accept attempts."` or the `failed` equivalent.
  - The re-read values equal the captured ones, and the audit count is unchanged.
- **Stale in-memory instance.** The test loads a pending delivery, then runs `WebhookDelivery.objects.filter(pk=...).update(status="succeeded")`. `record_attempt(stale, ok=True)` raises `DeliveryNotPending`, and the stored row is unchanged.

*Lock order and locked database:*
- **Lock first.** With `CaptureQueriesContext` and `tests.sql.block_statements`, the first statement of the block starts with `UPDATE "webhooks_webhookdelivery"`, and every `SELECT` of `webhooks_webhookdelivery` in the block comes after it.
- **Write lock not taken in time.** With `tenancy.locking.lock_row` patched to raise `django.db.OperationalError("database is locked")`, `record_attempt(d, ok=True)` raises `OperationalError` whose message contains `database is locked`. The four fields and the audit count are unchanged.

*Concurrency on a file database (subprocess):*
- `test_S6_concurrent_final_attempts`: `run_scenario("webhooks.concurrent_final_attempts", tmp_path)`.
  - Exactly one result has `returned` true. The other has `error_type == "DeliveryNotPending"` with the message above.
  - No result has `error_type == "OperationalError"`.
  - The final row is `succeeded` with `attempts == 1`, and `succeeded_rows == 1`.
- `test_S6_concurrent_failures_both_count`: both results returned, the status is `pending`, and `attempts == 2`.

*Network blocked:*
- **Fan-out with network blocked.** The test runs `monkeypatch.setattr(socket.socket, "connect", recorder)`, where `recorder` appends to a list and raises `OSError`. Then, with one active endpoint subscribed to all 13 types, it calls `record_event(org, None, T, org, None, None, {})` for each of the 13 types. Next it calls `record_attempt(ok=True)` on one resulting delivery and `record_attempt(ok=False, error="x")` on another.
  - The recorder list is empty, and 13 deliveries exist.
  - The two attempted deliveries are `succeeded` with `attempts == 1` and `pending` with `attempts == 1`.
- `grep -rn "socket\|urllib\|http.client\|requests" webhooks/` matches nothing in the app code.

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

Satisfies:
- webhook-delivery-retry:
  - "Recording a successful attempt": "Success on first attempt".
  - "Exponential backoff on failure": "Five failures follow the schedule", "Success after earlier failures".
  - "S6 – attempts on a finished delivery are refused": "test_S6_record_attempt_on_succeeded_delivery", "test_S6_record_attempt_on_failed_delivery", "Stale in-memory instance cannot bypass the check", "test_S6_concurrent_final_attempts", "test_S6_concurrent_failures_both_count", "Write lock not taken in time".
- webhook-endpoints: "Webhook state changes are audited": "Final attempt outcomes are audited".
- webhook-event-fanout: "Nothing is sent": "Fan-out with network blocked".

## 3. Read-only webhook delivery API for admins and owners

This block serves `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/` to admins and owners. Each item uses the eight-field delivery read form. Access works like this:
- Members and viewers get 403.
- Non-members, and ids from another organization, get 404.
- Every write method gets 405.

Run `uv run pytest tests/test_webhook_deliveries_api.py -q` to check it, or send that GET with an owner token.

**`webhooks/views.py`.** `WebhookDeliveryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`:
- `serializer_class = WebhookDeliverySerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN}`. Because the viewset is read-only, `write_min_role()` returns `admin`. A member therefore gets 403 on a method the route does not offer, and an admin or owner gets 405.
- `get_queryset()` returns `WebhookDelivery.objects.filter(endpoint__organization=self.organization).select_related("endpoint").order_by("-id")`.

**Routing.** In `config/urls.py`, add `tenant_router.register("webhook-deliveries", WebhookDeliveryViewSet, basename="webhook-deliveries")` after the `subscriptions` line.

**Tests in `tests/test_webhook_deliveries_api.py`.** Every 404 assertion checks the body `{"detail": "Not found."}`.

*Reads:*
- **Owner reads.** An owner lists while a `failed` delivery with `last_error = "timeout"` exists.
  - The response is 200 with `count`, `next` and `previous`.
  - The delivery's item has exactly the keys `{"id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error"}`.
  - `payload` equals the stored payload, and `last_error == "timeout"`.
- An admin's GET on the detail returns 200 with the same eight keys.
- **Lists are scoped.** Endpoints and deliveries exist in `acme` and `beta`. An `acme` admin's list holds only deliveries whose endpoint belongs to `acme`.
- **Query count.** The list's query count is the same for 1 and for 10 deliveries (`django_assert_num_queries`).

*Refusals:*
- A member's GET on the list returns 403 with `{"detail": "You do not have permission to perform this action."}`. So does a viewer's GET on a delivery detail.
- A `beta` admin's `GET /api/orgs/acme/webhook-deliveries/` returns 404, with the same body as `GET /api/orgs/no-such-org/webhook-deliveries/`.
- A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/<acme delivery id>/` returns 404.
- An unauthenticated GET returns 401.
- An owner's `PATCH {"status": "succeeded"}` returns 405 with `{"detail": "Method \"PATCH\" not allowed."}`, and the delivery is unchanged. PUT and DELETE return 405 too.
- An owner's POST to the list returns 405, and the `WebhookDelivery` count is unchanged.
- A member's POST to the list returns 403, because the role check runs before the 405.

Interfaces:
- Produces: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 2: `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only)
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-access:
  - "Admins and owners read and manage webhooks (R18)": "Owner reads deliveries with payload and last error".
  - "Members and viewers are refused (R18)": the delivery-list GET part of "Member is refused" and the delivery-detail part of "Viewer is refused".
  - "Non-members and other organizations' objects get 404 (R18)": the deliveries part of "Non-member gets 404", and the deliveries part of "Lists are scoped".
- webhook-redelivery: "Deliveries are otherwise read-only": "Owner cannot edit a delivery", "Owner cannot create a delivery".

## 4. Redeliver a failed webhook delivery

This block adds `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/` for admins and owners. It resets a `failed` delivery to `pending` with `attempts = 0`, `last_error = ""` and `next_attempt_at = now`, and returns 200 with the delivery read form. Every check runs on a fresh read taken after the delivery's write lock. A delivery that is not failed gets 409, and the reset and its `webhook_delivery.redelivered` audit row are written together. Run `uv run pytest tests/test_webhook_redelivery.py -q` to check it.

**`webhooks/messages.py`** gains:
- `ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`
- `DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`

**`webhooks/services.py`.** `redeliver(*, delivery, actor)` runs these steps:
1. Call `hooks.before_transaction("webhooks.redeliver", delivery_id=delivery.pk)`, then open `transaction.atomic()`.
2. Call `locking.lock_row(WebhookDelivery, delivery.pk)`.
3. Call `recheck_caller(organization_id=delivery.endpoint.organization_id, user=actor, min_role=Role.ADMIN)`. It raises 404 when the membership is gone and 403 when the role is below admin. The organization never changes after an endpoint is created, so its id is safe to take from the instance.
4. Re-read with `fresh = WebhookDelivery.objects.select_for_update().select_related("endpoint__organization").filter(pk=delivery.pk).first()`. If it is `None`, raise `NotFound()`.
5. If `fresh.status != DeliveryStatus.FAILED`, raise `tenancy.exceptions.Conflict(ONLY_FAILED_REDELIVER)`.
6. Set `status = PENDING`, `attempts = 0`, `last_error = ""` and `next_attempt_at = timezone.now()`. Save with `update_fields=["status", "attempts", "last_error", "next_attempt_at"]`.
7. Call `audit_services.record_event(fresh.endpoint.organization, actor, "webhook_delivery.redelivered", fresh, DeliveryStatus.FAILED, DeliveryStatus.PENDING, WebhookDeliverySerializer(fresh).data)`.
8. Return `fresh`.

**`webhooks/views.py`.** `WebhookDeliveryViewSet` gains `@action(detail=True, methods=["post"]) def redeliver(self, request, *args, **kwargs)`:
- It calls `self.get_object()`, so a foreign or unknown id gets 404 `{"detail": "Not found."}`.
- It calls `services.redeliver(delivery=..., actor=request.user)` inside `locking.api_lock_conflict(DELIVERY_LOCKED)`.
- It returns `Response(WebhookDeliverySerializer(result).data)`.
- `min_roles` gains `"redeliver": Role.ADMIN`.

**`tests/concurrent_scenarios/webhooks.py`.** Add `concurrent_redelivers() -> dict`. It builds a `failed` delivery with `attempts=5` and two admins, and two threads POST to `redeliver/` through `race`. It returns `{"statuses": [...], "bodies": [...], "status": str, "attempts": int, "redelivered_rows": int}`.

**Tests in `tests/test_webhook_redelivery.py`.**

*Successful redeliver:*
- An admin redelivers a `failed` delivery with `attempts=5` while the clock is frozen.
  - The response is 200, and both the response and the stored row show `status == "pending"` and `attempts == 0`.
  - The stored row also has `last_error == ""` and `next_attempt_at` equal to the frozen request time.
- **Accepts attempts again.** After a redeliver, `record_attempt(d, ok=False, error="x")` at frozen time T2 leaves the delivery `pending`, with `attempts == 1` and `next_attempt_at == T2 + 1 min`.
- **Audited.** After an owner redelivers, exactly one new `webhook_delivery.redelivered` row exists for the delivery. It has the owner as actor, `from_state == "failed"` and `to_state == "pending"`. The `WebhookDelivery` count is unchanged.

*Refusals:*
- A `pending` delivery redelivered by an admin returns 409 with `{"detail": "Only failed deliveries can be redelivered."}`. So does a `succeeded` delivery redelivered by an owner. In both cases the captured `status`, `attempts`, `next_attempt_at` and `last_error` are unchanged.
- **Refused changes write no audit row.** An admin redelivers a `pending` delivery and gets 409. Then `record_attempt` on a `succeeded` delivery raises `DeliveryNotPending`. The audit count is unchanged.
- A member's POST to `redeliver/` on a `failed` delivery returns 403 with the permission body. So does a viewer's. The delivery stays `failed`.
- A `beta` admin's `POST /api/orgs/beta/webhook-deliveries/<failed acme delivery id>/redeliver/` returns 404 with `{"detail": "Not found."}`, and the `acme` delivery stays `failed`.

*Lock order and races:*
- **Lock first.** With `block_statements`, the first statement starts with `UPDATE "webhooks_webhookdelivery"`. Every `SELECT` of `tenancy_membership` and of `webhooks_webhookdelivery` in the block comes after it.
- **Demoted.** A hook on `tenancy.hooks.before_transaction` at point `"webhooks.redeliver"` sets the admin's role to `member`.
  - The response is 403 with the permission body.
  - The delivery is still `failed`, with the captured `attempts`, `next_attempt_at` and `last_error`.
  - The audit count is unchanged.
- **Removed.** The same hook deletes the admin's membership. The response is 404 with `{"detail": "Not found."}`, and the delivery and audit count are unchanged in the same way.
- **Write lock not taken in time.** With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the response is 409 with `{"detail": "The delivery is being changed by another request. Try again."}`. The delivery is still `failed` and unchanged, and the audit count is unchanged.
- **Two redelivers at the same time.** `run_scenario("webhooks.concurrent_redelivers", tmp_path)`:
  - The statuses sort to `[200, 409]`. The 409 body is `{"detail": "Only failed deliveries can be redelivered."}`, and neither status is 500.
  - The final row is `pending` with `attempts == 0`, and `redelivered_rows == 1`.

Interfaces:
- Produces: `webhooks.messages.ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`, `webhooks.messages.DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`
- Produces: `webhooks.services.redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery`
- Produces: route `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/`
- Produces: `tests.concurrent_scenarios.webhooks.concurrent_redelivers() -> dict`
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 2: `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`
- Consumes: Block 2: `webhooks.services.DeliveryNotPending(Exception)`
- Consumes: Block 2: `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only)
- Consumes: Block 1: `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-redelivery:
  - "Redeliver a failed delivery": "Failed delivery becomes pending again", "Redelivered delivery accepts attempts again".
  - "Only failed deliveries can be redelivered": "Redeliver a pending delivery", "Redeliver a succeeded delivery", "Two redelivers at the same time", "Caller's role is re-checked on the fresh read", "Caller removed before the redeliver is made", "Write lock not taken in time".
- webhook-endpoints: "Webhook state changes are audited": "Redelivery is audited", "Refused changes write no audit row".
- webhook-access: the redeliver part of "Member is refused", and the redeliver part of "Foreign id under own slug gets 404".

## 5. Webhook endpoint API: create with a one-time secret, read, PUT and PATCH

This block serves these routes to admins and owners:
- `GET` and `POST /api/orgs/<slug>/webhook-endpoints/`
- `GET`, `PUT` and `PATCH /api/orgs/<slug>/webhook-endpoints/<id>/`

Its rules:
- Create generates the signing secret and returns it only in the 201 response.
- `event_types` must be a non-empty set of the 13 names with no repeats. It is stored in the order of `EVENT_TYPES`.
- Every write is a guarded change that writes its audit row in the same transaction.
- Edits and deactivation apply only to future events.
- DELETE is not offered.

Run `uv run pytest tests/test_webhook_endpoints_api.py tests/test_webhook_access.py -q` to check it, or POST an endpoint with an admin token.

**`webhooks/messages.py`** gains:
- `ENDPOINT_LOCKED = "The webhook endpoint is being changed by another request. Try again."`
- `EVENT_TYPES_NOT_LIST = "Enter a list of event type names."`
- `EVENT_TYPES_EMPTY = "Select at least one event type."`
- `UNKNOWN_EVENT_TYPE = "Unknown event type: {name}."`
- `DUPLICATE_EVENT_TYPE = "Duplicate event type: {name}."`

**`webhooks/events.py`.** `normalize_event_types(value: object) -> list[str]` raises `django.core.exceptions.ValidationError(message)`. It applies these checks in order:
1. Not a `list`, or an item that is not a `str`: `EVENT_TYPES_NOT_LIST`. Only the admin can reach this check, because DRF's `ListField` refuses those values first.
2. An empty list: `EVENT_TYPES_EMPTY`.
3. Walk the names in the order sent. The first name not in `EVENT_TYPES` gets `UNKNOWN_EVENT_TYPE.format(name=name)`, and the first name already seen gets `DUPLICATE_EVENT_TYPE.format(name=name)`.
4. Return `sorted(value, key=EVENT_TYPES.index)`.

**`webhooks/serializers.py`:**
- `WebhookEndpointSerializer(ModelSerializer)` has `fields = ("id", "organization", "url", "event_types", "active", "created_at")`, all read-only. It is used for reads, lists, PUT and PATCH responses, and audit `data`. It never includes `signing_secret`.
- `WebhookEndpointCreateSerializer(WebhookEndpointSerializer)` has `fields = (*WebhookEndpointSerializer.Meta.fields, "signing_secret")`, all read-only. It is used only for the 201 body.
- `WebhookEndpointWriteSerializer(serializers.Serializer)`:
  - `url = URLField(max_length=200)`
  - `event_types = ListField(child=CharField())`
  - `active = BooleanField(required=False)`
  - `validate_event_types` returns `normalize_event_types(value)`. DRF turns the Django `ValidationError` into `{"event_types": [msg]}`.
  - It has no `organization` or `signing_secret` field, so client values for them are ignored.

**`webhooks/services.py`:**
- `create_endpoint(*, organization, actor, url, event_types, active=True)`:
  1. Call `hooks.before_transaction("webhooks.create_endpoint", organization_id=organization.pk)`, then open `atomic()`.
  2. Call `locking.lock_row(Organization, organization.pk)`.
  3. Call `recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)`.
  4. Create the endpoint with `signing_secret=generate_signing_secret()`.
  5. Call `record_event(organization, actor, "webhook_endpoint.created", ep, None, "active" if ep.active else "inactive", WebhookEndpointSerializer(ep).data)`.
- `update_endpoint(*, endpoint, actor, data)`:
  1. Call `hooks.before_transaction("webhooks.update_endpoint", endpoint_id=endpoint.pk)`, then open `atomic()`.
  2. Call `locking.lock_row(WebhookEndpoint, endpoint.pk)`.
  3. Call `recheck_caller(organization_id=endpoint.organization_id, user=actor, min_role=Role.ADMIN)`.
  4. Re-read with `fresh = WebhookEndpoint.objects.select_for_update().filter(pk=endpoint.pk, organization_id=endpoint.organization_id).first()`. If it is `None`, raise `NotFound()`.
  5. Collect the fields among `url`, `event_types` and `active` in `data` whose value differs from `fresh`. `event_types` is compared with `set(...)`.
  6. If nothing differs, return `fresh` with no write and no audit row.
  7. Otherwise set `old_active = fresh.active`, apply the changes, and save with `update_fields=list(changes)`. Call `record_event(..., "webhook_endpoint.updated", fresh, "active" if old_active else "inactive", "active" if fresh.active else "inactive", WebhookEndpointSerializer(fresh).data)`.

**`webhooks/views.py`.** `WebhookEndpointViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`:
- `serializer_class = WebhookEndpointSerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN, "create": Role.ADMIN, "update": Role.ADMIN, "partial_update": Role.ADMIN}`.
- `get_queryset()` returns `WebhookEndpoint.objects.filter(organization=self.organization).order_by("-id")`.
- `get_serializer_class()` returns `WebhookEndpointWriteSerializer` for `create`, `update` and `partial_update`.
- `create` validates the body, calls `create_endpoint` inside `api_lock_conflict(tenancy.locking.ORGANIZATION_LOCKED)`, and returns 201 with `WebhookEndpointCreateSerializer`.
- `update` (PUT, full validation) and `partial_update` (PATCH, `partial=True`) call `get_object()`, validate, and call `update_endpoint` inside `api_lock_conflict(ENDPOINT_LOCKED)`. They return 200 with `WebhookEndpointSerializer`.
- There is no `destroy`.

**Routing.** In `config/urls.py`, add `tenant_router.register("webhook-endpoints", WebhookEndpointViewSet, basename="webhook-endpoints")` before the `webhook-deliveries` line.

**`tests/concurrent_scenarios/webhooks.py`.** Add `concurrent_endpoint_deactivations() -> dict`. It builds an active endpoint and two admins, and two threads send `PATCH {"active": false}` through `race`. It returns `{"statuses": [...], "bodies": [...], "active": bool, "updated_rows": [[from_state, to_state], ...]}`.

**Tests in `tests/test_webhook_endpoints_api.py`.** Every 404 assertion checks the body `{"detail": "Not found."}`.

*Create:*
- An `acme` admin posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "organization": <beta id>}`. The response is 201, the stored endpoint belongs to `acme`, and `active` is true.
- `url` `not a url` returns 400 with `{"url": ["Enter a valid URL."]}`, and no endpoint is created.
- All 13 names give 201, and the response lists all 13.

*Signing secret:*
- The 201 body has a non-empty `signing_secret` equal to the stored value.
- A client-sent `"signing_secret": "chosen-by-client"` is neither stored nor returned.
- Two creates in a row return different secrets.
- An admin and an owner each send GET on the detail, GET on the list, and `PATCH {"url": "https://example.com/new"}`. None of the six bodies has a `signing_secret` key, including every list item.

*Event type validation.* None of these requests creates or changes an endpoint:

| Request | Response |
|---|---|
| Create, and PATCH, with `event_types` containing `invoice.deleted` | 400 `{"event_types": ["Unknown event type: invoice.deleted."]}` |
| Create, and PATCH, with `webhook_endpoint.updated` | 400 `{"event_types": ["Unknown event type: webhook_endpoint.updated."]}` |
| Create with `[]`, and PATCH and PUT with `[]` | 400 `{"event_types": ["Select at least one event type."]}` |
| Create with `["invoice.paid", "invoice.paid"]` | 400 `{"event_types": ["Duplicate event type: invoice.paid."]}` |
| Create with `["payment.created", "invoice.paid"]` | 201, with `event_types` `["invoice.paid", "payment.created"]` in the response and in a later GET |

*Edits:*
- **Deactivating keeps deliveries.** The test records the ids, statuses and attempts of the endpoint's deliveries from `GET /api/orgs/acme/webhook-deliveries/`. An admin then sends `PATCH {"active": false}`. The list still shows every recorded id with the same status and attempts.
- **Changing event types keeps deliveries.** An endpoint subscribed to `invoice.paid` has one `invoice.paid` delivery. After `PATCH {"event_types": ["payment.created"]}`, that delivery is still listed. A following `record_event(..., "invoice.paid", ...)` creates no delivery for the endpoint.
- **Reordered event types change nothing.** On an endpoint with `["invoice.paid", "payment.created"]`, `PATCH ["payment.created", "invoice.paid"]` returns 200 with `["invoice.paid", "payment.created"]`, and the audit count is unchanged.
- **PUT.** A full body with a new `url` returns 200 and stores the change. A PUT that repeats the stored values returns 200 and writes no audit row.
- **Delete is not offered.** An owner's DELETE returns 405 with `{"detail": "Method \"DELETE\" not allowed."}`, and the endpoint still exists.

*Audit:*
- **Create.** Exactly one `webhook_endpoint.created` row exists, with the admin as actor, `from_state` null and `to_state` `active`.
- **Deactivate.** `PATCH {"active": false}` writes exactly one `webhook_endpoint.updated` row with the admin as actor, from `active` to `inactive`.
  - Its `data` has no `signing_secret` key, and `json.dumps(row.data)` does not contain the secret value.
  - The `WebhookDelivery` count is unchanged.
- **URL change.** An owner's URL change writes one `updated` row from `active` to `active`.
- **No-op PATCH.** A PATCH with the current `url` and `event_types` returns 200, and the audit count is unchanged.

*Lock order and races:*
- **Lock first.** With `block_statements`:
  - The create's first statement starts with `UPDATE "tenancy_organization"`, and the PATCH's first statement starts with `UPDATE "webhooks_webhookendpoint"`.
  - In each block, every `SELECT` of `tenancy_membership` and of `webhooks_webhookendpoint` comes after that statement.
- **Hooks.**
  - At point `"webhooks.update_endpoint"`, a hook demotes the admin to `member`. The PATCH returns 403 with the permission body.
  - At point `"webhooks.create_endpoint"`, a hook deletes the admin's membership. The create returns 404 with `{"detail": "Not found."}`.
  - In both cases the endpoint is still active, no new endpoint exists, and the audit count is unchanged.
- **Write lock not taken in time.** `tenancy.locking.lock_row` is patched to raise `OperationalError("database is locked")`.
  - The create returns 409 with `{"detail": "The organization is being changed by another request. Try again."}`.
  - The PATCH returns 409 with `{"detail": "The webhook endpoint is being changed by another request. Try again."}`.
  - Neither returns 500. The endpoint count, the endpoint's fields and the audit count are unchanged.
- **Two deactivations at the same time.** `run_scenario("webhooks.concurrent_endpoint_deactivations", tmp_path)`:
  - Both responses are 200, both bodies have `active` false, and neither status is 500.
  - The stored `active` is false, and `updated_rows == [["active", "inactive"]]`.

**Tests in `tests/test_webhook_access.py`:**
- **Admin manages an endpoint.** An admin's create, retrieve and PATCH return 201, 200 and 200.
- **Member is refused.** A member's GET on the endpoint list and POST to the endpoint list each return 403 with `{"detail": "You do not have permission to perform this action."}`. No endpoint is created.
- **Viewer is refused.** A viewer's GET on the endpoint list returns 403 with the same body.
- **Non-member.** A `beta` admin's GET on `/api/orgs/acme/webhook-endpoints/` returns 404, with the same body as for slug `no-such-org`.
- **Foreign id.** A `beta` admin's `GET /api/orgs/beta/webhook-endpoints/<acme endpoint id>/` returns 404 with `{"detail": "Not found."}`. So does their PATCH on that URL, and the `acme` endpoint is unchanged.
- **Lists are scoped.** An `acme` admin's endpoint list holds only `acme` endpoints.

Interfaces:
- Produces: `webhooks.messages.ENDPOINT_LOCKED = "The webhook endpoint is being changed by another request. Try again."`, `EVENT_TYPES_NOT_LIST = "Enter a list of event type names."`, `EVENT_TYPES_EMPTY = "Select at least one event type."`, `UNKNOWN_EVENT_TYPE = "Unknown event type: {name}."`, `DUPLICATE_EVENT_TYPE = "Duplicate event type: {name}."`
- Produces: `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`)
- Produces: `webhooks.serializers.WebhookEndpointSerializer` (fields `("id", "organization", "url", "event_types", "active", "created_at")`, all read-only), `webhooks.serializers.WebhookEndpointCreateSerializer` (those fields plus `"signing_secret"`), `webhooks.serializers.WebhookEndpointWriteSerializer` (`url`, `event_types`, `active`)
- Produces: `webhooks.services.create_endpoint(*, organization: Organization, actor, url: str, event_types: list[str], active: bool = True) -> WebhookEndpoint`
- Produces: `webhooks.services.update_endpoint(*, endpoint: WebhookEndpoint, actor, data: dict) -> WebhookEndpoint`
- Produces: `webhooks.views.WebhookEndpointViewSet`, routes `GET`/`POST /api/orgs/<slug>/webhook-endpoints/` and `GET`/`PUT`/`PATCH /api/orgs/<slug>/webhook-endpoints/<id>/`
- Produces: `tests.concurrent_scenarios.webhooks.concurrent_endpoint_deactivations() -> dict`
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 1: `webhooks.services.generate_signing_secret() -> str`
- Consumes: Block 1: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Consumes: Block 1: `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-endpoints:
  - "Closed list of event types": "Every known type is accepted", "Unknown event type is refused", "Webhook audit action is not an event type", "Empty event type list is refused", "Duplicate event type is refused", "Event types are stored in list order".
  - "Create a webhook endpoint": "Endpoint is created in the caller's organization", "Invalid URL is refused".
  - "Signing secret is generated and shown once": "Create response contains the secret", "Client-supplied secret is ignored", "Later reads never contain the secret", "Two endpoints get different secrets".
  - "Edit and deactivate an endpoint without touching existing deliveries": "Deactivating keeps existing deliveries", "Changing event types keeps existing deliveries", "Reordered event types change nothing", "Delete is not offered", "Endpoint writes take the write lock first", "Two deactivations at the same time", "Caller demoted or removed before the change is made", "Write lock not taken in time".
  - "Webhook state changes are audited": "Deactivating an endpoint is audited", "Endpoint creation is audited with its states", "URL change keeps the same states", "PATCH that changes nothing writes no row".
- webhook-access:
  - "Admins and owners read and manage webhooks (R18)": "Admin manages an endpoint".
  - "Members and viewers are refused (R18)": the endpoint parts of "Member is refused" and "Viewer is refused".
  - "Non-members and other organizations' objects get 404 (R18)": the endpoint parts of "Non-member gets 404", "Foreign id under own slug gets 404" and "Lists are scoped".

## 6. Operator admin for webhooks, and the final build verification report

This block registers both webhook models in Django admin, without tenant scoping:
- Endpoints can be added, edited and deleted there, under the same field rules as the API.
- The signing secret is never shown, and `organization` is fixed once the endpoint is added.
- Deliveries are view-only.
- Admin writes no audit rows.

The block then produces the final verification report from a fresh clone of the webhooks-store branch head. To check it, run `uv run pytest tests/test_admin_webhooks.py tests/test_smoke.py -q`, then the report steps below.

**`webhooks/admin.py`:**
- `WebhookEndpointAdminForm(forms.ModelForm)`:
  - `Meta.model = WebhookEndpoint` and `Meta.fields = ("organization", "url", "event_types", "active")`.
  - `url = forms.URLField(max_length=200, assume_scheme="https")`, so that Django 5.2 emits no `RemovedInDjango60Warning`.
  - `clean_event_types` returns `normalize_event_types(self.cleaned_data["event_types"])`. The admin therefore shows the API's exact messages and stores the names in `EVENT_TYPES` order.
- `@admin.register(WebhookEndpoint) class WebhookEndpointAdmin(admin.ModelAdmin)`:
  - `form = WebhookEndpointAdminForm` and `fields = ("organization", "url", "event_types", "active")`.
  - `list_display = ("__str__", "organization", "url", "active", "created_at")` and `list_select_related = ("organization",)`.
  - `get_readonly_fields(request, obj=None)` returns `("organization",)` when `obj` is not `None`, otherwise `()`.
  - `save_model` sets `obj.signing_secret = generate_signing_secret()` when `not change`, then calls `super().save_model(...)`.
  - `signing_secret` is in no `fields`, `list_display`, `readonly_fields` or `search_fields`, and the model field is `editable=False`.
  - Deletes use Django's own delete view. It refuses an endpoint that has deliveries, because `WebhookDelivery.endpoint` is `PROTECT`, and deletes an endpoint that has none.
  - No `record_event` call.
- `@admin.register(WebhookDelivery) class WebhookDeliveryAdmin(ViewOnlyAdmin)`, with `ViewOnlyAdmin` imported from `invoicing.admin`:
  - `list_display = ("__str__", "endpoint", "event_type", "status", "attempts", "next_attempt_at")`
  - `list_filter = ("status",)` and `list_select_related = ("endpoint",)`

**Tests in `tests/test_admin_webhooks.py`.** They use a superuser on a Django test `Client` with `force_login`.

*Registration and visibility:*
- `admin.site.is_registered(WebhookEndpoint)` and `admin.site.is_registered(WebhookDelivery)` are both true, and `call_command("check", fail_level="WARNING")` raises nothing.
- The `/admin/webhooks/webhookendpoint/` changelist returns 200 and lists the endpoints of both `acme` and `beta`.
- The `/admin/webhooks/webhookdelivery/` changelist returns 200 and lists deliveries of both organizations.

*Signing secret:*
- The endpoint changelist and change page both return 200. Neither body contains the stored `signing_secret` value or `name="signing_secret"`.
- **Add form.** A GET of the add page has no `signing_secret` field. Posting the form returns 302 with these values:
  - `organization`: the organization's id
  - `url`: `https://example.com/hook`
  - `event_types`: `'["invoice.paid"]'`
  - `active`: `on`

  The new endpoint has a non-empty `signing_secret`.

*Field rules:*
- **Unknown event type.**
  - Posting the add form with `event_types` `'["invoice.deleted"]'` returns 200, with `response.context_data["adminform"].form.errors["event_types"] == ["Unknown event type: invoice.deleted."]`. No endpoint is created.
  - Posting the change form of an endpoint on `["invoice.paid"]` with that value shows the same error, and its `event_types` is still `["invoice.paid"]`.
- **Invalid URL.** Posting `url` `not a url` returns 200 with `form.errors["url"] == ["Enter a valid URL."]`, and no endpoint is created.
- **Organization is fixed.** An `acme` endpoint has one delivery.
  - Its change page shows `organization` read-only, with no `name="organization"` input.
  - Posting the change form with `organization` set to `beta`'s id leaves the endpoint in `acme`.
  - A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/` does not include the delivery, and an `acme` admin's `GET /api/orgs/acme/webhook-deliveries/` does.

*Deletes:*
- **Endpoint with a delivery.** Posting `{"post": "yes"}` to `/admin/webhooks/webhookendpoint/<id>/delete/` returns 200 with a non-empty `response.context_data["protected"]`. The endpoint and the delivery still exist with the field values read before the request.
- **Organization with an endpoint that has a delivery.** The organization has no other dependent rows. Posting `{"post": "yes"}` to `/admin/tenancy/organization/<id>/delete/` returns 200 with a non-empty `protected`. The organization, the endpoint and the delivery all still exist.
- **Endpoint with no deliveries.** The same POST as above returns 302, and the endpoint no longer exists.

*Deliveries are view-only:*
- `GET /admin/webhooks/webhookdelivery/add/` returns 403.
- Posting the change form of a pending delivery with `status` `succeeded` returns 403.
- Posting `{"post": "yes"}` to that delivery's delete page returns 403.
- A GET of its change page returns 200.
- Afterwards, its `status`, `attempts`, `next_attempt_at` and `last_error` equal the values read before the requests.

*No audit rows:*
- A superuser adds an endpoint, then posts its change form with `active` unchecked. Both changes are stored, and the `AuditLog` count is unchanged.

**Final verification report.** The report is kept out of the tracked tree, so the checked SHA stays the branch head that merges. Write it to `<tmp>/verification.md`, outside the repository, and post it as a comment on the webhooks-store PR. Commit nothing to the branch after the check. Take these steps:
1. After the last code, test and config commit is pushed, clone from the local repository with no network: `git clone <path of this repository> <tmp>/clone && git -C <tmp>/clone checkout <webhooks-store branch>`. Record `git -C <tmp>/clone rev-parse HEAD` as the checked SHA, and confirm that it equals the pushed head of the webhooks-store branch.
2. Run `uv sync --locked`. This is the only step allowed to use the network.
3. With `UV_OFFLINE=1` set and network services unavailable, run each of these and record its exit code and the output line that proves the result:
   - `uv run ruff check .`
   - `uv run python manage.py check`
   - `uv run pytest -q`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py migrate --noinput`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py makemigrations --check --dry-run`, which must print `No changes detected`
4. Only if `cloc` is already on `PATH`, run `cloc --include-lang=Python tenancy customers catalog audit invoicing payments subscriptions webhooks config --exclude-dir=migrations,tests`.
   - Never install `cloc`, and never add it to `pyproject.toml`.
   - If `cloc` is missing or fails, mark the size `not measured`, quote the error output, and do not claim the 3,000-line goal.
   - If the Python `code` figure is below 3,000, state the exact figure and the shortfall, and add no scope or padding.
5. Write the report:
   - It states the checked SHA.
   - It holds a table of exactly six rows: the five commands and `cloc`.
   - Each command row is marked `pass` or `fail`, and the `cloc` row is marked `pass`, `fail` or `not measured`.
   - Each row quotes one output line from the run, such as the `pytest -q` summary line, `No changes detected`, or the `cloc` `Python` line or its error.
   - It makes no claim about a fresh clone of `main` after the merge. It notes that this check is done by the whole-repo review before the `base-v1` tag.

Interfaces:
- Produces: `webhooks.admin.WebhookEndpointAdminForm(forms.ModelForm)`, `webhooks.admin.WebhookEndpointAdmin(admin.ModelAdmin)`, `webhooks.admin.WebhookDeliveryAdmin(ViewOnlyAdmin)`
- Produces: the verification report, written to `<tmp>/verification.md` outside the repository and posted as a webhooks-store PR comment (checked SHA plus a six-row pass/fail table). No commit follows the checked SHA.
- Consumes: Block 5: `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`)
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 1: `webhooks.services.generate_signing_secret() -> str`
- Consumes: Block 1: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-endpoints:
  - "Webhook endpoint model and registration": "App and admin check clean" (the admin half), "Endpoint is visible in admin across organizations", "Admin pages never show the signing secret", "Endpoint added in admin gets a generated secret", "Admin refuses an unknown event type", "Admin refuses an invalid URL", "Endpoint organization cannot be changed in admin".
  - "Edit and deactivate an endpoint without touching existing deliveries": the admin-page parts of "Admin delete of an endpoint with deliveries is refused" and "Admin delete of an organization with deliveries is refused", and "Endpoint without deliveries can be deleted in admin".
  - "Webhook state changes are audited": "Admin changes write no audit row".
- webhook-event-fanout: "Webhook delivery model and registration": "Delivery is visible in admin", "Delivery cannot be added, changed or deleted in admin".
- build-verification:
  - "Fresh clone passes every check": "All commands pass", "Report names the checked commit and makes no post-merge claim".
  - "Measured app size": "cloc count is reported", "cloc is unavailable".
  - "Verification table": "Table lists every command with proof".