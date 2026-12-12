## 1. Webhooks app and fan-out: one pending delivery per active subscribed endpoint

This block adds the `webhooks` app, its two models and its migration. It also extends `audit.services.record_event` so that each of the 13 event types writes one pending `WebhookDelivery` per active, subscribed endpoint of the event's organization. Those deliveries go into the caller's transaction, together with the audit row. Every other audit action writes only its audit row. Once the block is built, existing actions such as `finalize_invoice`, `create_membership` and `manage.py run_billing` store deliveries. Exercise it with `uv run pytest tests/test_webhook_fanout.py tests/test_layering.py tests/test_migrations.py -q`.

**Existing code this block calls.** Each signature was checked at this commit:
- `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`. It creates the row with `AuditLog.objects.create(...)` and stores `data` through `json.loads(JSONRenderer().render(data))`.
- `tenancy.services.create_membership(*, organization, actor, username: str, role: str)`, `update_membership(*, membership, actor, data: dict)` and `delete_membership(*, membership, actor)`. The membership audit rows are written by `audit_membership_created`, `audit_membership_updated` and `audit_membership_deleted`. The delete recorder captures `MembershipSerializer(m).data` and the pk before the delete, and passes `object_id=pk`.
- `invoicing.services.finalize_invoice(invoice, *, actor, issued_at=None, require_role=None)`, `void_invoice(*, invoice, actor)`, `mark_uncollectible(*, invoice, actor)` and `settle_if_due(invoice, *, actor)`.
- `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role=Role.MEMBER)`, `record_refund(*, payment, amount, reason, actor)` and `issue_credit_note(*, invoice, amount, reason, actor)`.
- `subscriptions.services.create_subscription(*, organization, customer_id, price_id, actor)` and `cancel_subscription(*, subscription, at_period_end, actor, require_role=Role.ADMIN)`.
- The `run_billing` command. Its renewals are recorded by `subscriptions/billing.py` `_advance` with actor `None`.
- `tests.factories`: `make_user`, `make_org`, `make_membership`, `make_customer`, `make_product`, `make_price`, `make_invoice`, `make_line` and `make_subscription(organization, customer, price, **kw)`. Also `tests.clock.freeze(monkeypatch, at)`.

**`config/settings.py`.** Append `"webhooks"` to `INSTALLED_APPS` directly after `"subscriptions"`. `tests/test_settings.py` (line 109) already lists it last in `LATER_COMPONENT_APPS = ["invoicing", "payments", "subscriptions", "webhooks"]`.

**`webhooks/apps.py`.** `WebhooksConfig(AppConfig)` with `name = "webhooks"`.

**`webhooks/events.py`.** `EVENT_TYPES: tuple[str, ...]` holds these names in this order: `"invoice.finalized"`, `"invoice.paid"`, `"invoice.voided"`, `"invoice.marked_uncollectible"`, `"payment.created"`, `"refund.created"`, `"credit_note.created"`, `"subscription.created"`, `"subscription.renewed"`, `"subscription.canceled"`, `"membership.created"`, `"membership.updated"`, `"membership.deleted"`. The existing services already emit each of these action strings: `invoicing/services.py` lines 289, 361, 402 and 415; `payments/services.py` lines 113, 160 and 195; `subscriptions/services.py` lines 162 and 233; `subscriptions/billing.py` lines 137 and 172; and `tenancy/services.py` lines 56, 69 and 88.

**`webhooks/models.py`:**

- **`DeliveryStatus(models.TextChoices)`:** `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`.
- **`WebhookEndpoint`:**
  - `organization = ForeignKey("tenancy.Organization", on_delete=models.PROTECT, related_name="webhook_endpoints")`
  - `url = URLField(max_length=200)`
  - `event_types = JSONField(default=list)`
  - `active = BooleanField(default=True)`
  - `signing_secret = CharField(max_length=64, editable=False)`
  - `created_at = DateTimeField(auto_now_add=True)`
  - `__str__` returns `f"{self.url} (org {self.organization_id})"`.
- **`WebhookDelivery`:**
  - `endpoint = ForeignKey("webhooks.WebhookEndpoint", on_delete=models.PROTECT, related_name="deliveries")`
  - `event_type = CharField(max_length=64)`
  - `payload = JSONField()`
  - `status = CharField(max_length=16, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING)`
  - `attempts = PositiveIntegerField(default=0)`
  - `next_attempt_at = DateTimeField(null=True)`
  - `last_error = TextField(default="", blank=True)`
  - `created_at = DateTimeField(auto_now_add=True)`
  - `__str__` returns `f"{self.event_type} -> endpoint {self.endpoint_id} ({self.status})"`.
- **Migration.** Generate `webhooks/migrations/0001_initial.py` with `uv run python manage.py makemigrations webhooks`. It depends on `("tenancy", "0004_organization_slug_unique")`.

**`webhooks/services.py`.** It imports `from django.utils import timezone`.

- `generate_signing_secret() -> str` returns `secrets.token_urlsafe(32)`.
- `enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`:
  1. If `entry.action not in EVENT_TYPES`, return `[]` without running a query.
  2. Read `WebhookEndpoint.objects.filter(organization_id=entry.organization_id, active=True).order_by("id")`. Keep the endpoints where `entry.action in ep.event_types`. The check runs in Python because SQLite has no JSON `contains`.
  3. Build `payload = {"type": entry.action, "created_at": rest_framework.serializers.DateTimeField().to_representation(entry.created_at), "organization": entry.organization.slug, "data": entry.data}`. The audit row's snapshot is reused as is; the delivery never takes a snapshot of its own.
  4. Insert with `WebhookDelivery.objects.bulk_create(...)`, using `event_type=entry.action`, `status=DeliveryStatus.PENDING`, `attempts=0`, `last_error=""` and `next_attempt_at=timezone.now()`. Return the list.

**`audit/services.py`.** `record_event` keeps its signature. It assigns the created row to `entry`, imports `from webhooks.services import enqueue_deliveries` inside the function body (never at module level), calls `enqueue_deliveries(entry)` and returns `entry`.

**`tests/test_layering.py`:**
- Add `"webhooks"` to `PACKAGES`.
- Add `ALLOWED["webhooks"] = {"tenancy", "customers", "catalog", "audit", "invoicing", "payments", "subscriptions"}`.
- Sanction the single upward edge `audit` → `webhooks.services` (design D7) in `_violates`, and note it in the module docstring.
- Add `test_scan_sees_the_audit_to_webhooks_fanout_edge`. It asserts that `"webhooks.services.enqueue_deliveries"` is among `_first_party_edges("audit")`.

**`tests/test_migrations.py`.** Add `test_migrate_on_an_empty_file_creates_the_webhook_tables(tmp_path)`. It runs `manage(tmp_path, "migrate", "--noinput")` and asserts the following:
- `webhooks_webhookendpoint` and `webhooks_webhookdelivery` are in `sqlite_master`.
- `("webhooks", "0001_initial")` is in `django_migrations`.

`test_models_and_migrations_agree` must still print `No changes detected`.

**`tests/factories.py`:**
- `make_webhook_endpoint(organization=None, **kw)`. Defaults: `url=f"https://example.com/hook-{n}"`, `event_types=list(EVENT_TYPES)`, `active=True` and `signing_secret=generate_signing_secret()`.
- `make_webhook_delivery(endpoint=None, **kw)`. It builds the endpoint when it is missing. Defaults:
  - `event_type="invoice.paid"`
  - `payload={"type": "invoice.paid", "created_at": "2026-01-01T00:00:00Z", "organization": endpoint.organization.slug, "data": {}}`
  - `status="pending"`, `attempts=0`, `next_attempt_at=timezone.now()` and `last_error=""`

