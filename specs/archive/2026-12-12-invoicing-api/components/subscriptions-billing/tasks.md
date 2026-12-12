## 1. Subscriptions app and calendar-month period arithmetic

This block adds the `subscriptions` package with `apps.py` (`SubscriptionsConfig`, `name = "subscriptions"`) and `periods.py`, and appends `"subscriptions"` to `INSTALLED_APPS` in `config/settings.py` right after `"payments"`.

**Layering test.** `tests/test_layering.py` gains `"subscriptions"` in `PACKAGES`, and `ALLOWED["subscriptions"] = {"tenancy", "customers", "catalog", "audit", "invoicing", "payments"}`.

**`subscriptions/periods.py`:**
- `months_for` returns `1 × interval_count` for `month` and `12 × interval_count` for `year`. It raises `ValueError(f"Unknown interval: {interval}")` for any other interval, and `ValueError("interval_count must be at least 1")` when the count is below 1.
- `boundary` moves `start` forward `months` calendar months. The day is `min(anchor_day, calendar.monthrange(year, month)[1])`, and the time of day and UTC `tzinfo` are kept.
- `period_end` is `boundary(start, months_for(interval, interval_count), anchor_day)`.

**Tests**, in `tests/test_subscription_periods.py`, with all datetimes aware UTC:

| Start | Interval | `interval_count` | Anchor | Expected ends |
|---|---|---|---|---|
| 2027-01-15T10:00Z | month | 1 | 15 | 2027-02-15T10:00Z |
| 2027-01-15T10:00Z | month | 3 | 15 | 2027-04-15T10:00Z |
| 2027-01-15T10:00Z | year | 1 | 15 | 2028-01-15T10:00Z |
| 2027-01-31T00:00Z | month | 1 | 31 | 2027-02-28T00:00Z, then 2027-03-31T00:00Z |
| 2028-01-31T00:00Z | month | 1 | 31 | 2028-02-29T00:00Z, then 2028-03-31T00:00Z |
| 2027-01-30T08:00Z | month | 1 | 30 | 2027-02-28T08:00Z, then 2027-03-30T08:00Z |
| 2028-02-29T00:00Z | year | 1 | 29 | 2029-02-28T00:00Z, then 2030-02-28T00:00Z |

The tests also check:
- Consecutive periods are contiguous: the period after one ending 2027-02-15T10:00Z starts at 2027-02-15T10:00Z.
- `months_for("year", 2) == 24`.
- `months_for("week", 1)` and `months_for("month", 0)` raise `ValueError`.
- Every result has `utcoffset() == timedelta(0)`.

**Exercise:** `uv run pytest tests/test_subscription_periods.py tests/test_layering.py tests/test_settings.py -q`

Interfaces:
- Produces: `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`)
- Produces: `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`
- Produces: `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`
- Produces: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`

Satisfies: subscription-periods ("Period length follows the price interval": all four scenarios; "Period boundaries are computed from the anchor day": all four scenarios)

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

## 2. Subscription model, invoice period link, view-only admin and factory

This block adds the `Subscription` model, links invoices to a subscription period, and registers the model in admin.

**`subscriptions/models.py`:**
- `SubscriptionStatus(models.TextChoices)` with `ACTIVE = "active"` and `CANCELED = "canceled"`.
- `Subscription` fields:
  - `organization = ForeignKey("tenancy.Organization", PROTECT, related_name="subscriptions")`
  - `customer = ForeignKey("customers.Customer", PROTECT, related_name="subscriptions")`
  - `price = ForeignKey("catalog.Price", PROTECT, related_name="subscriptions")`
  - `status = CharField(max_length=10, choices=SubscriptionStatus.choices, default=SubscriptionStatus.ACTIVE)`
  - `current_period_start = DateTimeField()` and `current_period_end = DateTimeField()`
  - `cancel_at_period_end = BooleanField(default=False)`
  - `billing_anchor_day = PositiveSmallIntegerField()`
  - `created_at` (`auto_now_add`) and `updated_at` (`auto_now`)
- `Meta` adds `CheckConstraint(condition=Q(billing_anchor_day__gte=1, billing_anchor_day__lte=31), name="subscription_anchor_day_1_31")` and `Index(fields=["status", "current_period_end"], name="subscription_due_idx")`.
- `__str__` returns `f"Subscription {self.pk} ({self.status})"`.

**Migrations:**
- `subscriptions/migrations/0001_initial.py` depends on `("tenancy", "0004_organization_slug_unique")`, `("customers", "0001_initial")` and `("catalog", "0001_initial")`.
- `invoicing/migrations/0003_invoice_subscription.py` depends on `("invoicing", "0002_seed_invoice_sequences")` and `("subscriptions", "0001_initial")`. It adds:
  - `Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")`;
  - `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`.

**Invoice read form.** `"subscription"` is appended as the last key of `InvoiceReadSerializer.Meta.fields`, after `"lines"`. It is read-only. The invoice write serializers stay as they are, so a client-sent `subscription`, `period_start` or `period_end` is ignored without error.

Because the read form gains a key, these existing tests are updated:
- `INVOICE_KEYS` in `tests/test_invoice_drafts.py` (lines 28–33) gains `"subscription"`.
- The exact `Meta.fields` list in `tests/test_invoice_drafts.py` (lines 432–437) gets `"subscription"` after `"lines"`.
- `READ_KEYS` in `tests/test_invoice_void.py` (lines 23–28) gains `"subscription"`.
- `tests/test_invoice_finalize.py` line 173: `len(body) == 22` becomes `len(body) == 23`.

**Admin.** `subscriptions/admin.py` registers `SubscriptionAdmin(ViewOnlyAdmin)`, with:
- `list_display = ("__str__", "organization", "customer", "price", "status", "current_period_end", "cancel_at_period_end")`;
- `list_select_related = ("organization", "customer", "price")`.

`InvoiceAdmin` is already view-only, so its change page shows the three link fields with no input.

**Factory.** `tests/factories.py` gains `make_subscription(organization, customer, price, **kw)`:
- `current_period_start` defaults to `timezone.now()`.
- `billing_anchor_day` defaults to `current_period_start.day`.
- `current_period_end` defaults to `period_end(start, interval=price.interval, interval_count=price.interval_count, anchor_day=anchor)`.
- `status` defaults to `SubscriptionStatus.ACTIVE`.
- It saves the subscription and returns it.

**Tests**, in `tests/test_subscription_model.py`:
- `admin.site.is_registered(Subscription)` is `True`.
- `call_command("check", fail_level="WARNING")` raises nothing.
- Admin is read-only for a superuser using a session client:
  - `GET` on the add page returns 403;
  - posting the change form with another `price` returns 403;
  - posting the delete confirmation for a subscription with no invoice returns 403;
  - `GET` on the change page returns 200;
  - the Subscription rows equal what the test read before the requests.
