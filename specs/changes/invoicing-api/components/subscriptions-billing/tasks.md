## 1. Subscription record, period arithmetic and read-only subscriptions API

This block adds the `subscriptions` app and the calendar-month period arithmetic, and links invoices to subscription periods. Once it is built, every organization member can list and read subscriptions. Subscriptions are created by the test factory only; create, PATCH and cancel come in later blocks.

**Period arithmetic.** `subscriptions/periods.py` adds month offsets from the anchor day:
- In a month that lacks the anchor day, the boundary falls on that month's last day.
- Every boundary keeps the start's time of day and UTC `tzinfo`.
- Each boundary is computed from the anchor day, not from the previous boundary's day.

**`Subscription` model.** Its fields are:
- `organization`, `customer` and `price`, each `on_delete=PROTECT`;
- `status`, with choices `active` and `canceled`, default `active`;
- `current_period_start` and `current_period_end`;
- `cancel_at_period_end`, default `False`;
- `billing_anchor_day`, a `PositiveSmallIntegerField` with `CheckConstraint(condition=Q(billing_anchor_day__gte=1, billing_anchor_day__lte=31), name="subscription_anchor_day_1_31")`;
- `created_at` (`auto_now_add`) and `updated_at` (`auto_now`).

`__str__` returns `f"Subscription {self.pk} ({self.status})"`.

**Migrations.**
- `subscriptions/migrations/0001_initial.py` depends on `("tenancy", "0004_organization_slug_unique")`, `("customers", "0001_initial")` and `("catalog", "0001_initial")`.
- `invoicing/migrations/0003_invoice_subscription.py` depends on `("invoicing", "0002_seed_invoice_sequences")` and `("subscriptions", "0001_initial")`. It adds:
  - `Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")`;
  - `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`.
- `period_start` and `period_end` already exist on `Invoice` (`invoicing/models.py`) and are not touched.

**Wiring.**
- `config/settings.py`: append `"subscriptions"` to `INSTALLED_APPS` after `"payments"`. This keeps `tests/test_settings.py::LATER_COMPONENT_APPS` order.
- `config/urls.py`: add `tenant_router.register("subscriptions", SubscriptionViewSet, basename="subscriptions")`.
- `invoicing/serializers.py`: `InvoiceReadSerializer.Meta.fields` appends `"subscription"` after `"lines"`. It stays in `read_only_fields`. `InvoiceCreateSerializer` and `InvoiceUpdateSerializer` stay without `subscription`, `period_start` and `period_end`, so client values for them are ignored.
- `subscriptions/admin.py`: `SubscriptionAdmin` subclasses the existing `invoicing.admin.ViewOnlyAdmin`, so the add page, a change POST and a delete POST each get 403 and the change page GET gets 200.
- `tests/test_layering.py`:
  - add `"subscriptions"` to `PACKAGES`;
  - add `ALLOWED["subscriptions"] = {"tenancy", "customers", "catalog", "audit", "invoicing", "payments"}`.
- Existing invoice key-set assertions gain `"subscription"`:
  - `INVOICE_KEYS` and the `InvoiceReadSerializer.Meta.fields` list in `tests/test_invoice_drafts.py`;
  - `READ_KEYS` in `tests/test_invoice_void.py`.

**`SubscriptionViewSet`.**
- It is `mixins.ListModelMixin, mixins.RetrieveModelMixin, TenantGenericViewSet`, with `serializer_class = SubscriptionSerializer` and `min_roles = {}`.
- `get_queryset()` returns `Subscription.objects.filter(organization=self.organization).order_by("-id")`.
- It has no `destroy`, so an owner's DELETE gets 405.

**Acceptance criteria**

Tests go in `tests/test_subscription_periods.py`, `tests/test_subscription_model.py` and `tests/test_subscription_read_api.py`.

Periods:
- A start of 2027-01-15T10:00Z gives these period ends:
  - month ×1 → 2027-02-15T10:00Z;
  - month ×3 → 2027-04-15T10:00Z;
  - year ×1 → 2028-01-15T10:00Z.
- The period after one ending 2027-02-15T10:00Z starts at 2027-02-15T10:00Z.
- Anchor 31 from 2027-01-31T00:00Z gives 2027-02-28 and then 2027-03-31.
- Anchor 31 from 2028-01-31 gives 2028-02-29 and then 2028-03-31.
- Anchor 30 from 2027-01-30T08:00Z gives 2027-02-28T08:00Z and then 2027-03-30T08:00Z.
- Yearly anchor 29 from 2028-02-29 gives 2029-02-28 and then 2030-02-28.

Model, migrations and admin:
- `call_command("check", fail_level="WARNING")` passes.
- `admin.site.is_registered(Subscription)` is `True`.
- As a superuser, admin add GET, a change POST with another `price`, and a delete POST for a subscription with no invoice each return 403, and the rows are unchanged. The change page GET returns 200.
- Inserting a second invoice with the same (subscription, period_start) raises `IntegrityError`. Two invoices with null `subscription` both save.
- `delete()` on a subscription with a finalized invoice raises `ProtectedError`. The invoice keeps its number.
- `manage.py migrate` on an empty `DJANGO_DB_PATH` file, run in a subprocess as in `tests/test_migrations.py::manage`, creates `subscriptions_subscription` and an `invoicing_invoice.subscription_id` column. `makemigrations --check --dry-run` reports "No changes detected".

Factory:
- `make_subscription(org, customer, recurring_price)` returns an `active` subscription whose `current_period_end` is after its `current_period_start`.

Read API:
- A viewer's GET on the list and on the detail returns 200 with the subscription.
- A non-member's GET on the list and on the detail returns 404 `{"detail": "Not found."}`.
- An owner's DELETE returns 405, and the row still exists.
- A viewer's read of the invoice that `make_invoice(subscription=s, period_start=..., period_end=...)` creates shows the subscription id and both period values. An API-drafted invoice shows all three as null.

Client-sent link values are ignored:
- A member's invoice create sends `subscription`, `period_start` and `period_end`, and gets 201 with all three null.
- A draft PATCH with the same values gets 200 with all three null, and a fresh DB read agrees.

Admin read-only for the link fields:
- A superuser's admin POSTs to the Invoice change form and the add form with `subscription`, `period_start` and `period_end` leave all three null on a fresh read.
- The Invoice change page HTML has no `name="subscription"` input and shows the field read-only.