**Tests in `tests/test_webhook_fanout.py`** (module-level `pytestmark = pytest.mark.django_db`).

*Setup and model rules:*
- `settings.INSTALLED_APPS[-1] == "webhooks"`, and `call_command("check", fail_level="WARNING")` raises nothing.
- Two `make_webhook_endpoint()` rows have different, non-empty `signing_secret` values.
- `endpoint.delete()` on an endpoint with one delivery raises `django.db.models.ProtectedError`.
- Take an organization whose only dependent rows are one endpoint and its delivery. `org.delete()` raises `ProtectedError`, and the organization, the endpoint and the delivery all still exist.

*"Each of the 13 event types fans out"* (parametrized over `EVENT_TYPES`). First build the records the action needs in organization `acme`, with an owner as actor. Then create these five endpoints:
- two active endpoints subscribed to `[T]`;
- one inactive endpoint subscribed to `[T]`;
- one active decoy endpoint, subscribed to `["membership.deleted"]` for the ten non-membership types and to `["refund.created"]` for the three membership types;
- one active endpoint in `beta` subscribed to `[T]`.

Then trigger T:

| T | Action |
|---|---|
| `invoice.finalized` | `finalize_invoice(draft_with_one_line, actor=owner)` |
| `invoice.paid` | `record_payment(invoice=open_inv, amount=open_inv.amount_due, method="card", actor=owner)` |
| `invoice.voided` | `void_invoice(invoice=open_inv, actor=owner)` |
| `invoice.marked_uncollectible` | `mark_uncollectible(invoice=open_inv, actor=owner)` |
| `payment.created` | `record_payment(invoice=open_inv, amount=100, method="card", actor=owner)` |
| `refund.created` | `record_refund(payment=p, amount=50, reason="r", actor=owner)` |
| `credit_note.created` | `issue_credit_note(invoice=open_inv, amount=100, reason="r", actor=owner)` |
| `subscription.created` | `create_subscription(organization=acme, customer_id=c.pk, price_id=monthly.pk, actor=owner)` |
| `subscription.renewed` | `call_command("run_billing", "--now=2026-02-20T00:00:00Z")` on a monthly subscription with `current_period_start=2026-01-15T00:00Z`, so exactly one period is due |
| `subscription.canceled` | `cancel_subscription(subscription=s, at_period_end=False, actor=owner)` |
| `membership.created` | `create_membership(organization=acme, actor=owner, username=u.username, role="member")` |
| `membership.updated` | `update_membership(membership=m, actor=owner, data={"role": "viewer"})` |
| `membership.deleted` | `delete_membership(membership=m, actor=owner)` |

`open_inv` is a draft with one line of 1000, finalized before the endpoints exist. `p` is a payment recorded before the endpoints exist. After the action:
- Each of the two active subscribed endpoints has exactly one delivery, with `event_type == T`, `status == "pending"`, `attempts == 0` and `last_error == ""`.
- The inactive, decoy and `beta` endpoints have no delivery at all.
- Each payload has exactly the keys `{"type", "created_at", "organization", "data"}`, with `type == T` and `organization == "acme"`.

*Other fan-out tests:*
- **Next attempt time.** With the clock frozen at T0 through `tests.clock.freeze`, a new delivery has `next_attempt_at == T0`.
- **`run_billing` renewals fan out.** One active endpoint is subscribed to `["subscription.renewed"]`. A run that bills one period leaves exactly one pending `subscription.renewed` delivery for that endpoint.
- **Payload for a finalized invoice.** In `acme`, the payload of the `invoice.finalized` delivery has:
  - `type == "invoice.finalized"` and `organization == "acme"`;
  - `created_at == DateTimeField().to_representation(audit_row.created_at)`;
  - `data == audit_row.data == json.loads(JSONRenderer().render(InvoiceReadSerializer(fresh_invoice).data))`.
- **Payload for a deleted membership.** The test captures `json.loads(JSONRenderer().render(MembershipSerializer(m).data))` before `delete_membership`. The delivery's `data` equals the captured value, including `id`, and also equals the `membership.deleted` audit row's `data`. That row's `object_id` equals the deleted membership's id.
- **Audit action outside the list.** The organization's one active endpoint is subscribed to all 13 types. `record_event(acme, None, "customer.archived", customer, "active", "archived", {})` writes exactly one `customer.archived` audit row, and the `WebhookDelivery` count is unchanged.
- **Organization with no endpoints.** `record_event(org, None, "invoice.paid", invoice, "open", "paid", {})` writes its audit row, and the `WebhookDelivery` count is unchanged.
- **Failure after `record_event` rolls back both.** With one active endpoint subscribed to `invoice.paid`, the test calls `record_event(acme, None, "invoice.paid", invoice, "open", "paid", {})` inside `transaction.atomic()` and then raises `RuntimeError` inside the block. Afterwards the `AuditLog` and `WebhookDelivery` counts equal the counts taken before the block.

*Regression check.* `uv run pytest -q` passes in full after the `record_event` edit. The only query-count assertion in the suite is the invoice list read in `tests/test_invoice_lists.py`, which this edit does not touch. The new `SELECT` of `webhooks_webhookendpoint` runs after the audit `INSERT`, so the existing lock-first assertions keep holding.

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
  - "Webhook endpoint model and registration": "App and admin check clean" (app half).
  - "Closed list of event types": "Audit action outside the list creates no delivery".
  - "Edit and deactivate an endpoint without touching existing deliveries": the `delete()` → `ProtectedError` parts of "Admin delete of an endpoint with deliveries is refused" and "Admin delete of an organization with deliveries is refused".

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 2. `record_attempt`: success, exponential backoff and the S6 refusal

This block adds `webhooks.services.record_attempt(delivery, ok, error=None)`. It records the outcome of one delivery attempt and checks it against a fresh read taken after SQLite's write lock:
- A success sets the delivery to `succeeded`.
- Failures back off by 1, 2, 4, 8 and 16 minutes. The fifth failure sets `failed` and keeps `next_attempt_at`.
- A delivery that is already `succeeded` or `failed` is refused (S6).

Only the two final outcomes are audited. No code in the app opens a network connection. Exercise it with `uv run pytest tests/test_webhook_delivery_retry.py -q`.

**`webhooks/messages.py`.** `DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`

**`webhooks/serializers.py`.** `WebhookDeliverySerializer(serializers.ModelSerializer)` has `fields = ("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")` and `read_only_fields` equal to the same tuple. It is the delivery read form and the audit `data`.