- A second `make_invoice(subscription=s, period_start=P)` raises `IntegrityError`.
- Two invoices with `subscription=None` in one organization both save.
- `s.delete()` on a subscription with an invoice finalized through `finalize_invoice(inv, actor=None, issued_at=...)` raises `ProtectedError`. The subscription and invoice still exist, and the invoice keeps its number.
- A viewer reads an invoice drafted through `POST /api/orgs/<slug>/invoices/`. It shows `subscription`, `period_start` and `period_end` as null.
- A member creates an invoice and PATCHes a draft, both times sending `subscription=s.pk` and S's next period. The responses are 201 and 200, both show the three fields null, and a fresh DB read shows null too.
- A superuser posts the Invoice change form for a draft and the Invoice add form with those values. A fresh read of the draft shows null, and no invoice is created with a link. The change page HTML has no `name="subscription"`, `name="period_start"` or `name="period_end"` input.
- The factory returns an `active` subscription whose `current_period_end > current_period_start`.
- `tests/test_migrations.py` gains `test_migrate_on_an_empty_file_creates_the_subscription_table_and_invoice_link`. After `migrate`, `subscriptions_subscription` exists and `invoicing_invoice` has a `subscription_id` column.

**Exercise:** `uv run pytest tests/test_subscription_model.py tests/test_migrations.py tests/test_invoice_drafts.py tests/test_invoice_void.py tests/test_invoice_finalize.py -q`

Interfaces:
- Produces: `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`
- Produces: `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`)
- Produces: `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`
- Produces: `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`
- Produces: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`

Satisfies: subscription-model ("Subscription model": "System check is clean", "Registered in admin", "Subscription is read-only in admin"; "Invoices link to a subscription period": "Second invoice for the same period is refused by the database", "Invoices without a subscription are not constrained", "Migrations apply and agree with models", "Subscription with invoices cannot be deleted", "Subscription link shown on invoice reads" (drafted-invoice half), "Client-sent subscription link ignored" (API part), "Subscription link read-only in Django admin" (admin part); "Subscription factories": "Factory builds a usable subscription"); subscriptions-build-checks ("All checks pass")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 3. Subscription list, retrieve and create with a finalized first invoice

This block serves `GET` and `POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`. A create makes the subscription and its finalized first-period invoice in one guarded transaction, and writes an audit row.

**`subscriptions/messages.py`:**
- `CUSTOMER_ARCHIVED = "Customer is archived."`
- `PRICE_INACTIVE = "Price is not active."`
- `PRODUCT_INACTIVE = "Product is not active."`
- `PRICE_NOT_RECURRING = "Price is not recurring."`
- `INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'`
- `SUBSCRIPTION_LOCKED = "The subscription is being changed by another request. Try again."`

**`subscriptions/serializers.py`:**
- `SubscriptionSerializer` is the read form. Its fields are `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`, and `read_only_fields` is the same tuple.
- `SubscriptionCreateSerializer(serializers.Serializer)` has `customer = TenantPrimaryKeyRelatedField(queryset=Customer.objects.all())` and `price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all())`.

**`subscriptions/services.py`:**
- `check_subscribable_price(price)` raises `ValidationError({"price": [msg]})`. It checks, in this order: price inactive (`PRICE_INACTIVE`), product inactive (`PRODUCT_INACTIVE`), then `type != "recurring"` (`PRICE_NOT_RECURRING`).
- `build_period_invoice(...)` makes the draft, its line and its totals:
  1. `builders.build_invoice(organization=subscription.organization, customer=subscription.customer, currency=price.currency, discount_percent=Decimal("0"), subscription=subscription, period_start=period_start, period_end=period_end)`.
  2. `builders.build_line(invoice=inv, description=f"{price.product.name} ({period_start:%Y-%m-%d} – {period_end:%Y-%m-%d})", quantity=1, unit_amount=price.unit_amount, tax_rate=Decimal("0"), price=price)`. The separator is a spaced U+2013 en dash.
  3. `builders.recalculate_totals(inv)`, then it returns `inv`.
- `create_subscription` runs these steps:
  1. Call `hooks.before_transaction("subscriptions.create_subscription", organization_id=..., customer_id=..., price_id=...)`, then open `transaction.atomic()`.
  2. `locking.lock_row(Organization, organization.pk)`.
  3. `recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.ADMIN)`.
  4. Re-read the customer with `filter(pk=customer_id, organization_id=organization.pk)`. If it is missing, raise `{"customer": [INVALID_PK]}`.
  5. Re-read the price with `select_related("product").filter(pk=price_id, organization_id=organization.pk)`. If it is missing, raise `{"price": [INVALID_PK]}`.
  6. If the customer is archived, raise `{"customer": [CUSTOMER_ARCHIVED]}`.
  7. Call `check_subscribable_price(price)`.
  8. Set `start = timezone.now()`, `anchor = start.day` and `end = period_end(...)`.
  9. Insert the subscription.
  10. Call `build_period_invoice`, then `invoicing_services.finalize_invoice(inv, actor=actor, issued_at=start)`.
  11. Call `audit_services.record_event(organization, actor, "subscription.created", sub, None, SubscriptionStatus.ACTIVE, SubscriptionSerializer(sub).data)`.

**`subscriptions/views.py`:**
- `SubscriptionViewSet(ReadFormMixin, ListModelMixin, RetrieveModelMixin, CreateModelMixin, TenantGenericViewSet)`.
- `min_roles = {"create": Role.ADMIN}`.
- `get_queryset` returns `Subscription.objects.filter(organization=self.organization).select_related("customer", "price").order_by("-id")`.
- `perform_create` calls the service inside `locking.api_lock_conflict(SUBSCRIPTION_LOCKED)`.

**Routing.** `config/urls.py` adds `tenant_router.register("subscriptions", SubscriptionViewSet, basename="subscriptions")`.

**Tests**, in `tests/test_subscription_create.py`. The clock is frozen with `tests.clock.freeze`.

*Reads and roles:*
- A viewer gets 200 on the list and on the detail, and both contain the subscription.
- A non-member gets 404 on the list and on the detail.
- An owner's `DELETE` returns 405, and the subscription still exists.
- A member's `POST`, then a viewer's, each returns 403 with `{"detail": "You do not have permission to perform this action."}` and leaves the counts unchanged. In the same test, an admin's `POST` returns 201.

*Create:*
- An admin creates at 2027-01-31T09:00Z. The response is 201 with `current_period_start` 2027-01-31T09:00:00Z, `current_period_end` 2027-02-28T09:00:00Z, `billing_anchor_day` 31, status `active` and `cancel_at_period_end` false.
- `status: "canceled"`, `billing_anchor_day: 5` and a 2020 `current_period_start` sent by the client are ignored.

*Refusals.* Each returns 400 with the exact body below, and the subscription and invoice counts are unchanged:

| Case | Body |
|---|---|
| Archived customer | `{"customer": ["Customer is archived."]}` |
| Customer of another organization | an error on `customer` |
| Deactivated price | `{"price": ["Price is not active."]}` |
| Active price of an inactive product | `{"price": ["Product is not active."]}` |
| One-off price | `{"price": ["Price is not recurring."]}` |
| Price of another organization | an error on `price` |