**Exercise:** `uv run pytest -q tests/test_subscription_periods.py tests/test_subscription_model.py tests/test_subscription_read_api.py tests/test_invoice_drafts.py tests/test_invoice_void.py tests/test_layering.py tests/test_migrations.py`, then `uv run ruff check .` and `uv run python manage.py check`.

Interfaces:
- Produces: `subscriptions.models.SubscriptionStatus(models.TextChoices)` with `ACTIVE = "active"`, `CANCELED = "canceled"`
- Produces: `subscriptions.models.Subscription` with fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`
- Produces: `invoicing.models.Invoice.subscription` (nullable FK, PROTECT, `related_name="invoices"`) and constraint `invoice_one_per_subscription_period`
- Produces: `subscriptions.periods.months_for(interval: str, interval_count: int) -> int` (`"month"` → 1, `"year"` → 12, multiplied by `interval_count`)
- Produces: `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime` (moves `start` forward `months` months to day `min(anchor_day, calendar.monthrange(y, m)[1])`, keeping the time and UTC `tzinfo`)
- Produces: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- Produces: `subscriptions.serializers.SubscriptionSerializer` with `Meta.fields = ("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`, all read-only
- Produces: `subscriptions.views.SubscriptionViewSet` routed at `GET /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`
- Produces: `subscriptions.admin.SubscriptionAdmin(invoicing.admin.ViewOnlyAdmin)`
- Produces: `tests.factories.make_recurring_price(product=None, **kw)` (defaults `type="recurring"`, `interval="month"`, `interval_count=1`, `currency="USD"`, `unit_amount=1000`)
- Produces: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription` (`current_period_start` defaults to `timezone.now()`, `billing_anchor_day` to that start's `.day`, `current_period_end` to `period_end(start, interval=price.interval, interval_count=price.interval_count, anchor_day=anchor)`, `status="active"`; creates no invoice)

Satisfies: subscription-periods: "Period length follows the price interval" (all scenarios), "Period boundaries are computed from the anchor day" (all scenarios); subscription-model: "Subscription model" (System check is clean, Registered in admin, Subscription is read-only in admin), "Invoices link to a subscription period" (Second invoice for the same period is refused by the database, Invoices without a subscription are not constrained, Migrations apply and agree with models, Subscription with invoices cannot be deleted, Subscription link shown on invoice reads, Client-sent subscription link ignored (create, PATCH and fresh-read parts), Subscription link read-only in Django admin (post and page parts)), "Subscription factories"; subscription-api: "Subscription endpoints and roles" (Viewer reads subscriptions, Non-member gets 404, Delete is not offered); subscriptions-build-checks: "Component leaves main green"

## 2. Create a subscription with its first finalized invoice

This block adds `POST /api/orgs/<slug>/subscriptions/` for admins and owners. In one transaction it creates the subscription and builds and finalizes its first period's invoice.

**Messages.** `subscriptions/messages.py` defines:
- `CUSTOMER_ARCHIVED = "Customer is archived."`
- `PRICE_INACTIVE = "Price is not active."`
- `PRODUCT_INACTIVE = "Product is not active."`
- `PRICE_NOT_RECURRING = "Price is not recurring."`
- `INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'`
- `SUBSCRIPTION_LOCKED = "The subscription is being changed by another request. Try again."`

**Serializer and view.**
- `SubscriptionCreateSerializer` takes `customer = TenantPrimaryKeyRelatedField(queryset=Customer.objects.all())` and `price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all())`. It checks only shape and existence, so other keys sent (`status`, `billing_anchor_day`, `current_period_start`, …) are ignored.
- `SubscriptionViewSet` gains `CreateModelMixin` and the existing `invoicing.views.ReadFormMixin` (listed first), with `write_serializer_classes = {"create": SubscriptionCreateSerializer}`, `read_serializer_class = SubscriptionSerializer` and `min_roles = {"create": Role.ADMIN}`.
- `perform_create` calls the service inside `locking.api_lock_conflict(SUBSCRIPTION_LOCKED)` and answers 201 with the read form.

**`create_subscription`**, in order:
1. Call `hooks.before_transaction("subscriptions.create_subscription", organization_id=..., customer_id=..., price_id=...)`.
2. Open `transaction.atomic()` and call `locking.lock_row(Organization, organization.pk)`.
3. Call `recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)`.
4. Re-read the customer, then the price with `select_related("product")`, each filtered by `organization_id`. A missing row raises `ValidationError({"<field>": [INVALID_PK.format(pk=id)]})`.
5. Raise the first failure, in this order: archived customer → `{"customer": [CUSTOMER_ARCHIVED]}`; `price.active` false → `{"price": [PRICE_INACTIVE]}`; `price.product.active` false → `{"price": [PRODUCT_INACTIVE]}`; `price.type != "recurring"` → `{"price": [PRICE_NOT_RECURRING]}`. The price rules use `check_price_rules`.
6. Set `start = timezone.now()`, `anchor = start.day` and `end = period_end(...)`.
7. Insert the subscription.
8. Build the invoice with `build_period_invoice`.
9. Call `invoicing_services.finalize_invoice(invoice, actor=actor, issued_at=start)`, through `from invoicing import services as invoicing_services`, so tests can patch `invoicing.services.finalize_invoice` and `invoicing.services.bump_sequence`.
10. Call `record_subscription_event(sub, actor, "subscription.created", None, "active")`.

**`build_period_invoice`.**
- It calls `builders.build_invoice(organization=subscription.organization, customer=subscription.customer, currency=price.currency, discount_percent=Decimal("0"), subscription=subscription, period_start=period_start, period_end=period_end)`.
- It then calls `builders.build_line(invoice=..., description=f"{price.product.name} ({period_start:%Y-%m-%d} – {period_end:%Y-%m-%d})", quantity=1, unit_amount=price.unit_amount, tax_rate=Decimal("0"), price=price)`. The separator is a spaced en dash, U+2013.
- It calls `builders.recalculate_totals(invoice)` and returns the draft.
- All builder calls go through `from invoicing import builders`.

**Acceptance criteria** (`tests/test_subscription_create.py`, clock frozen with `tests.clock.freeze`)

Successful create:
- An admin POST at 2027-01-31T09:00Z returns 201 with `current_period_start` 2027-01-31T09:00Z, `current_period_end` 2027-02-28T09:00Z, `billing_anchor_day` 31, status `active` and `cancel_at_period_end` false.
- Sending `status: "canceled"`, `billing_anchor_day: 5` and a 2020 `current_period_start` still gives `active`, the creation-time start and anchor 31.
- Exactly one invoice exists for the subscription. It is `open`, has a number, its `period_start` and `period_end` equal the subscription's period, and `issued_at == period_start`.
- A "Pro plan" EUR 1999 price in an org with `payment_terms_days=14`, started 2027-01-31, gives an invoice with:
  - currency EUR, discount 0, tax 0 and total 1999;
  - one line with quantity 1, unit_amount 1999, tax_rate 0, linked to the price, with description `Pro plan (2027-01-31 – 2027-02-28)`;
  - `due_at == issued_at + 14 days`.
- One `subscription.created` row exists, with actor = the admin, `from_state` null and `to_state` `active`. One `invoice.finalized` row for the invoice has actor = the admin.

Refusals, each leaving subscription and invoice counts unchanged:
- An archived customer gets 400 `{"customer": ["Customer is archived."]}`.
- A customer of another org gets 400 on `customer`.
- A deactivated price gets 400 `{"price": ["Price is not active."]}`.
- An active price of an inactive product gets 400 `{"price": ["Product is not active."]}`.
- A one-off price gets 400 `{"price": ["Price is not recurring."]}`.
- A price of another org gets 400 on `price`.
- A member's create and a viewer's create each get 403 `{"detail": "You do not have permission to perform this action."}`.

Rollback and lock handling:
- With `invoicing.services.finalize_invoice` patched to raise `InvoiceStateConflict("Cannot finalize an invoice with status 'open'.")` (a real finalize refusal, not a locked-database error), the response is 409 `{"detail": "Cannot finalize an invoice with status 'open'."}`. The subscription and invoice counts, the `InvoiceSequence` row and the audit count are unchanged.
- With `invoicing.services.bump_sequence` patched to raise `OperationalError("database is locked")`, the response is 409 `{"detail": "The subscription is being changed by another request. Try again."}`. The subscription and invoice counts, the `InvoiceSequence` row and the audit count are unchanged.
- Under `CaptureQueriesContext`, `tests.sql.block_statements` shows the first statement is an `UPDATE` of `tenancy_organization`. Every `SELECT` of the membership, customer, price and product comes after it.

Races injected through `hooks.before_transaction` at point `"subscriptions.create_subscription"`:
- The admin is demoted to `member` → 403. Nothing is written, and no `invoice.finalized` row names that admin.
- The customer is archived → 400 `{"customer": ["Customer is archived."]}`. Nothing is written.
- The price is deactivated → 400 `{"price": ["Price is not active."]}`, and no `subscription.created` row exists.

**Exercise:** `uv run pytest -q tests/test_subscription_create.py`, or POST with an admin token and then GET `/api/orgs/<slug>/invoices/?customer=<id>`.

Interfaces:
- Produces: `POST /api/orgs/<slug>/subscriptions/` with body `{"customer": <id>, "price": <id>}` → 201 `SubscriptionSerializer` data
- Produces: `subscriptions.messages.CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (literal values above)
- Produces: `subscriptions.serializers.SubscriptionCreateSerializer` (fields `customer`, `price`)
- Produces: `subscriptions.invoices.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice` (returns a draft with its single line and totals; does not finalize)
- Produces: `subscriptions.services.check_price_rules(price: Price) -> None` (raises `ValidationError({"price": [PRICE_INACTIVE | PRODUCT_INACTIVE | PRICE_NOT_RECURRING]})`, checked in that order)
- Produces: `subscriptions.services.record_subscription_event(subscription: Subscription, actor, action: str, from_state: str | None, to_state: str | None) -> AuditLog` (calls `audit_services.record_event(subscription.organization, actor, action, subscription, from_state, to_state, SubscriptionSerializer(subscription).data)`)
- Produces: `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`
- Consumes: Block 1: `subscriptions.models.Subscription` with fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- Consumes: Block 1: `subscriptions.serializers.SubscriptionSerializer` with `Meta.fields = ("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`, all read-only
- Consumes: Block 1: `subscriptions.views.SubscriptionViewSet` routed at `GET /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`
- Consumes: Block 1: `invoicing.models.Invoice.subscription` (nullable FK, PROTECT, `related_name="invoices"`) and constraint `invoice_one_per_subscription_period`
- Consumes: Block 1: `tests.factories.make_recurring_price(product=None, **kw)` (defaults `type="recurring"`, `interval="month"`, `interval_count=1`, `currency="USD"`, `unit_amount=1000`)

Satisfies: subscription-api: "Create a subscription" (Admin creates a subscription, Client-sent server fields are ignored), "Create refuses invalid customers and prices" (all scenarios), "Subscription endpoints and roles" (Member and viewer refused writes — create part), "Subscription writes are checked against a fresh read and lose races cleanly" (Locked database inside the finalize service on create, Create takes the write lock before the re-read, Caller demoted before the create's transaction, Customer archived before the create's transaction, Price deactivated before the create's transaction); subscription-invoicing: "First period invoiced on create" (both scenarios), "Subscription invoice content" (Line and totals); subscription-audit: "Subscription events are audited" (Create audited)

## 3. Change a subscription's price (PATCH)

This block adds `PATCH /api/orgs/<slug>/subscriptions/<id>/` for admins and owners. The only field it applies is `price`.

**Serializer, view and new constants.**
- `SubscriptionUpdateSerializer` has `price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all(), required=False)`. Every other key is ignored.
- The viewset gains `PatchUpdateMixin`, uses `invoicing.views.ReadFormPatchMixin` in place of `ReadFormMixin`, maps `"partial_update": SubscriptionUpdateSerializer` and sets `min_roles["partial_update"] = Role.ADMIN`.
- `perform_update` calls `change_price(subscription=serializer.instance, price_id=(validated price).pk or None, actor=request.user)` inside `api_lock_conflict(SUBSCRIPTION_LOCKED)`.
- New constants:
  - `PRICE_MISMATCH = "New price must have the same currency, interval and interval_count as the current price."`
  - `ALREADY_CANCELED = "Subscription is already canceled."`

**`change_price`**, in order:
1. Call `hooks.before_transaction("subscriptions.change_price", subscription_id=...)`.
2. Open `atomic()` and call `locking.lock_row(Subscription, pk)`.
3. Call `recheck_caller(min_role=Role.ADMIN)`. The caller is re-checked before the fresh subscription read.
4. Re-read the subscription with its price.
5. If `price_id` is given, re-read that price with `select_related("product")` in the organization. A missing row raises `{"price": [INVALID_PK…]}`.
6. If `price_id` is `None` or equals `fresh.price_id`, return `fresh` with nothing written and no audit row.
7. If `fresh.status == SubscriptionStatus.CANCELED`, raise `Conflict(ALREADY_CANCELED)`.
8. Call `check_price_rules(new_price)`.
9. If currency, `interval` or `interval_count` differ from the current price, raise `ValidationError({"price": [PRICE_MISMATCH]})`.
10. Set `fresh.price = new_price`, call `save_fields(fresh, ["price"])`, and record `subscription.price_changed` with `str(old_price_id)` and `str(new_price_id)`.

`save_fields` is the single write seam that tests patch. It calls `subscription.save(update_fields=[*fields, "updated_at"])`.

**Acceptance criteria** (`tests/test_subscription_price_change.py`)

Valid changes:
- A valid PATCH to a same-currency, same-interval price returns 200 showing the new price. The invoice count and totals are unchanged.
- It writes one `subscription.price_changed` row with actor = the admin, `from_state` = A's id and `to_state` = B's id.
- On an `active` subscription with `cancel_at_period_end` true, a compatible price change returns 200 and writes one `subscription.price_changed` row.

Mismatch refusals: different currency, monthly → yearly, and `interval_count` 1 → 3 each give 400 with the mismatch message. `price_id` and the audit count are unchanged.

Inactive product: a compatible active price of an inactive product gives 400 `{"price": ["Product is not active."]}`.

Prices that are not in the organization:
- On an `active` and on a `canceled` `acme` subscription, a `beta` price id and an id no price has each give 400 `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`, never 409.
- `price_id`, status and the audit count are unchanged.

Other fields: a PATCH of `status`, `current_period_end`, `cancel_at_period_end` and `customer` returns 200, and those fields are unchanged.

Sending the current price, or no price:
- Sending the current, since-deactivated, price returns 200 with nothing changed and no audit row.
- On a `canceled` subscription, a body with no `price` and a body with the current price each return 200 with status `canceled`, nothing changed and no audit row.

Canceled subscription: a compatible price change on a `canceled` subscription (status set via ORM) returns 409 `{"detail": "Subscription is already canceled."}`.

Roles: a member's PATCH and a viewer's PATCH each get 403 with the permission message, and the price is unchanged.

Locked database: with `subscriptions.services.save_fields` patched to raise `OperationalError("database is locked")`, the response is 409 `{"detail": "The subscription is being changed by another request. Try again."}`. `price_id` is unchanged and no `subscription.price_changed` row exists.

Demotion race: with a hook at `"subscriptions.change_price"` that demotes the admin to `viewer`, the response is 403, nothing is changed and no audit row is written.

**Exercise:** `uv run pytest -q tests/test_subscription_price_change.py`.

Interfaces:
- Produces: `PATCH /api/orgs/<slug>/subscriptions/<id>/` with body `{"price": <id>}` → 200 `SubscriptionSerializer` data
- Produces: `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`
- Produces: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Produces: `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED` (literal values above)
- Produces: `subscriptions.serializers.SubscriptionUpdateSerializer` (field `price`, optional)
- Consumes: Block 2: `subscriptions.services.check_price_rules(price: Price) -> None` (raises `ValidationError({"price": [PRICE_INACTIVE | PRODUCT_INACTIVE | PRICE_NOT_RECURRING]})`, checked in that order)
- Consumes: Block 2: `subscriptions.services.record_subscription_event(subscription: Subscription, actor, action: str, from_state: str | None, to_state: str | None) -> AuditLog`
- Consumes: Block 2: `subscriptions.messages.CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED`
- Consumes: Block 1: `subscriptions.views.SubscriptionViewSet` routed at `GET /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`
- Consumes: Block 1: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`

Satisfies: subscription-api: "Change the subscription's price" (Valid price change, Different currency refused, Different interval refused, Different interval_count refused, Price of an inactive product refused, Price of another organization or no price, Other fields not applied, PATCH sending the current, since deactivated, price, PATCH without a price change on a canceled subscription, Price change on a canceled subscription refused, Price change on a subscription scheduled to cancel — PATCH part), "Subscription endpoints and roles" (Member and viewer refused writes — PATCH part), "Subscription writes are checked against a fresh read and lose races cleanly" (Locked database on price change, Caller demoted before a price change or cancel — price-change part); subscription-audit: "Subscription events are audited" (Price change audited, Same price sent writes no row, Refused price change writes no row)

## 4. Cancel a subscription now or at period end

This block adds `POST /api/orgs/<slug>/subscriptions/<id>/cancel/` for admins and owners. The body is `{"at_period_end": <bool>}`, which defaults to true.

**Serializer, view and new constant.**
- `CancelSerializer` has `at_period_end = serializers.BooleanField(required=False, default=True)`.
- The viewset gains `@action(detail=True, methods=["post"]) def cancel` and sets `min_roles["cancel"] = Role.ADMIN`. The action calls `get_object()`, validates the body, calls the service inside `api_lock_conflict(SUBSCRIPTION_LOCKED)`, and answers 200 with the read form.
- New constant: `ALREADY_SCHEDULED = "Subscription is already scheduled to cancel at period end."`

**`cancel_subscription`.** It trusts only `subscription.pk`. In order:
1. Call `hooks.before_transaction("subscriptions.cancel_subscription", subscription_id=...)`.
2. Open `atomic()` and call `lock_row(Subscription, pk)`.
3. When `require_role` is not `None`, call `recheck_caller(organization_id=subscription.organization_id, user=actor, min_role=require_role)`.
4. Re-read the subscription.
5. If `fresh.status == SubscriptionStatus.CANCELED`, raise `Conflict(ALREADY_CANCELED)`.
6. With `at_period_end` true:
   - if `cancel_at_period_end` is already set, raise `Conflict(ALREADY_SCHEDULED)`;
   - otherwise set it, call `save_fields(fresh, ["cancel_at_period_end"])`, and record `subscription.cancel_scheduled` (`active` → `active`).
7. With `at_period_end` false: set `fresh.status = SubscriptionStatus.CANCELED`, call `save_fields(fresh, ["status"])`, and record `subscription.canceled` (`active` → `canceled`).

It never writes the period fields and never touches invoices.

**Concurrency scenario.** Add `tests/concurrent_scenarios/subscriptions.py::two_immediate_cancels()`. It does the following:
- builds an org, an admin, a customer, a recurring price and a subscription on the file DB;
- starts two threads on `threading.Barrier(2)`, each POSTing `cancel/` with `{"at_period_end": false}` through `tests.api.client_for`, and each calling `connections.close_all()` before it exits;
- returns `{"responses": [{"status": int, "body": dict}, …], "status": str, "canceled_rows": int}`.

**Acceptance criteria** (`tests/test_subscription_cancel.py`)

Scheduled and immediate cancels:
- An empty body returns 200 with `cancel_at_period_end` true and status `active`. It writes one `subscription.cancel_scheduled` row with actor = the owner, `active` → `active`, and `data["cancel_at_period_end"] is True`.
- `{"at_period_end": false}` returns 200 with status `canceled`. The first invoice's status, total and amounts are unchanged. It writes one `subscription.canceled` row with actor = the owner, `active` → `canceled`.
- On an already-scheduled subscription, `{"at_period_end": false}` returns 200 `canceled` and writes one `subscription.canceled` row.

Refusals:
- On a `canceled` subscription, an empty body and `{"at_period_end": false}` each get 409 `{"detail": "Subscription is already canceled."}`. Nothing changes and the audit count is unchanged.
- A repeated empty-body cancel gets 409 `{"detail": "Subscription is already scheduled to cancel at period end."}`, and exactly one `subscription.cancel_scheduled` row exists.
- `{"at_period_end": "soon"}` gets 400 with an error on `at_period_end`, and the subscription is unchanged.
- A member's cancel and a viewer's cancel each get 403 with the permission message, and nothing changes.

Locked database: with `subscriptions.services.save_fields` patched to raise `OperationalError("database is locked")`, an immediate cancel gets 409 `{"detail": "The subscription is being changed by another request. Try again."}`. The status, `cancel_at_period_end` and period fields are unchanged, and no `subscription.canceled` row exists.

Races injected at hook point `"subscriptions.cancel_subscription"`:
- The admin is demoted to `viewer` → 403. Nothing changes.
- The admin's membership is deleted, on an empty-body cancel → 404 `{"detail": "Not found."}`. The subscription stays `active` with `cancel_at_period_end` false, and no `subscription.cancel_scheduled` row exists.

Concurrent cancels: `run_scenario("subscriptions.two_immediate_cancels", tmp_path)` gives one 200 and one 409 whose detail is `Subscription is already canceled.` or the lock message. Neither response is 500, the final status is `canceled`, and `canceled_rows == 1`.

**Exercise:** `uv run pytest -q tests/test_subscription_cancel.py`.

Interfaces:
- Produces: `POST /api/orgs/<slug>/subscriptions/<id>/cancel/` with body `{"at_period_end": <bool, default true>}` → 200 `SubscriptionSerializer` data
- Produces: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`
- Produces: `subscriptions.messages.ALREADY_SCHEDULED` (literal value above)
- Produces: `subscriptions.serializers.CancelSerializer` (field `at_period_end`)
- Produces: `tests.concurrent_scenarios.subscriptions.two_immediate_cancels() -> dict`
- Consumes: Block 3: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 3: `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED`
- Consumes: Block 2: `subscriptions.services.record_subscription_event(subscription: Subscription, actor, action: str, from_state: str | None, to_state: str | None) -> AuditLog`
- Consumes: Block 2: `subscriptions.messages.CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED`
- Consumes: Block 2: `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`
- Consumes: Block 1: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`

Satisfies: subscription-api: "Cancel a subscription" (Cancel at period end, Cancel immediately, Cancel an already canceled subscription, Repeated scheduled cancel, Immediate cancel of a scheduled subscription, Invalid at_period_end), "Subscription endpoints and roles" (Member and viewer refused writes — cancel part), "Subscription writes are checked against a fresh read and lose races cleanly" (Locked database on cancel, Caller demoted before a price change or cancel — cancel part, Caller removed before a cancel, Two immediate cancels at the same time); subscription-audit: "Subscription events are audited" (Scheduled cancel audited, Immediate cancel audited)

## 5. run_billing: renew due subscriptions, cancel at period end, resume safely (S1, S2, S3, S5)

This block adds `manage.py run_billing [--now <ISO datetime>]`. It bills each due period in its own transaction under the subscription's write lock, catches up missed periods, cancels subscriptions scheduled to cancel, refuses subscriptions with broken rows, and prints the summary line. Locked-database skips and the uniqueness-conflict path come in Block 6. In this block those errors still propagate.

**Command.** The command is `subscriptions/management/commands/run_billing.py`, with empty `__init__.py` files in `management/` and `management/commands/`.
- `--now` is parsed with `django.utils.dateparse.parse_datetime`.
  - A naive value becomes `timezone.make_aware(value, datetime.UTC)`.
  - An aware value is converted with `.astimezone(datetime.UTC)`.
  - `None` or `ValueError` raises `CommandError(f"Invalid --now value: {raw}")` before anything is billed.
- Without `--now`, the run uses `timezone.now()`.
- `handle` calls `billing.run(now=..., stdout=self.stdout, stderr=self.stderr)` and writes `summary.line()` once with `self.stdout.write`.

**`run` loop.**
- It lists `Subscription.objects.filter(status=SubscriptionStatus.ACTIVE, current_period_end__lte=now).order_by("id").values_list("id", "current_period_end")`.
- For each `(sid, expected)`, it loops:
  1. Call `hooks.before_transaction("subscriptions.billing_period", subscription_id=sid)`.
  2. Call `outcome = bill_next_period(...)`.
  3. Act on the outcome:
     - `BILLED`: `invoices_created += 1`, `billed_ids.add(sid)`, set `expected = outcome.current_period_end`, and continue.
     - `SKIPPED_ALREADY_BILLED`: `skipped += 1`, set `expected = outcome.current_period_end`, and continue.
     - `CANCELED`: `canceled += 1`, and stop for this subscription.
     - `REFUSED`: write `f"run_billing: subscription {sid} not billed: {outcome.reason}"` to stderr, and stop for this subscription.
     - `NOT_ACTIVE` or `NOT_DUE`: stop for this subscription.

**`bill_next_period`.** It runs in one `transaction.atomic()`:
1. `locking.lock_row(Subscription, sid)`, then re-read the subscription with `select_related("price", "price__product", "customer", "organization")` and no `select_for_update`.
2. `fresh.status != SubscriptionStatus.ACTIVE` → `NOT_ACTIVE`.
3. `current_period_start >= expected_start` → `SKIPPED_ALREADY_BILLED`, carrying the re-read `current_period_end`.
4. `current_period_end > now` → `NOT_DUE`.
5. If `cancel_at_period_end` is set: set `fresh.status = SubscriptionStatus.CANCELED` with `save_fields(fresh, ["status"])`, record `subscription.canceled` (`active` → `canceled`, actor `None`), and return `CANCELED`. The period fields are left as they are.
6. If `refusal_reason(fresh)` returns a reason → `REFUSED(reason)`.
7. Otherwise bill the period:
   - set `start = current_period_end` and `end = period_end(start, …anchor)`;
   - call `build_period_invoice(subscription=fresh, price=fresh.price, period_start=start, period_end=end)`;
   - call `invoicing_services.finalize_invoice(invoice, actor=None, issued_at=start)`;
   - set both period fields and call `save_fields(fresh, ["current_period_start", "current_period_end"])`;
   - record `subscription.renewed` with `from_state = old_start.isoformat()` and `to_state = start.isoformat()`, actor `None`;
   - return `BILLED` with the new `current_period_end`.

Any other exception rolls back only the current period and ends the run.

**`refusal_reason(subscription)`** returns `None` or the first matching reason:
- `"price <id> is not a recurring month or year price"` (`type != "recurring"`, `interval` not in `{"month", "year"}`, or `interval_count` null or < 1);
- `"price <id> belongs to another organization"`;
- `"customer <id> belongs to another organization"`;
- `"billing_anchor_day <n> is outside 1-31"`;
- `"current_period_end <iso> does not match the period rules (expected <iso>)"`.

Archived customers and deactivated prices or products are not refusals.

**Test helpers** (`tests/billing_support.py`):
- `invoice_values(*fields)` returns a set of tuples over invoices with a subscription. It accepts invoice attribute names plus `"subscription"`, `"line_description"`, `"line_price_id"` and `"line_unit_amount"`, all read from the single line.
- `subscription_values()` returns a set of `(id, status, current_period_start, current_period_end)`.
- `reference_run(now, *fields)` runs `call_command("run_billing", "--now", now, stdout=StringIO(), stderr=StringIO())` inside `transaction.atomic()`, captures both value sets, then raises a private `_Rollback` exception and catches it, so the reference leaves the database unchanged.

**Acceptance criteria** (`tests/test_billing_run.py`, `tests/test_billing_stop_and_resume.py`)

Command entry:
- `call_command("run_billing", "--now", "2027-03-01T00:00:00Z")` completes.
- `--now 2027-03-01T00:00:00` bills the same set of periods as the `Z` form.
- `--now yesterday` raises `CommandError("Invalid --now value: yesterday")`, and the invoice count is unchanged.

Renewal and catch-up:
- A monthly subscription ending 2027-02-15T00:00Z, run with `--now 2027-04-20T00:00Z`, gets exactly three invoices: `period_start` 2027-02-15, 2027-03-15 and 2027-04-15, each with `issued_at == period_start`. Its current period becomes 2027-04-15 to 2027-05-15.
- Catch-up matches on-time billing: `reference_run` at the late `--now`, then three runs each at its period end, give equal sets of `(period_start, period_end, issued_at, due_at, line_description, total)`.
- A subscription whose period has not ended is not touched. A `canceled` subscription with a past period end gets no invoice.
- An archived customer is still billed, with `periods_skipped=0`.
- A subscription whose price and product were both deactivated still gets an invoice whose line links that price with its `unit_amount`.

Refused subscriptions, set up through the ORM:
- A subscription whose price is set to a one-off price gets no invoice, no audit row and unchanged periods. stderr has exactly one `run_billing: subscription <id> not billed:` line for it. The other due subscription is billed, and the summary shows `subscriptions_billed=1` and `periods_skipped=0`.
- An anchor-15 subscription whose end is set to the 20th is likewise not billed, with one stderr line.

Django admin cannot reprice:
- A superuser posts the `Price` change form with `type` one_off, `interval` year, `interval_count` 3, `currency` EUR and `unit_amount` 1200, and posts the customer change form with another org. A fresh read shows nothing changed.
- The run then bills one 1000 USD invoice linked to that price, writes no refusal line, and the first invoice is unchanged.

Cancels and the run:
- A subscription canceled with `at_period_end` true is set to `canceled` by the run with no new invoice, and the summary shows `subscriptions_canceled=1`. One `subscription.canceled` row exists with a null actor, `active` → `canceled`.
- A subscription PATCHed to a new price while scheduled to cancel is canceled by the run with no invoice.
- A stale in-memory instance loaded before the run, then passed to `cancel_subscription(at_period_end=False)` after the run advanced it, ends `canceled` with the run's period values.

Audit rows:
- Two renewals give two `subscription.renewed` rows, each with a null actor and `from_state` / `to_state` equal to the old and new `current_period_start` as `.isoformat()`.
- Two `invoice.finalized` rows have a null actor.

Fresh read and transaction scope:
- `block_statements` on a one-period run shows the first statement is an `UPDATE` of `subscriptions_subscription`. Every subscription `SELECT` for the checks comes after it.
- A hook at `"subscriptions.billing_period"` that cancels the subscription through `cancel_subscription(at_period_end=False)` gives no invoice and no `subscription.renewed` row. Exactly one `subscription.canceled` row exists, and the summary shows `subscriptions_billed=0` and `periods_skipped=0`.
- A hook that calls `bill_next_period` itself for the listed period gives `periods_skipped=1`, one invoice and one `subscription.renewed` row for that period, and a single advance.
- With `finalize_invoice` patched to raise `InvoiceStateConflict("Cannot finalize an invoice with status 'open'.")` on the second of two due periods (the run ends with that error), the first period's invoice, its `invoice.finalized` row, its `subscription.renewed` row and its advance are committed. The second period has none of these.
- With `finalize_invoice` patched to raise `InvoiceStateConflict("Cannot finalize an invoice with status 'open'.")`, the run raises that error. The period has nothing written, and the periods are unchanged.

Timestamps and summary:
- `test_subscription_datetimes_are_aware_utc` first asserts `settings.TIME_ZONE == "UTC"` and `settings.USE_TZ is True`. After a create and a renewal, every subscription and invoice datetime read back from the DB has a zero UTC offset.
- stdout contains exactly one `run_billing: subscriptions_billed=<n> invoices_created=<n> subscriptions_canceled=<n> periods_skipped=<n>` line.

Invoice link tails from Block 1: after the client-sent and admin-posted link attempts, a run past S's period end bills S's next period with `periods_skipped=0`.

Stop and resume:
- `test_S1_killed_run_resumes`: the hook raises `RuntimeError` before the second of three subscriptions. The rerun bills only the other two, and `(subscription, period_start, issued_at, total)` equals `reference_run`.
- `test_S2_error_inside_period_leaves_nothing`: `finalize_invoice` raises `InvoiceStateConflict("Cannot finalize an invoice with status 'open'.")` once, which ends the first run (not a locked-database error, so Block 6 does not turn it into a skip). After the first run that period has no invoice, no `invoice.finalized` row, no `subscription.renewed` row and no advance. After the rerun, `(subscription, period_start, period_end, issued_at, due_at, total)` equals the reference.
- `test_S3_second_run_does_nothing`: the second run reports `subscriptions_billed=0 invoices_created=0`. The invoice count is unchanged, and both the invoice and subscription value sets equal the reference.
- `test_S5_price_change_applies_forward_only`:
  - after a PATCH from the 1000 price to a compatible 1500 price, two runs (one at each period end) give the first invoice its total of 1000 and its original line;
  - both new invoices total 1500 and are linked to the new price;
  - `(subscription, period_start, period_end, issued_at, due_at, total, line_price_id, line_unit_amount)` equals the reference.

**Exercise:** `uv run python manage.py run_billing --now 2027-04-20T00:00:00Z` prints the summary line. Run the block's tests with `uv run pytest -q tests/test_billing_run.py tests/test_billing_stop_and_resume.py`.

Interfaces:
- Produces: `manage.py run_billing [--now <ISO datetime>]`
- Produces: `subscriptions.billing.OutcomeKind(enum.Enum)` with members `BILLED`, `ADVANCED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE`, `REFUSED` (`ADVANCED` is first returned in Block 6)
- Produces: `subscriptions.billing.PeriodOutcome` — `@dataclass(frozen=True)` with `kind: OutcomeKind`, `current_period_end: datetime | None = None`, `reason: str | None = None`
- Produces: `subscriptions.billing.Summary` — `@dataclass` with `billed_ids: set[int]`, `invoices_created: int = 0`, `canceled: int = 0`, `skipped: int = 0`, and `line() -> str` returning `f"run_billing: subscriptions_billed={len(self.billed_ids)} invoices_created={self.invoices_created} subscriptions_canceled={self.canceled} periods_skipped={self.skipped}"`
- Produces: `subscriptions.billing.refusal_reason(subscription: Subscription) -> str | None`
- Produces: `subscriptions.billing.bill_next_period(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`
- Produces: `subscriptions.billing.run(*, now: datetime, stdout, stderr) -> Summary`
- Produces: `tests.billing_support.invoice_values(*fields: str) -> set[tuple]`, `tests.billing_support.subscription_values() -> set[tuple]`, `tests.billing_support.reference_run(now: str, *fields: str) -> tuple[set[tuple], set[tuple]]`
- Consumes: Block 4: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`
- Consumes: Block 3: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 2: `subscriptions.invoices.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`
- Consumes: Block 2: `subscriptions.services.record_subscription_event(subscription: Subscription, actor, action: str, from_state: str | None, to_state: str | None) -> AuditLog`
- Consumes: Block 2: `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- Consumes: Block 1: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`

Satisfies: billing-run: "run_billing command entry point" (all scenarios), "Renew due subscriptions" (Three periods behind, Catch-up matches on-time billing, Not yet due, Canceled subscription untouched, Archived customer still billed, Deactivated price and product still billed, Subscription that breaks the period rules is not billed, Subscription with a mismatched period end is not billed, Django admin cannot stop or reprice a subscription's billing), "Cancel at period end during the run" (Canceled at the next run with no invoice), "One transaction per subscription period" (Write lock is taken before the re-read, Subscription canceled after the run listed it, Period billed by another writer after the run listed it, Earlier periods survive a later failure, Transition refusal from the finalize service ends the run), "Summary line" (format); billing-stop-and-resume: "S1 – killed run resumes", "S2 – error inside a period leaves nothing", "S3 – second run does nothing", "S5 – price change applies forward only"; subscription-periods: "Subscription datetimes are timezone-aware UTC" (both scenarios); subscription-api: "Subscription writes are checked against a fresh read and lose races cleanly" (Cancel does not overwrite an advanced period), "Change the subscription's price" (Price change on a subscription scheduled to cancel — run part); subscription-model: "Invoices link to a subscription period" (Client-sent subscription link ignored and Subscription link read-only in Django admin — run_billing parts); subscription-audit: "Subscription events are audited" (Renewal audited with null actor, Period-end cancel audited by the command)

## 6. run_billing overlap safety: locked-database skips and uniqueness conflicts (S4)

This block makes `run_billing` survive a locked database and a period that something else has already invoiced.

**Locked database.** In `run`, `bill_next_period` is wrapped to catch `OperationalError` where `locking.is_database_locked(exc)` is true. That counts `skipped += 1` and stops the subscription for this run; the period's atomic has already rolled back. Any other `OperationalError` is re-raised.

**Uniqueness conflict.** In `run`, `IntegrityError` is caught.
- If `Invoice.objects.filter(subscription_id=sid, period_start=expected).exists()` is false, the error is re-raised.
- Otherwise the run counts `skipped += 1`, calls `hooks.before_transaction("subscriptions.billing_conflict", subscription_id=sid)`, then calls `resolve_conflict(...)`.
- A locked database inside `resolve_conflict` stops the subscription with no extra count.

**`resolve_conflict`.** It runs in a new `atomic()` and first calls `lock_row(Subscription, sid)`. It then re-reads the subscription and the existing `Invoice` for `(sid, period_start)`. The first matching case decides the outcome:
1. `fresh.status == SubscriptionStatus.CANCELED` → `NOT_ACTIVE`.
2. `current_period_start >= period_start` → `ADVANCED` with the re-read end.
3. `cancel_at_period_end` → set `fresh.status = SubscriptionStatus.CANCELED` with `save_fields(fresh, ["status"])`, record `subscription.canceled` with a null actor, and return `CANCELED`. The periods are unchanged.
4. `refusal_reason(fresh)` returns a reason → `REFUSED(reason)`.
5. `not is_accepted_period_invoice(invoice, fresh)` → `REFUSED(f"invoice {invoice.pk} for period {period_start.isoformat()} cannot be used")`.
6. Otherwise advance both period fields to `[period_start, period_end(period_start, …))` without touching any invoice, record `subscription.renewed` (old start → new start ISO, null actor), and return `ADVANCED` with the new end.

The loop treats `ADVANCED` as: set `expected = outcome.current_period_end`, continue, and count nothing. `CANCELED` adds to `canceled`, and `REFUSED` writes its stderr line, as in Block 5.

**`is_accepted_period_invoice`** returns true when all of these hold:
- the invoice's organization and customer match the subscription's;
- `invoice.currency == subscription.price.currency`;
- `invoice.status` is in `{InvoiceStatus.OPEN, InvoiceStatus.PAID, InvoiceStatus.UNCOLLECTIBLE}` (`invoicing.models.InvoiceStatus`).

**Acceptance criteria** (`tests/test_billing_overlap.py`)

Locked database:
- Two subscriptions are due, and `invoicing.builders.build_invoice` raises `OperationalError("database is locked")` once for the first. The run completes with `periods_skipped=1`. The first subscription has no invoice and unchanged periods, and the second is billed. A rerun without the patch bills the first and reports `periods_skipped=0`.
- The same holds with `invoicing.services.bump_sequence` patched to raise once. Afterwards the first subscription also has no `invoice.finalized` and no `subscription.renewed` row for that period.

Accepted existing invoice:
- S is two periods behind and an `open` invoice for its next period was inserted via ORM. The run reports `periods_skipped=1`.
- That period still has exactly one invoice, the inserted one, with its number and total unchanged.
- S has advanced past it, S's second due period has one new invoice, and another due subscription is billed.
- A follow-up run one period later bills exactly S's next period with `periods_skipped=0`.

Unusable existing invoices:
- Four subscriptions are one period behind, with inserted invoices for the next period: a draft, a void, an `open` invoice of another customer, and an `open` invoice in another currency.
- The run completes with `periods_skipped=4`.
- Each subscription keeps its periods, gets no invoice and no `subscription.renewed` row, and each inserted invoice keeps its status, number and total.
- stderr has one `run_billing: subscription <id> not billed: invoice` line for each of the four.

Changes between the conflict and the re-read, injected with a hook at `"subscriptions.billing_conflict"`:
- `cancel_subscription(at_period_end=False)` → `periods_skipped=1`. S is `canceled` with its periods unchanged, and no `subscription.renewed` row exists.
- `cancel_subscription(at_period_end=True)` → `periods_skipped=1` and `subscriptions_canceled=1`. S is `canceled`, one `subscription.canceled` row with a null actor exists, and no `subscription.renewed` row exists.

Summary counts: a run bills one subscription for two periods and another for one, cancels one at period end, and skips one locked period on a fourth. stdout contains exactly `run_billing: subscriptions_billed=2 invoices_created=3 subscriptions_canceled=1 periods_skipped=1`.

S4:
- `test_S4_overlapping_run_skips_invoiced_period`: an accepted `open` invoice is inserted. The run reports `periods_skipped=1`, and that pair has exactly one invoice, the inserted one. All other `(subscription, period_start, issued_at, total)` values, including the subscription's later periods, equal `reference_run` minus the skipped pair. The reference is taken before the insert.
- `test_S4_locked_period_is_skipped_and_rerun_bills_it`: `build_invoice` raises a locked-database error once. The first run reports `periods_skipped=1` and creates no invoice for that period. After the rerun every pair has exactly one invoice, and the values equal the reference.

**Exercise:** `uv run pytest -q tests/test_billing_overlap.py`, then the full suite with `uv run pytest -q`, `uv run ruff check .` and `uv run python manage.py check`.

Interfaces:
- Produces: `subscriptions.billing.resolve_conflict(*, subscription_id: int, period_start: datetime, now: datetime) -> PeriodOutcome`
- Produces: `subscriptions.billing.is_accepted_period_invoice(invoice: Invoice, subscription: Subscription) -> bool`
- Consumes: Block 5: `subscriptions.billing.bill_next_period(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`
- Consumes: Block 5: `subscriptions.billing.run(*, now: datetime, stdout, stderr) -> Summary`
- Consumes: Block 5: `subscriptions.billing.refusal_reason(subscription: Subscription) -> str | None`
- Consumes: Block 5: `subscriptions.billing.OutcomeKind(enum.Enum)` with members `BILLED`, `ADVANCED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE`, `REFUSED`
- Consumes: Block 5: `subscriptions.billing.PeriodOutcome` — `@dataclass(frozen=True)` with `kind: OutcomeKind`, `current_period_end: datetime | None = None`, `reason: str | None = None`
- Consumes: Block 5: `tests.billing_support.invoice_values(*fields: str) -> set[tuple]`, `tests.billing_support.subscription_values() -> set[tuple]`, `tests.billing_support.reference_run(now: str, *fields: str) -> tuple[set[tuple], set[tuple]]`
- Consumes: Block 4: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`
- Consumes: Block 3: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 2: `subscriptions.services.record_subscription_event(subscription: Subscription, actor, action: str, from_state: str | None, to_state: str | None) -> AuditLog`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`

Satisfies: billing-run: "One transaction per subscription period" (Locked database skips the period, Locked database inside the finalize service skips the period), "Uniqueness conflict counted as skipped" (Period already invoiced elsewhere, Later runs are not stuck, Unusable existing invoice is not taken, Subscription canceled between the conflict and the re-read, Cancel scheduled between the conflict and the re-read), "Summary line" (Summary counts); billing-stop-and-resume: "S4 – overlapping runs bill once" (Losing run skips an invoiced period, Losing run skips a locked period and a rerun bills it); subscription-audit: "Subscription events are audited" (`subscription.renewed` when advanced past an existing invoice); subscriptions-build-checks: "Component leaves main green" (All checks pass)