**`webhooks/services.py`.** It uses `from tenancy import hooks, locking` and `from audit import services as audit_services`.
- `MAX_ATTEMPTS = 5`
- `class DeliveryNotPending(Exception)`
- `record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`:
  1. Call `hooks.before_transaction("webhooks.record_attempt", delivery_id=delivery.pk)`, then open `transaction.atomic()`.
  2. Call `locking.lock_row(WebhookDelivery, delivery.pk)` as the first statement.
  3. Re-read with `fresh = WebhookDelivery.objects.select_related("endpoint__organization").get(pk=delivery.pk)`. Use no `select_for_update` and no field of the passed instance except `pk`.
  4. If `fresh.status != DeliveryStatus.PENDING`, raise `DeliveryNotPending(DELIVERY_NOT_PENDING.format(id=fresh.pk, status=fresh.status))` and write nothing.
  5. Set `fresh.attempts += 1`.
  6. If `ok`:
     - Set `status = SUCCEEDED` and `next_attempt_at = None`.
     - Save with `update_fields=["attempts", "status", "next_attempt_at"]`.
     - Call `audit_services.record_event(fresh.endpoint.organization, None, "webhook_delivery.succeeded", fresh, DeliveryStatus.PENDING, DeliveryStatus.SUCCEEDED, WebhookDeliverySerializer(fresh).data)`.
  7. If not `ok`:
     - Set `last_error = error or ""` and `next_attempt_at = timezone.now() + timedelta(minutes=2 ** (fresh.attempts - 1))`.
     - If `fresh.attempts >= MAX_ATTEMPTS`, set `status = FAILED` and keep that `next_attempt_at`.
     - Save with `update_fields=["attempts", "status", "next_attempt_at", "last_error"]`.
     - Only on the move to `failed`, call `record_event(fresh.endpoint.organization, None, "webhook_delivery.failed", fresh, DeliveryStatus.PENDING, DeliveryStatus.FAILED, WebhookDeliverySerializer(fresh).data)`. Failures 1–4 write no audit row.
  8. Return `fresh`.
- `record_attempt` never catches or converts `django.db.OperationalError`.

**`tests/concurrent_scenarios/__init__.py`.** Add `race_calls(*calls) -> list[dict]`, built like the existing `race`:
- one daemon thread per call, released together on `threading.Barrier(len(calls))`;
- `connections.close_all()` in `finally`;
- `RuntimeError` for a hung thread or a missing result.

Each result is `{"returned": bool, "error_type": str | None, "error": str | None}`. For a raised exception, `error_type` is `type(exc).__name__` and `error` is `str(exc)`.

**`tests/concurrent_scenarios/webhooks.py`:**
- `concurrent_final_attempts() -> dict` builds a pending delivery with `attempts=0`. Each of two threads loads its own instance with `WebhookDelivery.objects.get(pk=...)` and calls `record_attempt(instance, ok=True)`. It returns `{"results": [...], "status": str, "attempts": int, "succeeded_rows": int}`, where `succeeded_rows` counts the `webhook_delivery.succeeded` audit rows for the delivery.
- `concurrent_failures() -> dict` does the same with `record_attempt(instance, ok=False, error="x")`. It returns `{"results": [...], "status": str, "attempts": int}`.

**Tests in `tests/test_webhook_delivery_retry.py`.**

*Success and backoff:*
- **Success on first attempt.** A pending delivery with `attempts=0` gets `ok=True`. The stored row is `succeeded`, with `attempts == 1` and `next_attempt_at is None`.
- **Success after earlier failures.** A pending delivery with `attempts=2` gets `ok=True`. It becomes `succeeded`, with `attempts == 3` and `next_attempt_at is None`.
- **Five failures follow the schedule.** The clock is frozen at T. The test calls `record_attempt(d, ok=False, error=f"timeout {n}")` for n = 1–5 and re-reads the row after each call.
  - After calls 1–4 the row is `pending`, with `attempts` 1, 2, 3, 4, `next_attempt_at` T+1, T+2, T+4, T+8 minutes, and `last_error` `"timeout 1"` to `"timeout 4"`.
  - After call 5 the row is `failed`, with `attempts == 5`, `next_attempt_at == T + 16 min` and `last_error == "timeout 5"`.

*Final attempt outcomes are audited.* One delivery gets `ok=True` and another gets five failures:
- Exactly one `webhook_delivery.succeeded` row exists for the first delivery, from `pending` to `succeeded`.
- Exactly one `webhook_delivery.failed` row exists for the second, from `pending` to `failed`.
- Both rows have a null actor and `object_type == "webhookdelivery"`. The first four failures wrote no row.
- No new `WebhookDelivery` was created, even though an active endpoint in that organization is subscribed to all 13 types.

*S6 and stale reads:*
- `test_S6_record_attempt_on_succeeded_delivery` and `test_S6_record_attempt_on_failed_delivery`:
  - Each captures `status`, `attempts`, `next_attempt_at` and `last_error` from the database.
  - A call with `ok=True` and a call with `ok=False` each raise `DeliveryNotPending`, with the message `f"Delivery {id} is succeeded; only pending deliveries accept attempts."` or its `failed` form.
  - The re-read values equal the captured ones, and the `AuditLog` count is unchanged.
- **Stale in-memory instance cannot bypass the check.** The test loads a pending delivery, then runs `WebhookDelivery.objects.filter(pk=...).update(status="succeeded")`. `record_attempt(stale, ok=True)` raises `DeliveryNotPending`, and the stored row is unchanged.

*Lock order and locked database:*
- **Lock first.** With `CaptureQueriesContext(connection)` and `tests.sql.block_statements`, the first statement of the block starts with `UPDATE "webhooks_webhookdelivery"`. Every `SELECT` of `webhooks_webhookdelivery` in the block comes after it.
- **Write lock not taken in time.** `monkeypatch.setattr("tenancy.locking.lock_row", raiser)` makes the lock raise `django.db.OperationalError("database is locked")`. `record_attempt(d, ok=True)` then raises `OperationalError` with `database is locked` in its message. The four fields and the `AuditLog` count are unchanged.

*Concurrency on a file database* (through `tests.concurrency.run_scenario`):
- `test_S6_concurrent_final_attempts(tmp_path)` runs `run_scenario("webhooks.concurrent_final_attempts", tmp_path)`:
  - Exactly one result has `returned` true. The other has `error_type == "DeliveryNotPending"` and the message above.
  - No result has `error_type == "OperationalError"`.
  - The final row is `succeeded` with `attempts == 1`, and `succeeded_rows == 1`.
- `test_S6_concurrent_failures_both_count(tmp_path)`: both results returned, the final `status == "pending"`, and `attempts == 2`.

*Nothing is sent:*
- **Fan-out with network blocked.** `monkeypatch.setattr(socket.socket, "connect", recorder)` installs a `recorder` that appends to a list and raises `OSError`. One active endpoint is subscribed to all 13 types.
  - For each of the 13 types, the test calls `record_event(org, None, T, org, None, None, {})`.
  - It then calls `record_attempt(ok=True)` on one resulting delivery and `record_attempt(ok=False, error="x")` on another.
  - The recorder list is empty and 13 deliveries exist. The two attempted deliveries are `succeeded` with `attempts == 1` and `pending` with `attempts == 1`.