*First invoice:*
- Exactly one invoice exists for the subscription: `open`, numbered, with `period_start`/`period_end` equal to the subscription's period and `issued_at == period_start`.
- A viewer's read of it through the invoice API shows `subscription` set to the subscription's id and its `period_start` and `period_end`.
- With an EUR price of 1999 on product "Pro plan" and `payment_terms_days` 14, the invoice has currency EUR, `discount_percent` 0, tax 0 and total 1999. Its one line has quantity 1, `unit_amount` 1999, `tax_rate` 0, `price` set to that price and description `Pro plan (2027-01-31 – 2027-02-28)`. Its `due_at` is `issued_at + 14 days`.
- With `invoicing.services.finalize_invoice` patched to raise `RuntimeError`, the request raises, and the subscription and invoice counts are unchanged.

*Audit:*
- One `subscription.created` row exists, with the admin as actor, `from_state` null and `to_state` `active`.
- One `invoice.finalized` row exists for the first invoice, with the admin as actor.

*Lock order and races:*
- With `CaptureQueriesContext` and `block_statements`, the first statement starts with `UPDATE "tenancy_organization"`. Every `SELECT` on `tenancy_membership`, `customers_customer`, `catalog_price` and `catalog_product` comes after it.
- A hook patched onto `tenancy.hooks.before_transaction` runs at point `"subscriptions.create_subscription"`:
  - If it demotes the admin to `member`, the response is 403. Counts, the `InvoiceSequence` row and the audit count are unchanged, and no `invoice.finalized` row names the admin.
  - If it archives the customer, the response is 400 with `{"customer": ["Customer is archived."]}`, and counts and the sequence are unchanged.
  - If it deactivates the price, the response is 400 with `{"price": ["Price is not active."]}`, and no `subscription.created` row exists.
- With `invoicing.services.bump_sequence` patched to raise `OperationalError("database is locked")`, the response is 409 with `{"detail": "The subscription is being changed by another request. Try again."}`. Counts, the sequence row and the audit count are unchanged.

**Exercise:** `uv run pytest tests/test_subscription_create.py -q`, or `POST /api/orgs/<slug>/subscriptions/` with an admin token.

Interfaces:
- Produces: `subscriptions.messages` constants `CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (values above)
- Produces: `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`)
- Produces: `subscriptions.services.check_subscribable_price(price: Price) -> None`
- Produces: `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`
- Produces: `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`
- Produces: `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- Consumes: Block 2: `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`)
- Consumes: Block 2: `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`

Satisfies: subscription-api ("Subscription endpoints and roles": "Viewer reads subscriptions", "Member and viewer refused writes" (create), "Non-member gets 404", "Delete is not offered"; "Create a subscription": both scenarios; "Create refuses invalid customers and prices": all six scenarios; "Subscription writes are checked against a fresh read and lose races cleanly": "Locked database inside the finalize service on create", "Create takes the write lock before the re-read", "Caller demoted before the create's transaction", "Customer archived before the create's transaction", "Price deactivated before the create's transaction"); subscription-invoicing ("First period invoiced on create": both scenarios; "Subscription invoice content": "Line and totals"); subscription-model ("Subscription link shown on invoice reads", first-invoice half); subscription-audit ("Create audited")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`); block 2 (Subscription model, invoice period link, view-only admin and factory): `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`; block 2 (Subscription model, invoice period link, view-only admin and factory): `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 4. Change a subscription's price with PATCH

This block adds `PATCH /api/orgs/<slug>/subscriptions/<id>/`, which applies only `price`. Every check runs on a fresh read taken after the subscription's write lock.

**Messages.** `subscriptions/messages.py` gains:
- `PRICE_MISMATCH = "New price must have the same currency, interval and interval_count as the current price."`
- `ALREADY_CANCELED = "Subscription is already canceled."`

**`subscriptions/services.py`:**
- `save_fields(subscription, fields)` runs `subscription.save(update_fields=[*fields, "updated_at"])`. It is the write seam that tests patch.
- `change_price` runs these steps:
  1. Call `hooks.before_transaction("subscriptions.change_price", subscription_id=subscription.pk)`, then open `atomic()`.
  2. `locking.lock_row(Subscription, subscription.pk)`.
  3. `recheck_caller(organization_id=subscription.organization_id, user=actor, min_role=Role.ADMIN)`.
  4. Re-read `fresh` with `select_related("price")`.
  5. If `price_id` is `None`, return `fresh`.
  6. Re-read the new price with `select_related("product").filter(pk=price_id, organization_id=...)`. If it is missing, raise `{"price": [INVALID_PK.format(pk=price_id)]}`.
  7. If `price_id == fresh.price_id`, return `fresh`. Nothing is written and no rule is checked.
  8. If `fresh.status == SubscriptionStatus.CANCELED`, raise `Conflict(ALREADY_CANCELED)`.
  9. Call `check_subscribable_price(new)`.
  10. If currency, interval or `interval_count` differs from `fresh.price`, raise `{"price": [PRICE_MISMATCH]}`.
  11. Set `fresh.price = new` and call `save_fields(fresh, ["price"])`.
  12. Call `record_event(org, actor, "subscription.price_changed", fresh, str(old_price_id), str(new.pk), SubscriptionSerializer(fresh).data)`.

**`subscriptions/views.py`:**
- `SubscriptionViewSet` switches to `ReadFormPatchMixin` and adds `PatchUpdateMixin`.
- `write_serializer_classes["partial_update"] = SubscriptionUpdateSerializer`, which has `price = TenantPrimaryKeyRelatedField(queryset=Price.objects.all(), required=False)`.
- `min_roles["partial_update"] = Role.ADMIN`.
- `perform_update` calls `change_price(subscription=serializer.instance, price_id=data["price"].pk if "price" in data else None, actor=request.user)` inside `api_lock_conflict(SUBSCRIPTION_LOCKED)`.

**Tests**, in `tests/test_subscription_price_change.py`:

*Valid changes and no-ops:*
- A valid change returns 200 with the new price. The invoice count and totals are unchanged, and one `subscription.price_changed` row exists with the admin as actor, `from_state` set to the old id and `to_state` to the new id, both as strings.
- Sending the same price returns 200 and writes no row; the audit count is unchanged.
- An `active` subscription's price is deactivated, then PATCHed with that same id. The response is 200; `price_id`, status, `cancel_at_period_end`, the period fields and the audit count are unchanged.
- A canceled subscription PATCHed once with `{}` and once with its current price returns 200 both times, with status `canceled` and nothing changed.
- `status`, `current_period_end`, `cancel_at_period_end` and `customer` sent in a PATCH are not applied (200).
- A compatible change on an `active` subscription with `cancel_at_period_end` true returns 200, and one `price_changed` row is written.