- An `ast` scan of every module under `webhooks/` finds no import of `socket`, `urllib`, `http.client`, `http` or `requests`.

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

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.generate_signing_secret() -> str`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 3. Read-only webhook delivery API for admins and owners

This block serves `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/` to admins and owners, in the eight-field delivery read form:
- Members and viewers get 403.
- Non-members, unknown slugs and ids from another organization get 404.
- Every write method gets 405 for admins and owners.

Exercise it with `uv run pytest tests/test_webhook_deliveries_api.py -q`, or send the list GET with an owner's token.

**`webhooks/views.py`.** `WebhookDeliveryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`:
- `serializer_class = WebhookDeliverySerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN}`.
  - The viewset offers no unsafe action, so `TenantViewSetMixin.write_min_role()` returns the lowest read minimum, which is `admin`.
  - A method the route does not offer therefore gets 403 for a member or viewer and 405 for an admin or owner.
- `get_queryset()` returns `WebhookDelivery.objects.filter(endpoint__organization=self.organization).select_related("endpoint").order_by("-id")`.

**`config/urls.py`.** Add `tenant_router.register("webhook-deliveries", WebhookDeliveryViewSet, basename="webhook-deliveries")` after the `subscriptions` registration.

**Tests in `tests/test_webhook_deliveries_api.py`.** Clients come from `tests.api.client_for(user)`. Every 404 assertion also checks the body `{"detail": "Not found."}`.

*Reads:*
- **Owner reads deliveries with payload and last error.** A `failed` delivery with `last_error="timeout"` exists, and an owner lists.
  - The response is 200 with `count`, `next`, `previous` and `results`.
  - The delivery's item has exactly the keys `{"id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error"}`.
  - `payload` equals the stored payload, and `last_error == "timeout"`.
- An admin's GET on the detail returns 200 with the same eight keys.
- **Lists are scoped.** Endpoints and deliveries exist in `acme` and `beta`. An `acme` admin's list contains only deliveries whose endpoint belongs to `acme`.
- **Query count.** `django_assert_num_queries` shows the same query count for a list of 1 delivery and a list of 10.

*Refusals:*
- A member's GET on the list returns 403 with `{"detail": "You do not have permission to perform this action."}`. A viewer's GET on a delivery detail gets the same response.
- **Non-member gets 404.** A `beta` admin's `GET /api/orgs/acme/webhook-deliveries/` returns 404 with the same body as `GET /api/orgs/no-such-org/webhook-deliveries/`.
- **Foreign id.** A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/<acme delivery id>/` returns 404.
- An unauthenticated GET returns 401.
- **Owner cannot edit a delivery.**
  - An owner's `PATCH {"status": "succeeded"}` on a detail URL returns 405 with `{"detail": "Method \"PATCH\" not allowed."}`, and the delivery is unchanged.
  - PUT and DELETE also return 405.
- **Owner cannot create a delivery.** An owner's POST to the list returns 405, and the `WebhookDelivery` count is unchanged.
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
  - "Non-members and other organizations' objects get 404 (R18)": the delivery parts of "Non-member gets 404" and "Lists are scoped", and the delivery-GET part of "Foreign id under own slug gets 404".
- webhook-redelivery: "Deliveries are otherwise read-only": "Owner cannot edit a delivery", "Owner cannot create a delivery".

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.generate_signing_secret() -> str`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.messages.DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.MAX_ATTEMPTS = 5`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.DeliveryNotPending(Exception)`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.race_calls(*calls) -> list[dict]` (each `{"returned": bool, "error_type": str | None, "error": str | None}`); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.webhooks.concurrent_final_attempts() -> dict`, `tests.concurrent_scenarios.webhooks.concurrent_failures() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 4. Redeliver a failed webhook delivery

This block adds `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/` for admins and owners. It resets a `failed` delivery to `pending`, with `attempts = 0`, `last_error = ""` and `next_attempt_at` set to the request time, and returns 200 with the delivery read form.
- Every check runs on a fresh read taken after the delivery's write lock.
- A delivery that is not failed gets 409.
- The reset and its `webhook_delivery.redelivered` audit row commit together.

Exercise it with `uv run pytest tests/test_webhook_redelivery.py -q`.

**`webhooks/messages.py`** gains:
- `ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`
- `DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`

**`webhooks/services.py`.** `redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery`:
1. Call `hooks.before_transaction("webhooks.redeliver", delivery_id=delivery.pk)`, then open `transaction.atomic()`.
2. Call `locking.lock_row(WebhookDelivery, delivery.pk)`.
3. Call `tenancy.guard.recheck_caller(organization_id=delivery.endpoint.organization_id, user=actor, min_role=Role.ADMIN)`. It raises `NotFound()` when the membership is gone and `PermissionDenied()` when the role is below admin. Taking the organization id from the instance is safe, because an endpoint's organization never changes.
4. Re-read with `fresh = WebhookDelivery.objects.select_for_update().select_related("endpoint__organization").filter(pk=delivery.pk).first()`. If it is `None`, raise `NotFound()`.
5. If `fresh.status != DeliveryStatus.FAILED`, raise `tenancy.exceptions.Conflict(ONLY_FAILED_REDELIVER)`.
6. Set `status = PENDING`, `attempts = 0`, `last_error = ""` and `next_attempt_at = timezone.now()`. Save with `update_fields=["status", "attempts", "last_error", "next_attempt_at"]`.
7. Call `audit_services.record_event(fresh.endpoint.organization, actor, "webhook_delivery.redelivered", fresh, DeliveryStatus.FAILED, DeliveryStatus.PENDING, WebhookDeliverySerializer(fresh).data)`.
8. Return `fresh`.

**`webhooks/views.py`.** `WebhookDeliveryViewSet` gains `@action(detail=True, methods=["post"], url_path="redeliver") def redeliver(self, request, *args, **kwargs)`:
- `delivery = self.get_object()`, so a foreign or unknown id gets 404 `{"detail": "Not found."}`.
- It calls `services.redeliver(delivery=delivery, actor=request.user)` inside `locking.api_lock_conflict(DELIVERY_LOCKED)`.
- It returns `Response(WebhookDeliverySerializer(result).data)`.
- `min_roles` becomes `{"list": Role.ADMIN, "retrieve": Role.ADMIN, "redeliver": Role.ADMIN}`.

**`tests/concurrent_scenarios/webhooks.py`.** Add `concurrent_redelivers() -> dict`. It builds a `failed` delivery with `attempts=5` and two admins of its organization. Two threads POST to `redeliver/` through `race`. It returns `{"statuses": [...], "bodies": [...], "status": str, "attempts": int, "redelivered_rows": int}`.

**Tests in `tests/test_webhook_redelivery.py`.**

*Success:*
- **Failed delivery becomes pending again.** With the clock frozen at T, an admin redelivers a `failed` delivery with `attempts=5`.
  - The response is 200. The response and the stored row both show `status == "pending"` and `attempts == 0`.
  - The stored row also has `last_error == ""` and `next_attempt_at == T`.
- **Redelivered delivery accepts attempts again.** After a redeliver, `record_attempt(d, ok=False, error="x")` at frozen time T2 leaves the row `pending`, with `attempts == 1` and `next_attempt_at == T2 + 1 min`.
- **Redelivery is audited.** An owner redelivers, and exactly one new `webhook_delivery.redelivered` row exists for the delivery:
  - its actor is the owner, `from_state == "failed"` and `to_state == "pending"`;
  - the `WebhookDelivery` count is unchanged.

*Refusals:*
- **Pending and succeeded deliveries.** An admin redelivers a `pending` delivery, and an owner redelivers a `succeeded` one. Each gets 409 with `{"detail": "Only failed deliveries can be redelivered."}`. Each delivery's captured `status`, `attempts`, `next_attempt_at` and `last_error` are unchanged.
- **Refused changes write no audit row.** An admin's redeliver of a `pending` delivery gets 409. A `record_attempt` call on a `succeeded` delivery raises `DeliveryNotPending`. The `AuditLog` count is unchanged.
- **Members and viewers.** A member's POST to `redeliver/` on a `failed` delivery returns 403 with `{"detail": "You do not have permission to perform this action."}`, and so does a viewer's. The delivery stays `failed`.
- **Foreign id.** A `beta` admin's `POST /api/orgs/beta/webhook-deliveries/<failed acme delivery id>/redeliver/` returns 404 with `{"detail": "Not found."}`, and the `acme` delivery stays `failed`.

*Lock order and races:*
- **Lock first.** With `block_statements`, the first statement of the block starts with `UPDATE "webhooks_webhookdelivery"`. Every `SELECT` of `tenancy_membership` and of `webhooks_webhookdelivery` in the block comes after it.
- **Caller's role is re-checked on the fresh read.** `tenancy.hooks.before_transaction` is monkeypatched so that, at point `"webhooks.redeliver"`, the admin's membership is changed to `member`.
  - The response is 403 with the permission body.
  - The delivery is still `failed`, with the captured `attempts`, `next_attempt_at` and `last_error`.
  - The `AuditLog` count is unchanged.
- **Caller removed before the redeliver is made.** The same hook deletes the admin's membership instead. The response is 404 with `{"detail": "Not found."}`. The delivery and the audit count are unchanged.
- **Write lock not taken in time.** `tenancy.locking.lock_row` is patched to raise `OperationalError("database is locked")`.
  - The response is 409 with `{"detail": "The delivery is being changed by another request. Try again."}`.
  - The delivery is still `failed` and unchanged, and the audit count is unchanged.
- **Two redelivers at the same time.** `run_scenario("webhooks.concurrent_redelivers", tmp_path)`:
  - The sorted statuses are `[200, 409]`, and neither is 500.
  - The 409 body is `{"detail": "Only failed deliveries can be redelivered."}`.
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

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.generate_signing_secret() -> str`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.messages.DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.MAX_ATTEMPTS = 5`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.DeliveryNotPending(Exception)`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.race_calls(*calls) -> list[dict]` (each `{"returned": bool, "error_type": str | None, "error": str | None}`); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.webhooks.concurrent_final_attempts() -> dict`, `tests.concurrent_scenarios.webhooks.concurrent_failures() -> dict`; block 3 (Read-only webhook delivery API for admins and owners): `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 5. Webhook endpoint API: create with a one-time secret, read, PUT and PATCH

This block serves `GET`/`POST /api/orgs/<slug>/webhook-endpoints/` and `GET`/`PUT`/`PATCH /api/orgs/<slug>/webhook-endpoints/<id>/` to admins and owners:
- Create generates the signing secret and returns it only in the 201 body.
- `event_types` must be a non-empty set of the 13 names with no repeats. It is stored in `EVENT_TYPES` order.
- Each write is a guarded change, written in one transaction with its audit row.
- Edits and deactivation affect only future events.
- DELETE is not offered.

Exercise it with `uv run pytest tests/test_webhook_endpoints_api.py tests/test_webhook_access.py -q`, or POST an endpoint with an admin's token.

**`webhooks/messages.py`** gains:
- `ENDPOINT_LOCKED = "The webhook endpoint is being changed by another request. Try again."`
- `EVENT_TYPES_NOT_LIST = "Enter a list of event type names."`
- `EVENT_TYPES_EMPTY = "Select at least one event type."`
- `UNKNOWN_EVENT_TYPE = "Unknown event type: {name}."`
- `DUPLICATE_EVENT_TYPE = "Duplicate event type: {name}."`

**`webhooks/events.py`.** `normalize_event_types(value: object) -> list[str]` raises `django.core.exceptions.ValidationError(message)`. It runs these checks in order:
1. If `value` is not a `list`, or holds an item that is not a `str`, raise `EVENT_TYPES_NOT_LIST`. Only the admin form can reach this check, because DRF's `ListField` refuses such values first.
2. If `value` is an empty list, raise `EVENT_TYPES_EMPTY`.
3. Walk the names in the order sent. The first name not in `EVENT_TYPES` gets `UNKNOWN_EVENT_TYPE.format(name=name)`, and the first name already seen gets `DUPLICATE_EVENT_TYPE.format(name=name)`.
4. Return `sorted(value, key=EVENT_TYPES.index)`.

**`webhooks/serializers.py`:**
- **`WebhookEndpointSerializer(serializers.ModelSerializer)`.** `fields = ("id", "organization", "url", "event_types", "active", "created_at")`, all read-only. It is the read, list, PUT and PATCH response form and the audit `data`, and it never includes `signing_secret`.
- **`WebhookEndpointCreateSerializer(WebhookEndpointSerializer)`.** `fields = (*WebhookEndpointSerializer.Meta.fields, "signing_secret")`, all read-only. It is used only for the 201 body.
- **`WebhookEndpointWriteSerializer(serializers.Serializer)`:**
  - `url = serializers.URLField(max_length=200)`, `event_types = serializers.ListField(child=serializers.CharField())` and `active = serializers.BooleanField(required=False)`.
  - `validate_event_types(self, value)` returns `normalize_event_types(value)`. DRF turns the Django `ValidationError` into `{"event_types": [message]}`.
  - The serializer has no `organization` or `signing_secret` field, so client values for those keys are ignored.

**`webhooks/services.py`:**
- `create_endpoint(*, organization: Organization, actor, url: str, event_types: list[str], active: bool = True) -> WebhookEndpoint`:
  1. Call `hooks.before_transaction("webhooks.create_endpoint", organization_id=organization.pk)`, then open `transaction.atomic()`.
  2. Call `locking.lock_row(Organization, organization.pk)`.
  3. Call `recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)`.
  4. Create the endpoint with `signing_secret=generate_signing_secret()`.
  5. Call `audit_services.record_event(organization, actor, "webhook_endpoint.created", ep, None, "active" if ep.active else "inactive", WebhookEndpointSerializer(ep).data)`.
  6. Return `ep`.
- `update_endpoint(*, endpoint: WebhookEndpoint, actor, data: dict) -> WebhookEndpoint`:
  1. Call `hooks.before_transaction("webhooks.update_endpoint", endpoint_id=endpoint.pk)`, then open `transaction.atomic()`.
  2. Call `locking.lock_row(WebhookEndpoint, endpoint.pk)`.
  3. Call `recheck_caller(organization_id=endpoint.organization_id, user=actor, min_role=Role.ADMIN)`.
  4. Re-read with `fresh = WebhookEndpoint.objects.select_for_update().filter(pk=endpoint.pk, organization_id=endpoint.organization_id).first()`. If it is `None`, raise `NotFound()`.
  5. Collect into `changes` the keys among `url`, `event_types` and `active` present in `data` whose value differs from `fresh`. `event_types` is compared with `set(...)`.
  6. If `changes` is empty, return `fresh` with no write and no audit row.
  7. Otherwise:
     - set `old_active = fresh.active`, apply the changes, and save with `update_fields=list(changes)`;
     - call `record_event(fresh.organization, actor, "webhook_endpoint.updated", fresh, "active" if old_active else "inactive", "active" if fresh.active else "inactive", WebhookEndpointSerializer(fresh).data)`;
     - return `fresh`.

**`webhooks/views.py`.** `WebhookEndpointViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet)`:
- `serializer_class = WebhookEndpointSerializer`.
- `min_roles = {"list": Role.ADMIN, "retrieve": Role.ADMIN, "create": Role.ADMIN, "update": Role.ADMIN, "partial_update": Role.ADMIN}`.
- `get_queryset()` returns `WebhookEndpoint.objects.filter(organization=self.organization).order_by("-id")`.
- `get_serializer_class()` returns `WebhookEndpointWriteSerializer` for `create`, `update` and `partial_update`, and `WebhookEndpointSerializer` otherwise.
- `create(self, request, *args, **kwargs)` validates the body and calls `create_endpoint(organization=self.organization, actor=request.user, **validated_data)` inside `locking.api_lock_conflict(locking.ORGANIZATION_LOCKED)`. It returns 201 with `WebhookEndpointCreateSerializer(ep).data`.
- `update` (PUT, full validation) and `partial_update` (PATCH, `partial=True`) each call `self.get_object()`, validate, and call `update_endpoint(endpoint=..., actor=request.user, data=validated_data)` inside `locking.api_lock_conflict(ENDPOINT_LOCKED)`. They return 200 with `WebhookEndpointSerializer(result).data`.
- There is no `destroy`. `write_min_role()` is `admin`, so an owner's DELETE gets 405 and a member's DELETE gets 403.