*Refusals:*
- A different currency, a monthly-to-yearly change, and `interval_count` 1 to 3 each return 400 with `{"price": ["New price must have the same currency, interval and interval_count as the current price."]}`. `price_id` and the audit count are unchanged.
- A compatible price of an inactive product returns 400 with `{"price": ["Product is not active."]}`.
- A `beta` price id and an unknown id, each sent to an `active` and to a `canceled` `acme` subscription, return 400 with `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`, never 409. `price_id`, status and the audit count are unchanged.
- A compatible price on a canceled subscription returns 409 with `{"detail": "Subscription is already canceled."}`, and nothing changes.
- Member and viewer PATCHes return 403 with the permission body and leave the price unchanged. In the same test, an admin's PATCH returns 200.

*Lock order and races:*
- With `block_statements`, the first statement starts with `UPDATE "subscriptions_subscription"`.
- With `subscriptions.services.save_fields` patched to raise `OperationalError("database is locked")`, the response is 409 with the subscription-locked body, the price is unchanged and no `price_changed` row exists.
- A hook at `"subscriptions.change_price"` that demotes the admin to `viewer` gives 403. `price_id` and the audit count are unchanged.

**Exercise:** `uv run pytest tests/test_subscription_price_change.py -q`

Interfaces:
- Produces: `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED` (values above)
- Produces: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Produces: `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`
- Produces: route `PATCH /api/orgs/<slug>/subscriptions/<id>/`
- Consumes: Block 3: `subscriptions.services.check_subscribable_price(price: Price) -> None`
- Consumes: Block 3: `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`)
- Consumes: Block 3: `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`

Satisfies: subscription-api ("Change the subscription's price": every scenario except the run half of "Price change on a subscription scheduled to cancel"; "Subscription endpoints and roles": "Member and viewer refused writes" (PATCH); "Subscription writes are checked against a fresh read…": "Locked database on price change", "Caller demoted before a price change or cancel" (price change)); subscription-audit ("Price change audited", "Same price sent writes no row", "Refused price change writes no row")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`); block 2 (Subscription model, invoice period link, view-only admin and factory): `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`; block 2 (Subscription model, invoice period link, view-only admin and factory): `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.messages` constants `CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (values above); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.check_subscribable_price(price: Price) -> None`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 5. Cancel a subscription immediately or at period end

This block adds `POST /api/orgs/<slug>/subscriptions/<id>/cancel/`. It takes an optional boolean `at_period_end`, which defaults to true, and answers 200 with the subscription's read form.

**Message.** `subscriptions/messages.py` gains `ALREADY_SCHEDULED = "Subscription is already scheduled to cancel at period end."`.

**`subscriptions/services.py`** gains `cancel_subscription`. It uses only `subscription.pk` and `subscription.organization_id`, so a stale instance is safe:
1. Call `hooks.before_transaction("subscriptions.cancel_subscription", subscription_id=...)`, then open `atomic()`.
2. `locking.lock_row(Subscription, pk)`.
3. If `require_role` is not `None`, call `recheck_caller(...)`.
4. Re-read `fresh`.
5. If `fresh` is canceled, raise `Conflict(ALREADY_CANCELED)`.
6. If `at_period_end` is true and `fresh.cancel_at_period_end` is already true, raise `Conflict(ALREADY_SCHEDULED)`.
7. With `at_period_end` true: set `cancel_at_period_end=True`, call `save_fields(fresh, ["cancel_at_period_end"])`, and record `"subscription.cancel_scheduled"` from `SubscriptionStatus.ACTIVE` to `SubscriptionStatus.ACTIVE`.
8. With `at_period_end` false: set `status=SubscriptionStatus.CANCELED`, call `save_fields(fresh, ["status"])`, and record `"subscription.canceled"` from `SubscriptionStatus.ACTIVE` to `SubscriptionStatus.CANCELED`.

Both events use `data=SubscriptionSerializer(fresh).data`. The service never writes the period fields and never touches invoices.

**`subscriptions/views.py`:**
- `CancelSerializer` has `at_period_end = serializers.BooleanField(required=False, default=True)`.
- `@action(detail=True, methods=["post"]) def cancel` validates the body, calls `get_object()`, then calls the service with `require_role=Role.ADMIN` inside `api_lock_conflict(SUBSCRIPTION_LOCKED)`.
- `min_roles["cancel"] = Role.ADMIN`.

**Race scenario.** `tests/concurrent_scenarios/subscriptions.py` adds `concurrent_immediate_cancels() -> dict`. Two threads meet on `threading.Barrier(2)`, and each POSTs `cancel/` with `{"at_period_end": false}`. The scenario returns `{"statuses": [...], "bodies": [...], "final_status": str, "canceled_rows": int}`.

**Tests**, in `tests/test_subscription_cancel.py`:

*Successful cancels:*
- An empty body returns 200 with `cancel_at_period_end` true and status `active`. One `cancel_scheduled` row exists with the owner as actor, from `active` to `active`, and its `data["cancel_at_period_end"]` is true.
- `{"at_period_end": false}` returns 200 with status `canceled`. The current invoice, made by an API create, keeps its status, total and amounts. One `subscription.canceled` row exists with the owner as actor.
- `{"at_period_end": false}` on a scheduled subscription returns 200 with `canceled` and writes one `canceled` row.

*Refusals:*
- On a canceled subscription, both an empty body and `false` return 409 with `{"detail": "Subscription is already canceled."}`, and the audit count is unchanged.
- A repeated empty-body cancel returns 409 with `{"detail": "Subscription is already scheduled to cancel at period end."}`, and exactly one `cancel_scheduled` row exists.
- `{"at_period_end": "soon"}` returns 400 with an error on `at_period_end`, and nothing changes.
- Member and viewer cancels return 403 with the permission body and change nothing. In the same test, an admin's cancel returns 200.

*Races:*
- With `subscriptions.services.save_fields` patched to raise `OperationalError("database is locked")`, the response is 409 with the subscription-locked body. Status, `cancel_at_period_end` and the period fields are unchanged, and no `canceled` row exists.
- A hook at `"subscriptions.cancel_subscription"` that demotes the admin to `viewer` gives 403, with nothing changed.
- A hook that deletes the admin's membership gives 404 with `{"detail": "Not found."}`. The subscription stays `active` with `cancel_at_period_end` false, and no `cancel_scheduled` row exists.
- `run_scenario("subscriptions.concurrent_immediate_cancels", tmp_path)` returns one 200 and one 409. The 409 body is `{"detail": "Subscription is already canceled."}` or the subscription-locked body, and neither response is 500. The final status is `canceled`, and `canceled_rows == 1`.

**Exercise:** `uv run pytest tests/test_subscription_cancel.py -q`

Interfaces:
- Produces: `subscriptions.messages.ALREADY_SCHEDULED` (value above)
- Produces: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`
- Produces: route `POST /api/orgs/<slug>/subscriptions/<id>/cancel/`
- Produces: `tests.concurrent_scenarios.subscriptions.concurrent_immediate_cancels() -> dict`
- Consumes: Block 4: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 3: `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`)
- Consumes: Block 3: `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`