**`config/urls.py`.** Add `tenant_router.register("webhook-endpoints", WebhookEndpointViewSet, basename="webhook-endpoints")` directly before the `webhook-deliveries` line.

**`tests/concurrent_scenarios/webhooks.py`.** Add `concurrent_endpoint_deactivations() -> dict`. It builds an active endpoint and two admins, and two threads send `PATCH {"active": false}` through `race`. It returns `{"statuses": [...], "bodies": [...], "active": bool, "updated_rows": [[from_state, to_state], ...]}`.

**Tests in `tests/test_webhook_endpoints_api.py`.** Every 404 assertion checks `{"detail": "Not found."}`.

*Create:*
- An `acme` admin posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "organization": <beta id>}`. The response is 201, the stored endpoint belongs to `acme`, and `active` is true.
- A `url` of `not a url` gets 400 with `{"url": ["Enter a valid URL."]}`, and no endpoint is created.
- All 13 names give 201, and the response lists all 13.

*Signing secret:*
- The 201 body has a non-empty `signing_secret` equal to the stored value.
- A client-sent `"signing_secret": "chosen-by-client"` is neither stored nor returned.
- Two creates in a row return different secrets.
- An admin and an owner each send a GET on the detail, a GET on the list and `PATCH {"url": "https://example.com/new"}`. None of the six bodies, and no list item, has a `signing_secret` key.

*Event types.* None of these requests creates or changes an endpoint:

| Request | Response |
|---|---|
| Create, and PATCH, with `["invoice.deleted"]` | 400 `{"event_types": ["Unknown event type: invoice.deleted."]}` |
| Create, and PATCH, with `["webhook_endpoint.updated"]` | 400 `{"event_types": ["Unknown event type: webhook_endpoint.updated."]}` |
| Create with `[]`, and PATCH and PUT with `[]` | 400 `{"event_types": ["Select at least one event type."]}` |
| Create with `["invoice.paid", "invoice.paid"]` | 400 `{"event_types": ["Duplicate event type: invoice.paid."]}` |
| Create with `["payment.created", "invoice.paid"]` | 201, with `event_types` `["invoice.paid", "payment.created"]` in the response and in a later GET |

*Edits:*
- **Deactivating keeps existing deliveries.** The test records the id, status and attempts of each of the endpoint's deliveries from `GET /api/orgs/acme/webhook-deliveries/`. After an admin's `PATCH {"active": false}`, the list still shows every recorded id with the same status and attempts.
- **Changing event types keeps existing deliveries.** An endpoint on `["invoice.paid"]` has one `invoice.paid` delivery. After `PATCH {"event_types": ["payment.created"]}`, that delivery is still listed. A later `record_event(..., "invoice.paid", ...)` creates no delivery for this endpoint.
- **Reordered event types change nothing.** An endpoint has `["invoice.paid", "payment.created"]`. `PATCH {"event_types": ["payment.created", "invoice.paid"]}` returns 200 with `["invoice.paid", "payment.created"]`, and the `AuditLog` count is unchanged.
- **PUT.** A full body with a new `url` returns 200 and stores the change. A PUT that repeats the stored values returns 200 and writes no audit row.
- **Delete is not offered.** An owner's DELETE gets 405 with `{"detail": "Method \"DELETE\" not allowed."}`, and the endpoint still exists.

*Audit:*
- **Endpoint creation is audited with its states.** Exactly one `webhook_endpoint.created` row exists, with the admin as actor, `from_state` null and `to_state == "active"`.
- **Deactivating an endpoint is audited.** `PATCH {"active": false}` writes exactly one `webhook_endpoint.updated` row with the admin as actor, from `active` to `inactive`.
  - Its `data` has no `signing_secret` key, and `json.dumps(row.data)` does not contain the secret value.
  - The `WebhookDelivery` count is unchanged.
- **URL change keeps the same states.** An owner's `url` PATCH writes one `updated` row, from `active` to `active`.
- **PATCH that changes nothing writes no row.** A PATCH with the current `url` and `event_types` returns 200, and the audit count is unchanged.

*Lock order and races:*
- **Endpoint writes take the write lock first.** Checked with `block_statements`:
  - The create's first statement starts with `UPDATE "tenancy_organization"`.
  - The PATCH's first statement starts with `UPDATE "webhooks_webhookendpoint"`.
  - In each block, every `SELECT` of `tenancy_membership` and of `webhooks_webhookendpoint` comes after that statement.
- **Caller demoted or removed before the change is made:**
  - A hook at `"webhooks.update_endpoint"` demotes the admin to `member`, and the PATCH returns 403 with the permission body.
  - A hook at `"webhooks.create_endpoint"` deletes the admin's membership, and the create returns 404.
  - In both cases the endpoint is still active, no new endpoint exists, and the audit count is unchanged.
- **Write lock not taken in time.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`:
  - The create returns 409 with `{"detail": "The organization is being changed by another request. Try again."}`.
  - The PATCH returns 409 with `{"detail": "The webhook endpoint is being changed by another request. Try again."}`.
  - Neither is 500. The endpoint count, the endpoint's fields and the audit count are unchanged.
- **Two deactivations at the same time.** `run_scenario("webhooks.concurrent_endpoint_deactivations", tmp_path)`:
  - Both statuses are 200, both bodies have `active` false, and neither status is 500.
  - The stored `active` is false, and `updated_rows == [["active", "inactive"]]`.

**Tests in `tests/test_webhook_access.py`:**
- **Admin manages an endpoint.** An admin's create, retrieve and PATCH return 201, 200 and 200.
- **Member is refused.** A member's GET on the endpoint list and POST to it each return 403 with `{"detail": "You do not have permission to perform this action."}`, and no endpoint is created.
- **Viewer is refused.** A viewer's GET on the endpoint list returns 403 with the same body.
- **Non-member gets 404.** A `beta` admin's `GET /api/orgs/acme/webhook-endpoints/` returns 404 with the same body as for slug `no-such-org`.
- **Foreign id under own slug gets 404.** A `beta` admin's GET and PATCH on `/api/orgs/beta/webhook-endpoints/<acme endpoint id>/` each return 404, and the `acme` endpoint is unchanged.
- **Lists are scoped.** An `acme` admin's endpoint list contains only `acme` endpoints.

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

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.generate_signing_secret() -> str`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.messages.DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.MAX_ATTEMPTS = 5`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.DeliveryNotPending(Exception)`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.race_calls(*calls) -> list[dict]` (each `{"returned": bool, "error_type": str | None, "error": str | None}`); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.webhooks.concurrent_final_attempts() -> dict`, `tests.concurrent_scenarios.webhooks.concurrent_failures() -> dict`; block 3 (Read-only webhook delivery API for admins and owners): `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`; block 4 (Redeliver a failed webhook delivery): `webhooks.messages.ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`, `webhooks.messages.DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`; block 4 (Redeliver a failed webhook delivery): `webhooks.services.redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery`; block 4 (Redeliver a failed webhook delivery): route `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/`; block 4 (Redeliver a failed webhook delivery): `tests.concurrent_scenarios.webhooks.concurrent_redelivers() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 6. Operator admin for webhooks, and the final build verification report