Satisfies: subscription-api ("Cancel a subscription": all six scenarios; "Subscription endpoints and roles": "Member and viewer refused writes" (cancel); "Subscription writes are checked against a fresh read…": "Locked database on cancel", "Caller demoted before a price change or cancel" (cancel), "Caller removed before a cancel", "Two immediate cancels at the same time"); subscription-audit ("Scheduled cancel audited", "Immediate cancel audited")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`); block 2 (Subscription model, invoice period link, view-only admin and factory): `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`; block 2 (Subscription model, invoice period link, view-only admin and factory): `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.messages` constants `CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (values above); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.check_subscribable_price(price: Price) -> None`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`; block 4 (Change a subscription's price with PATCH): `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED` (values above); block 4 (Change a subscription's price with PATCH): `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`; block 4 (Change a subscription's price with PATCH): `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`; block 4 (Change a subscription's price with PATCH): route `PATCH /api/orgs/<slug>/subscriptions/<id>/`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 6. `run_billing`: renew due subscriptions one guarded period at a time

This block adds `manage.py run_billing [--now <ISO datetime>]`. Each due period is billed or canceled in its own transaction, which takes the subscription's write lock and then works from a fresh read. The run catches up missed periods and prints one summary line. Uniqueness conflicts and locked-database errors are not handled yet: they end the run, and Block 7 turns them into skips.

**Messages.** `subscriptions/messages.py` gains the run's operator-facing format strings. `billing.py` imports them and calls `.format()`; it has no inline message literals:
- `NOT_BILLED = "run_billing: subscription {id} not billed: {reason}"`
- `REASON_BAD_INTERVAL = "price {price_id} is not a recurring price with a valid interval"`
- `REASON_OTHER_ORG = "price or customer belongs to another organization"`
- `REASON_ANCHOR_RANGE = "billing_anchor_day {day} is out of range"`
- `REASON_PERIOD_MISMATCH = "current_period_end {end} does not match the period rules"`

**`subscriptions/billing.py` types:**
- `OutcomeKind(enum.Enum)` has `BILLED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE` and `REFUSED`.
- `PeriodOutcome` is a `@dataclass(frozen=True)` with fields `kind: OutcomeKind`, `current_period_end: datetime | None = None` and `reason: str | None = None`.
- `Summary` is a `@dataclass` with `billed_ids: set[int] = field(default_factory=set)`, `invoices_created: int = 0`, `canceled: int = 0` and `skipped: int = 0`.
- `Summary.line()` returns `f"run_billing: subscriptions_billed={len(self.billed_ids)} invoices_created={self.invoices_created} subscriptions_canceled={self.canceled} periods_skipped={self.skipped}"`.

**`refusal_reason(subscription)`** returns `None` or the first reason that applies:

| Check | Reason |
|---|---|
| The price is not recurring with an `interval` in `("month", "year")` and `interval_count >= 1` | `REASON_BAD_INTERVAL.format(price_id=price_id)` |
| The price or customer is in another organization | `REASON_OTHER_ORG` |
| The anchor day is outside 1–31 | `REASON_ANCHOR_RANGE.format(day=n)` |
| `current_period_end != period_end(current_period_start, …)` | `REASON_PERIOD_MISMATCH.format(end=end.isoformat())` |

**`bill_next_period`** runs in one `transaction.atomic()`:
1. `locking.lock_row(Subscription, subscription_id)`.
2. Re-read with `Subscription.objects.select_related("organization", "customer", "price__product").get(pk=...)`. It does not use `select_for_update`.
3. If the subscription is not active, return `NOT_ACTIVE`.
4. If `current_period_start >= expected_start`, return `SKIPPED_ALREADY_BILLED` with the fresh `current_period_end`.
5. If `current_period_end > now`, return `NOT_DUE`.
6. If `cancel_at_period_end` is set: set status `SubscriptionStatus.CANCELED`, call `save_fields(fresh, ["status"])`, record `subscription.canceled` with actor `None` from `SubscriptionStatus.ACTIVE` to `SubscriptionStatus.CANCELED`, and return `CANCELED`.
7. If `refusal_reason` gives a reason, return `REFUSED` with it.
8. Otherwise, bill the period:
   - `start = fresh.current_period_end` and `end = period_end(start, …)`.
   - `services.build_period_invoice(subscription=fresh, price=fresh.price, period_start=start, period_end=end)`, then `invoicing_services.finalize_invoice(inv, actor=None, issued_at=start)`.
   - Advance both period fields with `save_fields(fresh, ["current_period_start", "current_period_end"])`.
   - Record `subscription.renewed` with actor `None`, `from_state=old_start.isoformat()` and `to_state=start.isoformat()`.
   - Return `BILLED` with the new end.

Any other exception propagates. It rolls back only the current period and ends the run.

**`run`:**
- It lists `Subscription.objects.filter(status=SubscriptionStatus.ACTIVE, current_period_end__lte=now).order_by("id").values_list("id", "current_period_end")`.
- For each subscription, it sets `expected` to the listed end and loops. Each pass calls `hooks.before_transaction("subscriptions.billing_period", subscription_id=sid)`, then `bill_next_period`, and handles the outcome:
  - `BILLED`: add 1 to `invoices_created`, add the id to `billed_ids`, set `expected` to the new end, and continue.
  - `SKIPPED_ALREADY_BILLED`: add 1 to `skipped`, set `expected` to the re-read end, and continue.
  - `CANCELED`: add 1 to `canceled` and stop.
  - `REFUSED`: write `messages.NOT_BILLED.format(id=sid, reason=outcome.reason) + "\n"` to stderr and stop.
  - `NOT_ACTIVE` or `NOT_DUE`: stop.

**Command.** The package `subscriptions/management/__init__.py`, `commands/__init__.py` and `commands/run_billing.py` holds `Command(BaseCommand)`:
- It parses `--now` with `django.utils.dateparse.parse_datetime`.
- A naive value goes through `timezone.make_aware(value, UTC)`, and any aware value is converted with `.astimezone(UTC)`.
- `None` or a `ValueError` raises `CommandError(f"Invalid --now value: {raw}")`.
- Without `--now`, it uses `timezone.now()`.
- It calls `billing.run(now=now, stdout=self.stdout, stderr=self.stderr)`, then writes `summary.line()` with `self.stdout.write`.

**Comparison helper.** `tests/billing_support.py` adds:
- `Fixture(NamedTuple)` with `subscriptions: dict[str, Subscription]` and `prices: dict[str, Price]`.
- `invoice_snapshot(fixture, fields)` returns `(label, *values)` tuples for every invoice of the fixture's subscriptions. It supports the invoice columns plus `"line_price"` (the price label) and `"line_unit_amount"`.
- `subscription_snapshot(fixture)` returns `(label, status, current_period_start, current_period_end)` tuples.
- `reference_snapshot(build, now, fields, *, before_run=None)` works inside `transaction.atomic()`:
  1. It builds the fixture and calls `before_run` if given.
  2. It runs `call_command("run_billing", "--now", now, stdout=StringIO())` and snapshots the result.
  3. It raises a private `_Rollback` that it catches itself, so nothing persists.

  Tests take the reference first, then build the scenario fixture.

**Tests**, in `tests/test_run_billing.py`:

*Command entry:*
- `call_command("run_billing", "--now", "2027-03-01T00:00:00Z")` runs.
- `--now 2027-03-01T00:00:00` bills the same periods as the `Z` form.
- `--now yesterday` raises `CommandError("Invalid --now value: yesterday")`, and the invoice count is unchanged.

*Renewals:*
- A monthly subscription whose period ends 2027-02-15T00:00Z, billed at `--now 2027-04-20T00:00:00Z`, gets exactly three invoices: `period_start` 2027-02-15, 03-15 and 04-15, each with `issued_at == period_start`. Its period is now 2027-04-15 to 2027-05-15.
- One subscription billed once, three periods late, matches an identical one billed by three on-time runs. Both have the same `period_start`, `period_end`, `issued_at`, `due_at`, line description and totals.
- A subscription that is not yet due, and a canceled one with a past end, get no invoice.
- A due subscription with an archived customer is billed: `subscriptions_billed=1` and `periods_skipped=0`.
- A due subscription whose price and product are both deactivated is billed with a line linked to that price and its `unit_amount`.

*Refusals:*
- Of two due subscriptions, the first has its `price` set through the ORM to a one-off price. The run completes. The first gets no invoice and no audit row and keeps its period. stderr has exactly one line starting `run_billing: subscription <first id> not billed:`. The summary has `subscriptions_billed=1` and `periods_skipped=0`.
- An anchor-15 subscription whose `current_period_end` is set through the ORM to the 20th gets one `not billed:` line and no invoice.
- A superuser posts the `Price` admin change form (`type` `one_off`, `interval` `year`, `interval_count` 3, `currency` `EUR`, `unit_amount` 1200) and the `Customer` change form with another organization. A fresh read shows both unchanged. The run then bills one invoice of total 1000 in USD with a line of `unit_amount` 1000 linked to that price, and prints no `not billed:` line.

*Cancels:*
- A subscription canceled through the API with `at_period_end` true is set to `canceled` by the run. Its invoice count is unchanged, the summary has `subscriptions_canceled=1`, and one `subscription.canceled` row with a null actor goes from `active` to `canceled`.
- A subscription with a PATCHed price and `cancel_at_period_end` true is canceled by the run with no invoice.

*Earlier blocks' guarantees under a run:*
- After the Block 2 client-sent-link requests (API and admin), a run past S's end bills S's next period and reports `periods_skipped=0`.
- A stale in-memory instance is cancelled through `cancel_subscription(subscription=stale, at_period_end=False, actor=None, require_role=None)` after a run has advanced it. It reads `canceled` with the period fields the run wrote.

*Audit and time zones:*
- A two-period run writes two `subscription.renewed` rows with a null actor, `from_state`/`to_state` set to the ISO starts, and two `invoice.finalized` rows with a null actor.
- After a create and a renew, every subscription and invoice datetime has `utcoffset() == timedelta(0)`, `settings.TIME_ZONE == "UTC"` and `settings.USE_TZ is True`.

*Lock order and fresh reads:*
- With `CaptureQueriesContext` and `block_statements`, the first statement starts with `UPDATE "subscriptions_subscription"`, and every `SELECT` of `subscriptions_subscription` follows it.
- A hook at `"subscriptions.billing_period"` cancels the subscription with `at_period_end` false. The result is no invoice, no `renewed` row, exactly one `canceled` row, `subscriptions_billed=0` and `periods_skipped=0`.
- A hook at that point calls `billing.bill_next_period` once itself. The result is `periods_skipped=1`, exactly one invoice and one `renewed` row for the period, and one advance.

*Failures:*
- With `finalize_invoice` patched to raise on the second period, the first period's invoice, its `invoice.finalized` row, its `renewed` row and the advance are committed. The second period has none of them.
- With `finalize_invoice` patched to raise `InvoiceStateConflict("Cannot finalize an invoice with status 'open'.")`, the run raises it, the period has nothing, and the subscription's period is unchanged.

*Summary:* a run that bills one subscription twice and another once, cancels one at period end, and has one hook-billed skip prints exactly one line, `run_billing: subscriptions_billed=2 invoices_created=3 subscriptions_canceled=1 periods_skipped=1`.

**Stop and resume tests**, in `tests/test_billing_stop_and_resume.py`, each compared against `reference_snapshot`:
- `test_S1_killed_run_resumes`: a hook raises a private exception at the second of three subscriptions. A rerun at the same `--now` bills only the other two. The `(label, period_start, issued_at, total)` set equals the reference.
- `test_S2_error_inside_period_leaves_nothing`: `finalize_invoice` raises once. The period has no invoice, no `invoice.finalized` row, no `renewed` row and no advance. After a rerun, `(label, period_start, period_end, issued_at, due_at, total)` equals the reference.
- `test_S3_second_run_does_nothing`: the second run prints `subscriptions_billed=0 invoices_created=0`, and the invoice count is unchanged. The invoice snapshot plus `subscription_snapshot` equal the reference.
- `test_S5_price_change_applies_forward_only`: the first invoice is 1000. The price is PATCHed to a compatible 1500, then there is one run at the end of each of two periods. The first invoice keeps its total and line; both new invoices are 1500 and linked to the new price. `(…, total, line_price, line_unit_amount)` equals the reference.

**Exercise:** `uv run python manage.py run_billing --now 2027-04-20T00:00:00Z`, or `uv run pytest tests/test_run_billing.py tests/test_billing_stop_and_resume.py -q`

Interfaces:
- Produces: `subscriptions.billing.OutcomeKind(enum.Enum)` members `BILLED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE`, `REFUSED`
- Produces: `subscriptions.billing.PeriodOutcome(kind: OutcomeKind, current_period_end: datetime | None = None, reason: str | None = None)` (frozen dataclass)
- Produces: `subscriptions.billing.Summary(billed_ids: set[int], invoices_created: int, canceled: int, skipped: int)` with `line() -> str`
- Produces: `subscriptions.billing.refusal_reason(subscription: Subscription) -> str | None`
- Produces: `subscriptions.billing.bill_next_period(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`
- Produces: `subscriptions.billing.run(*, now: datetime, stdout, stderr) -> Summary`
- Produces: management command `run_billing [--now <ISO datetime>]`
- Produces: `subscriptions.messages.NOT_BILLED`, `REASON_BAD_INTERVAL`, `REASON_OTHER_ORG`, `REASON_ANCHOR_RANGE`, `REASON_PERIOD_MISMATCH` (values above)
- Produces: `tests.billing_support.Fixture(subscriptions: dict[str, Subscription], prices: dict[str, Price])`, `invoice_snapshot(fixture: Fixture, fields: tuple[str, ...]) -> set[tuple]`, `subscription_snapshot(fixture: Fixture) -> set[tuple]`, `reference_snapshot(build: Callable[[], Fixture], now: str, fields: tuple[str, ...], *, before_run: Callable[[Fixture], None] | None = None) -> set[tuple]`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`
- Consumes: Block 3: `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`
- Consumes: Block 4: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 4: `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`
- Consumes: Block 5: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`