This block registers both webhook models in Django admin with no tenant scoping:
- Endpoints can be added, edited and deleted there under the API's field rules.
- The signing secret is never shown.
- `organization` is fixed once an endpoint is added.
- Deliveries are view-only.
- Admin writes no audit rows.

The block then produces the final verification report from a fresh clone of the webhooks-store branch head. Exercise it with `uv run pytest tests/test_admin_webhooks.py tests/test_smoke.py -q`, then follow the report steps below.

**`webhooks/admin.py`:**
- **`WebhookEndpointAdminForm(forms.ModelForm)`:**
  - `Meta.model = WebhookEndpoint` and `Meta.fields = ("organization", "url", "event_types", "active")`.
  - `url = forms.CharField(max_length=200, validators=[URLValidator()])`, with `URLValidator` from `django.core.validators`. It validates the raw string as DRF's `URLField` does, so a value without a scheme such as `example.com/hook` gets "Enter a valid URL." (`forms.URLField` would prefix a scheme first and accept it).
  - `event_types = forms.JSONField(required=False)`, declared explicitly so `[]` and empty input are not stopped by the field's "This field is required." and reach `clean_event_types`.
  - `clean_event_types(self)` returns `normalize_event_types(self.cleaned_data["event_types"])`, so admin shows the API's exact messages (`EVENT_TYPES_EMPTY` for `[]`, `EVENT_TYPES_NOT_LIST` for empty input, which parses to `None`) and stores names in `EVENT_TYPES` order.
- **`@admin.register(WebhookEndpoint) class WebhookEndpointAdmin(admin.ModelAdmin)`:**
  - `form = WebhookEndpointAdminForm` and `fields = ("organization", "url", "event_types", "active")`.
  - `list_display = ("__str__", "organization", "url", "active", "created_at")` and `list_select_related = ("organization",)`.
  - `get_readonly_fields(self, request, obj=None)` returns `("organization",)` when `obj is not None`, and `()` otherwise.
  - `save_model(self, request, obj, form, change)` sets `obj.signing_secret = generate_signing_secret()` when `not change`, then calls `super().save_model(request, obj, form, change)`.
  - `signing_secret` appears in no `fields`, `list_display`, `readonly_fields` or `search_fields`, and the model field is `editable=False`.
  - Deletes use Django's own delete view. Django refuses to delete an endpoint that has deliveries, because `WebhookDelivery.endpoint` uses `PROTECT`, and deletes an endpoint that has none.
  - Nothing in this class calls `record_event`.
- **`@admin.register(WebhookDelivery) class WebhookDeliveryAdmin(ViewOnlyAdmin)`:**
  - `ViewOnlyAdmin` is imported from `invoicing.admin` (line 25). It returns `False` from `has_add_permission`, `has_change_permission` and `has_delete_permission`, and drops `delete_selected`.
  - `list_display = ("__str__", "endpoint", "event_type", "status", "attempts", "next_attempt_at")`, `list_filter = ("status",)` and `list_select_related = ("endpoint",)`.

**Tests in `tests/test_admin_webhooks.py`.** They use a Django test `Client` with `force_login` for a superuser.

*Registration and visibility:*
- `admin.site.is_registered(WebhookEndpoint)` and `admin.site.is_registered(WebhookDelivery)` are both true, and `call_command("check", fail_level="WARNING")` raises nothing.
- The `/admin/webhooks/webhookendpoint/` changelist returns 200 and lists endpoints of both `acme` and `beta`.
- The `/admin/webhooks/webhookdelivery/` changelist returns 200 and lists deliveries of both organizations.

*Signing secret:*
- **Admin pages never show the signing secret.** The endpoint changelist and change page both return 200. Neither body contains the stored `signing_secret` value or `name="signing_secret"`.
- **Endpoint added in admin gets a generated secret.** A GET of the add page has no `signing_secret` field. The test then posts the add form with:
  - `organization`: the organization's id
  - `url`: `https://example.com/hook`
  - `event_types`: `'["invoice.paid"]'`
  - `active`: `on`

  The response is 302, and the new endpoint has a non-empty `signing_secret`.

*Field rules:*
- **Admin refuses an unknown event type.**
  - Posting the add form with `event_types` `'["invoice.deleted"]'` returns 200, with `response.context_data["adminform"].form.errors["event_types"] == ["Unknown event type: invoice.deleted."]`. No endpoint is created.
  - Posting the change form of an endpoint on `["invoice.paid"]` with that value shows the same error, and its `event_types` is still `["invoice.paid"]`.
- **Admin refuses an empty event type list.** Posting the add form with `event_types` `'[]'` returns 200 with `form.errors["event_types"] == ["Select at least one event type."]`, and no endpoint is created.
- **Admin refuses an invalid URL.** Posting `url` `not a url` returns 200 with `form.errors["url"] == ["Enter a valid URL."]`, and no endpoint is created.
- **Admin refuses a URL without a scheme.** Posting `url` `example.com/hook` returns 200 with `form.errors["url"] == ["Enter a valid URL."]`, the same error the API gives for that value, and no endpoint is created.
- **Endpoint organization cannot be changed in admin.** An `acme` endpoint has one delivery.
  - Its change page shows `organization` read-only, with no `name="organization"` input.
  - Posting the change form with `organization` set to `beta`'s id leaves the endpoint in `acme`.
  - A `beta` admin's `GET /api/orgs/beta/webhook-deliveries/` does not include the delivery, and an `acme` admin's `GET /api/orgs/acme/webhook-deliveries/` does.

*Deletes:*
- **Admin delete of an endpoint with deliveries is refused.** Posting `{"post": "yes"}` to `/admin/webhooks/webhookendpoint/<id>/delete/` returns 200 with a non-empty `response.context_data["protected"]`. The endpoint and its delivery still exist, with the field values read before the request.
- **Admin delete of an organization with deliveries is refused.** The organization's only dependent rows are an endpoint and its delivery, with no memberships. Posting `{"post": "yes"}` to `/admin/tenancy/organization/<id>/delete/` returns 200 with a non-empty `protected`. The organization, the endpoint and the delivery all still exist.
- **Endpoint without deliveries can be deleted in admin.** The same POST returns 302, and the endpoint no longer exists.

*Delivery cannot be added, changed or deleted in admin:*
- `GET /admin/webhooks/webhookdelivery/add/` returns 403.
- Posting the change form of a pending delivery with `status` `succeeded` returns 403.
- Posting `{"post": "yes"}` to that delivery's delete page returns 403.
- A GET of its change page returns 200.
- Afterwards, its `status`, `attempts`, `next_attempt_at` and `last_error` equal the values read before the requests.

*Admin changes write no audit row.* A superuser adds an endpoint, then posts its change form with `active` unchecked. Both changes are stored, and the `AuditLog` count is unchanged.

**Final verification report.** The report stays outside the tracked tree, so the checked SHA remains the branch head that merges. It is written to `<tmp>/verification.md` and handed over as the build's final report. Nothing is committed to the branch after the check.
1. After the last code, test and config commit, clone the local repository: `git clone <path of this repository> <tmp>/clone`, then `git -C <tmp>/clone checkout <webhooks-store branch>`. Record `git -C <tmp>/clone rev-parse HEAD` as the checked SHA, and confirm that it equals the webhooks-store branch head.
2. In `<tmp>/clone`, run `uv sync --locked`. This is the only step allowed to use the network.
3. With `UV_OFFLINE=1` set and network services unavailable, run each command below and record its exit code and the output line that proves the result:
   - `uv run ruff check .`
   - `uv run python manage.py check`
   - `uv run pytest -q`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py migrate --noinput`
   - `DJANGO_DB_PATH=<tmp>/empty.sqlite3 uv run python manage.py makemigrations --check --dry-run`, which must print `No changes detected`
4. Always run `cloc --include-lang=Python tenancy customers catalog audit invoicing payments subscriptions webhooks config --exclude-dir=migrations,tests` exactly once, and record its exit code, stdout and stderr.
   - Never install `cloc`, and never add it to `pyproject.toml`.
   - If `cloc` is missing or fails, mark the size `not measured`, quote the error output (when it is missing, the shell's `cloc: command not found` line, exit 127), and do not claim the 3,000-line goal.
   - If the Python `code` figure is below 3,000, state the exact figure and the shortfall, and add no scope or padding.
5. Write the report:
   - It states the checked SHA.
   - It has a table of exactly six rows: the five commands and `cloc`.
   - Each command row is marked `pass` or `fail`. The `cloc` row is marked `pass`, `fail` or `not measured`.
   - Each row quotes one output line from the run, such as the `pytest -q` summary line, `No changes detected`, the `cloc` `Python` line, or its error.
   - It makes no claim about a fresh clone of `main` after the merge, and notes that the whole-repo review does that check before the `base-v1` tag.

Interfaces:
- Produces: `webhooks.admin.WebhookEndpointAdminForm(forms.ModelForm)`, `webhooks.admin.WebhookEndpointAdmin(admin.ModelAdmin)`, `webhooks.admin.WebhookDeliveryAdmin(ViewOnlyAdmin)`
- Produces: the verification report at `<tmp>/verification.md`, outside the repository: the checked SHA plus a six-row pass/fail table. No commit follows the checked SHA.
- Consumes: Block 5: `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`)
- Consumes: Block 3: `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`
- Consumes: Block 1: `webhooks.services.generate_signing_secret() -> str`
- Consumes: Block 1: `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`)
- Consumes: Block 1: `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`)
- Consumes: Block 1: `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`
- Consumes: Block 1: `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`

Satisfies:
- webhook-endpoints:
  - "Webhook endpoint model and registration": "App and admin check clean" (admin half), "Endpoint is visible in admin across organizations", "Admin pages never show the signing secret", "Endpoint added in admin gets a generated secret", "Admin refuses an unknown event type", "Admin refuses an invalid URL", "Endpoint organization cannot be changed in admin".
  - "Edit and deactivate an endpoint without touching existing deliveries": the admin-page parts of "Admin delete of an endpoint with deliveries is refused" and "Admin delete of an organization with deliveries is refused", and "Endpoint without deliveries can be deleted in admin".
  - "Webhook state changes are audited": "Admin changes write no audit row".
- webhook-event-fanout: "Webhook delivery model and registration": "Delivery is visible in admin", "Delivery cannot be added, changed or deleted in admin".
- build-verification:
  - "Fresh clone passes every check": "All commands pass", "Report names the checked commit and makes no post-merge claim".
  - "Measured app size": "cloc count is reported", "cloc is unavailable".
  - "Verification table": "Table lists every command with proof".

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.events.EVENT_TYPES: tuple[str, ...]` (the 13 names in the order above); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.DeliveryStatus(models.TextChoices)`: `PENDING = "pending"`, `SUCCEEDED = "succeeded"`, `FAILED = "failed"`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookEndpoint` (fields `organization`, `url`, `event_types`, `active`, `signing_secret`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.models.WebhookDelivery` (fields `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`); block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.generate_signing_secret() -> str`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `webhooks.services.enqueue_deliveries(entry: AuditLog) -> list[WebhookDelivery]`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_endpoint(organization=None, **kw) -> WebhookEndpoint`; block 1 (Webhooks app and fan-out: one pending delivery per active subscribed endpoint): `tests.factories.make_webhook_delivery(endpoint=None, **kw) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.messages.DELIVERY_NOT_PENDING = "Delivery {id} is {status}; only pending deliveries accept attempts."`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.serializers.WebhookDeliverySerializer` (fields `("id", "endpoint", "event_type", "payload", "status", "attempts", "next_attempt_at", "last_error")`, all read-only); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.MAX_ATTEMPTS = 5`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.DeliveryNotPending(Exception)`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `webhooks.services.record_attempt(delivery: WebhookDelivery, ok: bool, error: str | None = None) -> WebhookDelivery`; block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.race_calls(*calls) -> list[dict]` (each `{"returned": bool, "error_type": str | None, "error": str | None}`); block 2 (`record_attempt`: success, exponential backoff and the S6 refusal): `tests.concurrent_scenarios.webhooks.concurrent_final_attempts() -> dict`, `tests.concurrent_scenarios.webhooks.concurrent_failures() -> dict`; block 3 (Read-only webhook delivery API for admins and owners): `webhooks.views.WebhookDeliveryViewSet`, routes `GET /api/orgs/<slug>/webhook-deliveries/` and `GET /api/orgs/<slug>/webhook-deliveries/<id>/`; block 4 (Redeliver a failed webhook delivery): `webhooks.messages.ONLY_FAILED_REDELIVER = "Only failed deliveries can be redelivered."`, `webhooks.messages.DELIVERY_LOCKED = "The delivery is being changed by another request. Try again."`; block 4 (Redeliver a failed webhook delivery): `webhooks.services.redeliver(*, delivery: WebhookDelivery, actor) -> WebhookDelivery`; block 4 (Redeliver a failed webhook delivery): route `POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/`; block 4 (Redeliver a failed webhook delivery): `tests.concurrent_scenarios.webhooks.concurrent_redelivers() -> dict`; block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.messages.ENDPOINT_LOCKED = "The webhook endpoint is being changed by another request. Try again."`, `EVENT_TYPES_NOT_LIST = "Enter a list of event type names."`, `EVENT_TYPES_EMPTY = "Select at least one event type."`, `UNKNOWN_EVENT_TYPE = "Unknown event type: {name}."`, `DUPLICATE_EVENT_TYPE = "Duplicate event type: {name}."`; block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.events.normalize_event_types(value: object) -> list[str]` (raises `django.core.exceptions.ValidationError`); block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.serializers.WebhookEndpointSerializer` (fields `("id", "organization", "url", "event_types", "active", "created_at")`, all read-only), `webhooks.serializers.WebhookEndpointCreateSerializer` (those fields plus `"signing_secret"`), `webhooks.serializers.WebhookEndpointWriteSerializer` (`url`, `event_types`, `active`); block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.services.create_endpoint(*, organization: Organization, actor, url: str, event_types: list[str], active: bool = True) -> WebhookEndpoint`; block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.services.update_endpoint(*, endpoint: WebhookEndpoint, actor, data: dict) -> WebhookEndpoint`; block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `webhooks.views.WebhookEndpointViewSet`, routes `GET`/`POST /api/orgs/<slug>/webhook-endpoints/` and `GET`/`PUT`/`PATCH /api/orgs/<slug>/webhook-endpoints/<id>/`; block 5 (Webhook endpoint API: create with a one-time secret, read, PUT and PATCH): `tests.concurrent_scenarios.webhooks.concurrent_endpoint_deactivations() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->