Satisfies: billing-run ("run_billing command entry point": all three scenarios; "Renew due subscriptions": all nine scenarios; "Cancel at period end during the run"; "One transaction per subscription period": "Write lock is taken before the re-read", "Subscription canceled after the run listed it", "Period billed by another writer after the run listed it", "Earlier periods survive a later failure", "Transition refusal from the finalize service ends the run"; "Summary line": "Summary counts"); billing-stop-and-resume ("S1 – killed run resumes", "S2 – error inside a period leaves nothing", "S3 – second run does nothing", "S5 – price change applies forward only"); subscription-periods ("Subscription datetimes are timezone-aware UTC": both scenarios); subscription-api ("Price change on a subscription scheduled to cancel" (run half), "Cancel does not overwrite an advanced period"); subscription-model ("Client-sent subscription link ignored" and "Subscription link read-only in Django admin" (run_billing tails)); subscription-audit ("Renewal audited with null actor", "Period-end cancel audited by the command")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`); block 2 (Subscription model, invoice period link, view-only admin and factory): `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`; block 2 (Subscription model, invoice period link, view-only admin and factory): `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.messages` constants `CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (values above); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.check_subscribable_price(price: Price) -> None`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`; block 4 (Change a subscription's price with PATCH): `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED` (values above); block 4 (Change a subscription's price with PATCH): `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`; block 4 (Change a subscription's price with PATCH): `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`; block 4 (Change a subscription's price with PATCH): route `PATCH /api/orgs/<slug>/subscriptions/<id>/`; block 5 (Cancel a subscription immediately or at period end): `subscriptions.messages.ALREADY_SCHEDULED` (value above); block 5 (Cancel a subscription immediately or at period end): `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`; block 5 (Cancel a subscription immediately or at period end): route `POST /api/orgs/<slug>/subscriptions/<id>/cancel/`; block 5 (Cancel a subscription immediately or at period end): `tests.concurrent_scenarios.subscriptions.concurrent_immediate_cancels() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 7. Skipped periods: locked database and uniqueness conflicts

`run_billing` now treats two failures as skipped periods instead of ending the run: a locked database, and an invoice that already exists for the period. In both cases the run moves on safely.

**Messages.** `subscriptions/messages.py` gains `REASON_INVOICE_UNUSABLE = "invoice {invoice_id} for period {period_start} cannot be used"`.

**`subscriptions/billing.py`:**
- `OutcomeKind` gains `ADVANCED`.
- `accepted_period_invoice(invoice, subscription)` is true when the invoice's organization and customer match the subscription, its currency equals `subscription.price.currency`, and `invoice.status in (InvoiceStatus.OPEN, InvoiceStatus.PAID, InvoiceStatus.UNCOLLECTIBLE)` (`invoicing.models.InvoiceStatus`).
- `resolve_conflict` runs in a new `atomic()`. It calls `locking.lock_row(Subscription, subscription_id)`, re-reads the subscription with `select_related` as in `bill_next_period`, then applies the first case that matches:

  | Fresh state | Result |
  |---|---|
  | Subscription is canceled | `NOT_ACTIVE` |
  | `current_period_start >= period_start` | `ADVANCED` with the fresh end |
  | `cancel_at_period_end` is set | Set `SubscriptionStatus.CANCELED` with `save_fields(fresh, ["status"])`, record `subscription.canceled` with actor `None`, return `CANCELED` |
  | `refusal_reason` gives a reason | `REFUSED` with that reason |
  | The invoice found by `Invoice.objects.filter(subscription_id=subscription_id, period_start=period_start).first()` is not accepted | `REFUSED` with reason `REASON_INVOICE_UNUSABLE.format(invoice_id=inv.pk, period_start=period_start.isoformat())` |
  | Otherwise | Advance to `[period_start, period_end(period_start, …))` with `save_fields`, record `subscription.renewed` with actor `None` from the old start to `period_start.isoformat()`, and return `ADVANCED` with the new end |

**Changes to `run`.** Both `bill_next_period` and `resolve_conflict` are wrapped:
- **`OperationalError`:** if `locking.is_database_locked(e)` is false, re-raise. Otherwise, add 1 to `skipped` unless the conflict for this period was already counted, then stop with this subscription.
- **`IntegrityError` from `bill_next_period`:**
  1. If `Invoice.objects.filter(subscription_id=sid, period_start=expected).exists()` is false, re-raise.
  2. Otherwise, add 1 to `skipped` and call `hooks.before_transaction("subscriptions.billing_conflict", subscription_id=sid)`.
  3. Call `resolve_conflict(subscription_id=sid, period_start=expected, now=now)`.
- **`ADVANCED`:** set `expected` to the outcome's end, count nothing, and continue.
- `CANCELED`, `REFUSED`, `NOT_ACTIVE` and `NOT_DUE` are handled as in Block 6.

**Tests**, in `tests/test_run_billing_skips.py`:

*Locked database:*
- `invoicing.builders.build_invoice` is patched to raise `OperationalError("database is locked")` once, for the first of two due subscriptions. The run completes with `periods_skipped=1`. The first subscription has no invoice and keeps its period; the second is billed. A rerun at the same `--now` bills the first and reports `periods_skipped=0`.
- The same holds with `invoicing.services.bump_sequence` patched to raise once. The first subscription also has no `invoice.finalized` row and no `renewed` row.

*Period already invoiced elsewhere:*
- S is two periods behind, and an `open` invoice of S's organization, customer and currency for S's next period is inserted with `make_invoice(..., subscription=S, period_start=P, period_end=…, status="open", number="INV-000900")`. The run reports `periods_skipped=1`. The period keeps that one invoice with its number and total. S advances past it, S's second period gets one new invoice, and other due subscriptions are billed.
- A later run, one period on, bills exactly one new invoice and reports `periods_skipped=0`.
- Four one-period-behind subscriptions each get one unusable inserted invoice: a draft, a void invoice, an `open` invoice of another customer, and an `open` invoice in another currency. The run completes with `periods_skipped=4`. Each subscription keeps its period, with no new invoice and no `renewed` row. Each inserted invoice keeps its status, number and total. stderr has one `run_billing: subscription <id> not billed: invoice` line per subscription.

*Changes between the conflict and the re-read* (a hook at `"subscriptions.billing_conflict"`):
- The hook cancels S with `at_period_end` false. The result is `periods_skipped=1`; S is `canceled` with its period unchanged, and no `renewed` row exists.
- The hook cancels S with `at_period_end` true. The result is `periods_skipped=1` and `subscriptions_canceled=1`. S is `canceled` with its period unchanged, there is one `subscription.canceled` row with a null actor, and no `renewed` row exists.

**Stop and resume tests**, in `tests/test_billing_stop_and_resume.py`:
- `test_S4_overlapping_run_skips_invoiced_period`: with an inserted `open` invoice for the period, the run reports `periods_skipped=1`. The pair has exactly the inserted invoice, and the remaining `(label, period_start, issued_at, total)` set equals the reference minus that pair, including the skipped subscription's later periods.
- `test_S4_overlapping_run_skips_locked_period`: with `build_invoice` locked once, the first run reports `periods_skipped=1` and makes no invoice for that period. After a rerun without the patch, each pair has exactly one invoice, and the set equals the reference.

**Exercise:** `uv run pytest tests/test_run_billing_skips.py tests/test_billing_stop_and_resume.py -q`

Interfaces:
- Produces: `subscriptions.billing.OutcomeKind.ADVANCED`
- Produces: `subscriptions.messages.REASON_INVOICE_UNUSABLE` (value above)
- Produces: `subscriptions.billing.accepted_period_invoice(invoice: Invoice, subscription: Subscription) -> bool`
- Produces: `subscriptions.billing.resolve_conflict(*, subscription_id: int, period_start: datetime, now: datetime) -> PeriodOutcome`
- Consumes: Block 6: `subscriptions.billing.bill_next_period(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`
- Consumes: Block 6: `subscriptions.billing.run(*, now: datetime, stdout, stderr) -> Summary`
- Consumes: Block 6: `subscriptions.billing.refusal_reason(subscription: Subscription) -> str | None`
- Consumes: Block 6: `subscriptions.billing.PeriodOutcome(kind: OutcomeKind, current_period_end: datetime | None = None, reason: str | None = None)` (frozen dataclass)
- Consumes: Block 6: `tests.billing_support.reference_snapshot(build: Callable[[], Fixture], now: str, fields: tuple[str, ...], *, before_run: Callable[[Fixture], None] | None = None) -> set[tuple]`
- Consumes: Block 5: `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`
- Consumes: Block 4: `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`
- Consumes: Block 1: `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`

Satisfies: billing-run ("One transaction per subscription period": "Locked database skips the period", "Locked database inside the finalize service skips the period"; "Uniqueness conflict counted as skipped": "Period already invoiced elsewhere", "Later runs are not stuck", "Unusable existing invoice is not taken", "Subscription canceled between the conflict and the re-read", "Cancel scheduled between the conflict and the re-read"); billing-stop-and-resume ("S4 – overlapping runs bill once": "Losing run skips an invoiced period", "Losing run skips a locked period and a rerun bills it")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.apps.SubscriptionsConfig` (`name = "subscriptions"`); block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.months_for(interval: str, interval_count: int) -> int`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.boundary(start: datetime, months: int, anchor_day: int) -> datetime`; block 1 (Subscriptions app and calendar-month period arithmetic): `subscriptions.periods.period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int) -> datetime`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.SubscriptionStatus(models.TextChoices)`: `ACTIVE = "active"`, `CANCELED = "canceled"`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.models.Subscription` (fields `organization`, `customer`, `price`, `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`, `created_at`, `updated_at`); block 2 (Subscription model, invoice period link, view-only admin and factory): `invoicing.models.Invoice.subscription = ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=PROTECT, related_name="invoices")` with `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`; block 2 (Subscription model, invoice period link, view-only admin and factory): `subscriptions.admin.SubscriptionAdmin(ViewOnlyAdmin)`; block 2 (Subscription model, invoice period link, view-only admin and factory): `tests.factories.make_subscription(organization, customer, price, **kw) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.messages` constants `CUSTOMER_ARCHIVED`, `PRICE_INACTIVE`, `PRODUCT_INACTIVE`, `PRICE_NOT_RECURRING`, `INVALID_PK`, `SUBSCRIPTION_LOCKED` (values above); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.serializers.SubscriptionSerializer` (read form, fields `("id", "organization", "customer", "price", "status", "current_period_start", "current_period_end", "cancel_at_period_end", "billing_anchor_day", "created_at", "updated_at")`); block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.check_subscribable_price(price: Price) -> None`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.build_period_invoice(*, subscription: Subscription, price: Price, period_start: datetime, period_end: datetime) -> Invoice`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.services.create_subscription(*, organization: Organization, customer_id: int, price_id: int, actor) -> Subscription`; block 3 (Subscription list, retrieve and create with a finalized first invoice): `subscriptions.views.SubscriptionViewSet`, routes `GET`/`POST /api/orgs/<slug>/subscriptions/` and `GET /api/orgs/<slug>/subscriptions/<id>/`; block 4 (Change a subscription's price with PATCH): `subscriptions.messages.PRICE_MISMATCH`, `subscriptions.messages.ALREADY_CANCELED` (values above); block 4 (Change a subscription's price with PATCH): `subscriptions.services.save_fields(subscription: Subscription, fields: list[str]) -> None`; block 4 (Change a subscription's price with PATCH): `subscriptions.services.change_price(*, subscription: Subscription, price_id: int | None, actor) -> Subscription`; block 4 (Change a subscription's price with PATCH): route `PATCH /api/orgs/<slug>/subscriptions/<id>/`; block 5 (Cancel a subscription immediately or at period end): `subscriptions.messages.ALREADY_SCHEDULED` (value above); block 5 (Cancel a subscription immediately or at period end): `subscriptions.services.cancel_subscription(*, subscription: Subscription, at_period_end: bool, actor, require_role: str | None = "admin") -> Subscription`; block 5 (Cancel a subscription immediately or at period end): route `POST /api/orgs/<slug>/subscriptions/<id>/cancel/`; block 5 (Cancel a subscription immediately or at period end): `tests.concurrent_scenarios.subscriptions.concurrent_immediate_cancels() -> dict`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.OutcomeKind(enum.Enum)` members `BILLED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE`, `REFUSED`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.PeriodOutcome(kind: OutcomeKind, current_period_end: datetime | None = None, reason: str | None = None)` (frozen dataclass); block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.Summary(billed_ids: set[int], invoices_created: int, canceled: int, skipped: int)` with `line() -> str`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.refusal_reason(subscription: Subscription) -> str | None`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.bill_next_period(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.billing.run(*, now: datetime, stdout, stderr) -> Summary`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): management command `run_billing [--now <ISO datetime>]`; block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `subscriptions.messages.NOT_BILLED`, `REASON_BAD_INTERVAL`, `REASON_OTHER_ORG`, `REASON_ANCHOR_RANGE`, `REASON_PERIOD_MISMATCH` (values above); block 6 (`run_billing`: renew due subscriptions one guarded period at a time): `tests.billing_support.Fixture(subscriptions: dict[str, Subscription], prices: dict[str, Price])`, `invoice_snapshot(fixture: Fixture, fields: tuple[str, ...]) -> set[tuple]`, `subscription_snapshot(fixture: Fixture) -> set[tuple]`, `reference_snapshot(build: Callable[[], Fixture], now: str, fields: tuple[str, ...], *, before_run: Callable[[Fixture], None] | None = None) -> set[tuple]`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->