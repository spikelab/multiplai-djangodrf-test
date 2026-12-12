## 1. Draft invoices: create, read, PATCH and DELETE under the tenant router

This block delivers the walking skeleton.

**Wiring and models**
- Create the `invoicing` app (`apps.py`, `models.py`, `messages.py`, `builders.py`, `serializers.py`, `services.py`, `views.py`, `migrations/`).
- Append `"invoicing"` to `INSTALLED_APPS` after `"audit"` in `config/settings.py`.
- Register it in `config/urls.py` with `tenant_router.register("invoices", InvoiceViewSet, basename="invoices")`.
- `Invoice` has the fields `organization` (FK `tenancy.Organization`, PROTECT), `customer` (FK `customers.Customer`, PROTECT) and `currency` (`CharField(3)`).
- It also has `discount_percent` (`DecimalField(max_digits=5, decimal_places=2, default=0)`), `number` (`CharField(max_length=20, null=True, blank=True)  # noqa: DJ001`) and `status` (`InvoiceStatus`, default `draft`).
- `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited` and `amount_refunded` are all `PositiveBigIntegerField(default=0)`.
- `issued_at`, `due_at`, `period_start` and `period_end` are nullable with `blank=True`. `created_at` uses `auto_now_add` and `updated_at` uses `auto_now`.
- `Invoice` has `UniqueConstraint(fields=["organization", "number"], name="invoice_number_unique_per_org")` and `CheckConstraint(condition=Q(discount_percent__gte=0, discount_percent__lte=100), name="invoice_discount_percent_0_100")`.
- `Invoice.amount_due` is a property: `total - amount_paid - amount_credited`.
- `LineItem` is created in this block so every invoice read can show `lines`. Its fields:
  - `invoice`: FK, CASCADE, `related_name="lines"`
  - `description`: `CharField(max_length=500)`
  - `quantity`: `PositiveIntegerField` with check `quantity_gte_1`
  - `unit_amount`: `PositiveBigIntegerField`
  - `price`: FK `catalog.Price`, PROTECT, null, blank
  - `tax_rate`: `DecimalField(5, 2, default=0)` with check `line_tax_rate_0_100`
  - stored `subtotal`, `discount`, `tax` and `total` (`PositiveBigIntegerField(default=0)`)
  - `Meta.ordering = ("id",)`
- Every model defines `__str__`. This block adds no admin registration; Block 8 registers all six models.

**API**
- `InvoiceViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, DestroyModelMixin, PatchUpdateMixin, TenantGenericViewSet)` sets `min_roles = {"create": "member", "partial_update": "member", "destroy": "member"}`.
- `get_queryset()` returns `Invoice.objects.filter(organization=self.organization).order_by("-id")`. There is no `prefetch_related` yet; Block 9 adds it.
- The viewset does not define `update`. `PUT` is therefore 405 for member, admin and owner, and 403 for a viewer.
- `create` and `partial_update` validate with the write serializers and respond with `InvoiceReadSerializer`. `create` responds 201.
- `create`, `perform_update` and `perform_destroy` each call their service (`create_invoice`, `update_draft`, `delete_draft`) inside `locking.api_lock_conflict(INVOICE_LOCKED)`, so a locked database is a 409, never a 500.
- `InvoiceCreateSerializer` has these fields:
  - `customer`: `TenantPrimaryKeyRelatedField(queryset=Customer.objects.all())`
  - `currency`: `CurrencyField()`, with no `max_length`, so `"EURO"` gets the currency message
  - `discount_percent`: `DecimalField(max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("100"), required=False)`
- `InvoiceUpdateSerializer` lists only `customer` and `discount_percent`. Every other key sent, including `currency`, `lines` and server-set fields, is ignored without an error.
- `InvoiceReadSerializer.Meta.fields` is the tuple `("id", "organization", "customer", "currency", "discount_percent", "number", "status", "subtotal", "discount", "tax", "total", "amount_paid", "amount_credited", "amount_refunded", "amount_due", "issued_at", "due_at", "period_start", "period_end", "created_at", "updated_at", "lines")`.
  - `lines = LineItemReadSerializer(many=True, read_only=True)`.
  - `amount_due = IntegerField(read_only=True)`.
  - Every field is read-only.
- `LineItemReadSerializer.Meta.fields` is `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`.

**Services** (`invoicing.services`)
- Every service re-checks the caller with `min_role=Role.MEMBER`.
- Every status comparison and assignment in `invoicing/` and `payments/` uses `InvoiceStatus` members (`InvoiceStatus.DRAFT`, `InvoiceStatus.OPEN`, `InvoiceStatus.PAID`, …), never bare status strings. Audit `from_state` and `to_state` keep the same values.
- `lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice` is the one invoicing-internal helper for the shared lock → recheck → re-read sequence. It must be called inside the caller's `transaction.atomic()`. It runs `locking.lock_row(Invoice, invoice_id)`. Then, when `min_role` is not None, it runs `recheck_caller(organization_id=organization_id, user=actor, min_role=min_role)`. Then it runs `Invoice.objects.select_for_update().filter(pk=invoice_id).first()` and raises `not_found` when that returns None. `not_found` is `NotFound()` for an invoice or line named in the URL, or a field-keyed `ValidationError({"<field>": [INVALID_PK.format(pk=...)]})` for a record named in the body. Every service that locks an invoice row calls it instead of repeating the sequence: `update_draft`, `delete_draft` and the services of Blocks 2–7. Only `create_invoice`, which locks the customer row, does not.
- `create_invoice` takes the write lock on the customer row (`locking.lock_row(Customer, customer.pk)`) after hook point `"invoicing.create_invoice"`. It then:
  1. calls `recheck_caller`;
  2. re-reads the customer with `Customer.objects.select_for_update().filter(pk=..., organization_id=...)`. If it is missing: `ValidationError({"customer": [INVALID_PK.format(pk=...)]})`;
  3. if `archived_at` is set: `ValidationError({"customer": [CUSTOMER_ARCHIVED]})`;
  4. builds the draft with `build_invoice`.
- `update_draft` and `delete_draft` (hook points `"invoicing.update_draft"` and `"invoicing.delete_draft"`) lock `Invoice` by pk through `lock_invoice(invoice.pk, not_found=NotFound(), actor=actor, organization_id=invoice.organization_id, min_role=Role.MEMBER)`. Inside it they:
  1. call `recheck_caller`;
  2. re-read the invoice with `select_for_update`. If it is missing: `NotFound()`;
  3. then, if its status is not `InvoiceStatus.DRAFT`: `Conflict(DRAFT_ONLY)`.
- `update_draft` checks the customer only when the `customer` sent differs from the fresh `customer_id`. It then re-reads that customer, giving Invalid pk or archived as above. It saves with `update_fields`.
- `delete_draft` deletes the draft; CASCADE removes its lines.
- No audit row is written for draft operations.

**Constants** (`invoicing/messages.py`)
- `CUSTOMER_ARCHIVED = "Customer is archived."`
- `DRAFT_ONLY = "Only draft invoices can be changed."`
- `INVOICE_LOCKED = "The invoice is being changed by another request. Try again."`
- `INVALID_PK = 'Invalid pk "{pk}" - object does not exist.'` (the field-keyed missing-record error for every invoicing and payments service)

**Factory and layering**
- `tests.factories.make_invoice(organization=None, customer=None, **kw)` defaults `currency="USD"` and `status="draft"`. It builds the customer in the organization when none is given.
- `tests/test_layering.py`:
  - add `"invoicing"` to `PACKAGES`;
  - set `ALLOWED["invoicing"] = {"tenancy", "customers", "catalog", "audit"}`.

**Acceptance** (`tests/test_invoice_drafts.py`)
- **Create:**
  - A member posting `{"customer", "currency": "EUR", "discount_percent": "10"}` gets 201 with `organization` = acme's id, status `draft`, `number`/`issued_at`/`due_at` null and all amounts 0.
  - A missing `currency` gets 400 `{"currency": ["This field is required."]}`.
  - `"eur"` is stored as `EUR`.
  - `"EU1"` and `"EURO"` each get 400 `{"currency": ["Currency must be a 3-letter code."]}`, and no invoice is created.
- **`discount_percent` errors** (each a 400):
  - `"100.01"` gets `{"discount_percent": ["Ensure this value is less than or equal to 100."]}`.
  - `"-1"` gets `{"discount_percent": ["Ensure this value is greater than or equal to 0."]}`.
  - `"10.555"` gets `{"discount_percent": ["Ensure that there are no more than 2 decimal places."]}`.
- **Customer checks:**
  - An archived customer gets 400 `{"customer": ["Customer is archived."]}` on create and on a draft PATCH.
  - A `beta` customer gets 400 Invalid pk on create and on a draft PATCH. The draft's customer is unchanged.
- **Read-only and ignored fields:**
  - `PATCH {"currency": "USD"}` on a `EUR` draft returns 200 with `EUR`, and a fresh read confirms it.
  - Client values for `organization` (beta id), `number`, `status`, `total`, `amount_due` and `issued_at` are ignored, and a fresh database read matches the response.
  - The create, detail and list item each have exactly the 22 keys, with `period_start` and `period_end` null.
- **Draft-only rule:** `PATCH {"discount_percent": "50"}` and `DELETE` on an `open` invoice (built with `make_invoice(status="open")`) each get 409 `{"detail": "Only draft invoices can be changed."}`, and the invoice is unchanged.
- **Delete:** a member's `DELETE` of a draft returns 204, and the draft and its lines are gone.
- **Roles and methods:**
  - `PUT` gets 405 `{"detail": "Method \"PUT\" not allowed."}` for a member and an owner, and 403 for a viewer.
  - A viewer gets 200 on list and detail. A viewer's POST, PATCH and DELETE each get 403 `{"detail": "You do not have permission to perform this action."}` with no change.
  - A `beta`-only owner gets 404 for GET, PATCH and DELETE on an `acme` invoice.
- **PROTECT:** `delete()` on the customer of an invoice raises `django.db.models.ProtectedError`.
- **Write lock first:**
  - Capture with `CaptureQueriesContext` and `block_statements`. Invoice creation's first block statement is an `UPDATE` of the customer row. Draft PATCH's and DELETE's first statement is an `UPDATE` of the invoice row. Every `SELECT` of the invoice, customer or membership comes after that statement.
  - A spy on `QuerySet.select_for_update` records a call on the `Customer` queryset (create) or the `Invoice` queryset (PATCH/DELETE) made while `transaction.get_connection().in_atomic_block` is true.
- **Race and lock conflict:**
  - A hook at `"invoicing.create_invoice"` that archives the customer turns the create into 400 `{"customer": ["Customer is archived."]}`, and the invoice count is unchanged.
- **Locked database** (new `tests/test_invoice_locked_db.py`): one test, `test_locked_database_gives_409`, is parametrized over API operations. Each case builds its data, sends one request from a caller with the operation's minimum role while `tenancy.locking.lock_row` is patched to raise `OperationalError("database is locked")`, and expects 409 `{"detail": "The invoice is being changed by another request. Try again."}`. The row counts of every invoicing and payments table installed so far, every invoice's status, number and amounts, and the audit row count all match what the test read before the request. This block adds the cases invoice create, draft PATCH and draft DELETE (member). Blocks 2–7 each add only their own operations' cases to the same parametrize list.
- `make_invoice()` returns a saved row whose `full_clean()` passes.
- `tests/test_layering.py` passes with `invoicing` added.

**Exercise:** `uv run pytest tests/test_invoice_drafts.py tests/test_invoice_locked_db.py tests/test_layering.py tests/test_smoke.py -q`.

Interfaces:
- Produces: `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`
- Produces: `invoicing.models.Invoice` (fields above; property `amount_due -> int`)
- Produces: `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`)
- Produces: `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`
- Produces: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`
- Produces: `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`
- Produces: `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above)
- Produces: `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`)
- Produces: `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`
- Produces: `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`
- Produces: `invoicing.services.delete_draft(*, invoice, actor) -> None`
- Produces: `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`
- Produces: `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`

Satisfies: invoice-drafts ("Creating an invoice": Draft created, Currency missing, Bad currency; "Invoice currency is fixed after creation"; "Invoice discount percent range"; "Archived customers cannot be invoiced": Archived customer refused, Draft PATCH to an archived customer refused; "Customers of other organizations cannot be invoiced"; "Only drafts can be changed": Invoice edit or delete on a non-draft refused; "Server-set invoice fields are read-only": Client values ignored, Invoice read keys), invoicing-access ("Invoicing endpoints are tenant-scoped" for invoices; "Viewers can read" and "Viewers cannot write" for invoices; "Members draft invoices": Member deletes a draft, PUT is not offered on invoices), invoicing-concurrency ("Draft operations take the write lock first" for create/PATCH/DELETE; "Invoice created while its customer is archived"), invoice-numbering ("Deleting a referenced customer is refused"), invoicing-wiring ("Invoicing and payments apps are installed and check clean": System check stays clean, Migrations agree with models, for `invoicing`)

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

## 2. Invoice lines with half-up money arithmetic

This block delivers `POST/GET/PATCH/DELETE /api/orgs/<slug>/invoice-lines/`, with exact `Decimal` line amounts and invoice totals that are sums of the lines.

**Money** (`invoicing/money.py`)
- `round_half_up(value)` returns `int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))`.
- `compute_line` computes:
  - `subtotal = quantity * unit_amount`
  - `discount = round_half_up(Decimal(subtotal) * discount_percent / 100)`
  - `tax = round_half_up(Decimal(subtotal - discount) * tax_rate / 100)`
  - `total = subtotal - discount + tax`

**Builders**
- `build_line` inserts a line with no active-price check and computes its amounts.
- `recalculate_totals(invoice)`:
  1. recomputes every line from `compute_line` with the invoice's `discount_percent`;
  2. saves each line with `update_fields=["subtotal", "discount", "tax", "total"]`;
  3. sets the invoice's `subtotal`, `discount`, `tax` and `total` to Python sums of the line amounts;
  4. saves those four fields plus `updated_at`.
- `update_draft` from Block 1 now calls `recalculate_totals` when `discount_percent` changes.

**Line services** (re-check `Role.MEMBER`)
- `add_line` (hook `"invoicing.add_line"`):
  1. calls `lock_invoice(invoice.pk, not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}), actor=actor, organization_id=..., min_role=Role.MEMBER)`, which locks the invoice named in the request;
  2. inside it, `recheck_caller` runs;
  3. inside it, the invoice is re-read with `select_for_update`. If it is missing: `ValidationError({"invoice": [INVALID_PK.format(pk=...)]})`;
  4. checks draft status (`InvoiceStatus.DRAFT`, else `Conflict(DRAFT_ONLY)`);
  5. when `price` is set: re-reads the price in the organization (`INVALID_PK`), checks `active` (`ValidationError({"price": [PRICE_INACTIVE]})`), then checks currency (`ValidationError({"price": [PRICE_CURRENCY_MISMATCH.format(currency=invoice.currency)]})`). New constants in `invoicing/messages.py`: `PRICE_INACTIVE = "Price is not active."` and `PRICE_CURRENCY_MISMATCH = "Price currency must match the invoice currency ({currency})."`;
  6. copies `unit_amount` from the price when one is linked;
  7. calls `build_line` and then `recalculate_totals`.
- `update_line` and `delete_line` (hooks `"invoicing.update_line"` and `"invoicing.delete_line"`):
  1. call `lock_invoice(line.invoice_id, not_found=NotFound(), actor=actor, organization_id=..., min_role=Role.MEMBER)`, which locks the line's invoice first;
  2. inside it, `recheck_caller` runs and the invoice is re-read with `select_for_update`;
  3. re-read the line with `LineItem.objects.select_for_update()` (`NotFound()` if gone);
  4. check draft status (`InvoiceStatus.DRAFT`, else `Conflict(DRAFT_ONLY)`).
- `update_line` applies the five price/`unit_amount` rules against `fresh_line.price_id`:
  1. a `unit_amount` sent without `price` on a priced line is ignored;
  2. a `price` equal to the current price is treated as not sent: it is not checked even if since deactivated;
  3. a new price is checked as on create, and its `unit_amount` is copied;
  4. `price: null` removes the link and applies any `unit_amount` sent;
  5. on a line with no price, `unit_amount` is applied.
- `delete_line` deletes the line and then calls `recalculate_totals`.

**Serializers and viewset**
- `LineItemCreateSerializer` has these fields:
  - `invoice`: `TenantPrimaryKeyRelatedField(queryset=Invoice.objects.all())`, required
  - `description`: `CharField()`, not blank
  - `quantity`: `IntegerField(min_value=1)`
  - `unit_amount`: `IntegerField(min_value=0, required=False)`. When there is no `price` and no `unit_amount`, the response is `{"unit_amount": ["This field is required."]}`.
  - `price`: `TenantPrimaryKeyRelatedField(queryset=Price.objects.all(), required=False, allow_null=True)`
  - `tax_rate`: `DecimalField(5, 2, min_value=Decimal("0"), max_value=Decimal("100"), required=False)`, default 0
- `LineItemUpdateSerializer` has the same fields without `invoice`. An `invoice` sent on edit is never looked up or applied, even if it is foreign or unknown.
- `LineItemViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, DestroyModelMixin, PatchUpdateMixin, TenantGenericViewSet)` sets `min_roles = {"create": "member", "partial_update": "member", "destroy": "member"}`.
  - `get_queryset()` returns `LineItem.objects.filter(invoice__organization=self.organization).order_by("id")`.
  - It responds with `LineItemReadSerializer`.
  - `create`, `perform_update` and `perform_destroy` call `add_line`, `update_line` and `delete_line` inside `locking.api_lock_conflict(INVOICE_LOCKED)`.
  - It is registered with `tenant_router.register("invoice-lines", LineItemViewSet, basename="invoice-lines")`.

**Test helpers**
- `tests.factories.make_line(invoice=None, **kw)`:
  - defaults: `description="Line <n>"`, `quantity=1`, `unit_amount=1000`, `tax_rate=Decimal("0")`;
  - uses `build_line` and then `recalculate_totals(invoice)`;
  - refreshes the passed invoice.
- `tests.support.assert_invoice_consistent(invoice)`:
  - re-reads the invoice;
  - asserts that its `subtotal`, `discount`, `tax` and `total` equal the database `Sum` of its lines' columns (0 when there are none);
  - asserts that each line's stored amounts equal `compute_line(...)`.
- New `tests/test_no_float.py`:
  - asserts `invoicing/money.py` exists;
  - asserts that no `.py` file under `invoicing/` outside `migrations/` contains the token `float` (regex `\bfloat\b`).

**Acceptance** (`tests/test_invoice_lines.py`, `tests/test_invoice_money.py`)
- **Rounding and totals:**
  - With discount 10%, quantity 1, `unit_amount` 25 and tax 0: line discount 3 and total 22.
  - With discount 0, `unit_amount` 50 and tax 1%: tax 1 and total 51.
  - With discount 50%, `unit_amount` 1000 and tax 10%: discount 500, tax 50 and total 550.
  - Two lines of 25 at 10% give invoice `subtotal` 50, `discount` 6 (3 + 3, not 5) and `total` 44.
  - Adding `{"quantity": 2, "unit_amount": 1500, "tax_rate": "20"}` gives invoice 3000 / 0 / 600 / 3600.
- **Line create:**
  - The response has exactly the 11 line keys, with `tax_rate` `"20.00"`. Client-sent `subtotal`, `discount`, `tax` and `total` are ignored, and a fresh read matches.
  - A missing `description` gets `{"description": ["This field is required."]}`, and `""` gets `{"description": ["This field may not be blank."]}`.
  - With no `tax_rate`, the line shows `"0.00"`.
  - `quantity` 0 gets `{"quantity": ["Ensure this value is greater than or equal to 1."]}`.
  - `tax_rate` `"101"` gets the less-than-or-equal-to-100 message, and `"20.125"` gets the 2-decimal-places message.
  - A line with neither `unit_amount` nor `price` gets `{"unit_amount": ["This field is required."]}`.
- **Price rules:**
  - A linked price's `unit_amount` (1999) wins over a client-sent 1.
  - An inactive price gets `{"price": ["Price is not active."]}`.
  - A `USD` price on a `EUR` draft gets `{"price": ["Price currency must match the invoice currency (EUR)."]}`.
  - A `beta` price gets `{"price": [Invalid pk]}`, and the draft's line count and totals are unchanged.
  - A `EUR` price can be added to a draft created with `"eur"` (201).
- **Line edit:**
  - `PATCH` with an open invoice's id plus `quantity` 3, with another draft's id, with a `beta` draft's id or with an unknown id: each is 200, the line stays on its draft, and the other invoices are unchanged.
  - `{"unit_amount": 1}` on a priced line is ignored.
  - Sending the current, since-deactivated price with `quantity` 3 and `unit_amount` 1 returns 200 with `unit_amount` 1999 and `total` 5997.
  - Switching to a 500 price gives 500.
  - `{"price": null}` keeps 1999, `{"price": null, "unit_amount": 1200}` gives 1200, and a following `{"unit_amount": 1300}` gives 1300.
- **Draft rules:**
  - Line add, edit and delete on `open`, `paid`, `void` and `uncollectible` invoices each get 409 `{"detail": "Only draft invoices can be changed."}`, and the totals are unchanged.
  - Deleting one of two lines returns 204, and the invoice totals equal the remaining line.
  - Draft `PATCH {"customer": <other active>, "discount_percent": "50"}` with one 1000 line gives `discount_percent` `"50.00"`, `discount` 500 and `total` 500.
  - Draft `PATCH {"customer": <its own, since archived>, "discount_percent": "10"}` gives 200 with `discount` 100 and `total` 900.
- **Invoice read:** the read has a `lines` list of two items, each equal to that line's detail. `PATCH {"lines": []}` returns 200, and both lines remain.
- **Access:**
  - A viewer gets 200 on line list and detail.
  - A viewer's POST, PATCH, DELETE and PUT on lines get 403. A member's and an owner's `PUT` get 405.
  - A `beta` owner gets 404 for GET, PATCH and DELETE on an `acme` line.
  - An `acme` line posted with a `beta` invoice id gets `{"invoice": [Invalid pk]}`.
- **PROTECT:** `delete()` on a price linked by a line raises `ProtectedError`.
- **Write lock and races:**
  - Lock-order SQL tests for line create, edit and delete: the first block statement is an `UPDATE` of the invoice row.
  - A hook at `"invoicing.update_line"` that deletes the draft gives 404 `{"detail": "Not found."}`. A hook at `"invoicing.add_line"` that deletes the draft gives `{"invoice": [Invalid pk]}`, and no `LineItem` row exists for either draft.
  - Add the cases line create, line edit and line delete (member) to the parametrized `test_locked_database_gives_409` in `tests/test_invoice_locked_db.py`. Each gives 409 with the invoice-locked body, and the lines and totals are unchanged.
- `assert_invoice_consistent` passes at the end of every money test.
- `make_line()` passes `full_clean()`, and `tests/test_no_float.py` passes.

**Exercise:** `uv run pytest tests/test_invoice_lines.py tests/test_invoice_money.py tests/test_invoice_locked_db.py tests/test_no_float.py -q`.

Interfaces:
- Produces: `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`
- Produces: `invoicing.money.round_half_up(value: Decimal) -> int`
- Produces: `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`
- Produces: `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`
- Produces: `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`
- Produces: `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`
- Produces: `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`
- Produces: `invoicing.services.update_line(*, line, data, actor) -> LineItem`
- Produces: `invoicing.services.delete_line(*, line, actor) -> None`
- Produces: `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`
- Produces: `tests.factories.make_line(invoice=None, **kw) -> LineItem`
- Produces: `tests.support.assert_invoice_consistent(invoice) -> None`
- Consumes: Block 1: `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`
- Consumes: Block 1: `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`
- Consumes: Block 1: `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`)
- Consumes: Block 1: `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`
- Consumes: Block 1: `invoicing.messages.INVALID_PK: str`, `invoicing.messages.INVOICE_LOCKED: str`

Satisfies: invoice-drafts ("Adding lines to a draft", all scenarios except "Price deactivated before finalize" and "Deactivated price keeps issued amount"; "Line price must match invoice currency"; "Only drafts can be changed": Line change on a non-draft refused, Draft line removed, Draft PATCH changes customer and discount; "Archived customers cannot be invoiced": Draft PATCH sending its current, since archived, customer; "Creating an invoice": Lower-case currency stored upper case; "Server-set invoice fields are read-only": Invoice read includes its lines), invoice-money ("Line amounts use half-up rounding in integer minor units", "Invoice totals are sums of line amounts", "No float in money code" for `invoicing`), invoicing-access (tenant scoping, viewer, PUT and price-link scenarios for lines; "Member drafts and pays", line part), invoicing-concurrency ("Draft operations take the write lock first" for line create/edit/delete; "Draft deleted before a line change is made"; "Draft write lock not obtained in time"), invoicing-wiring ("Test factories for invoicing records" for `LineItem`)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 3. Finalize: numbering, dates, zero-total settlement and audit

This block delivers `POST /api/orgs/<slug>/invoices/<id>/finalize/` (admin and above) and the reusable finalize service.

**Model and exceptions**
- `InvoiceSequence` has `organization` (`OneToOneField("tenancy.Organization", on_delete=PROTECT)`) and `last_number` (`PositiveIntegerField(default=0)`).
- `InvoiceSequence` goes into a regenerated `invoicing/migrations/0001_initial.py`: delete Block 1's `0001_initial.py` and run `makemigrations invoicing` again. Do not add a `0002_invoicesequence`. `0001_initial` has not been released outside this branch, so `payments/migrations/0001_initial.py` (Block 5) depends on `("invoicing", "0001_initial")` unchanged. After this component the `invoicing` migrations are exactly `0001_initial` and Block 10's `0002_seed_invoice_sequences`; `subscriptions-billing` adds `0003_invoice_subscription`.
- New `invoicing/exceptions.py` defines `InvoiceStateConflict(Conflict)`.
- New constants:
  - `TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`
  - `NO_LINES = "Cannot finalize an invoice with no lines."`

**`finalize_invoice`**
- It uses only `invoice.pk`.
- It calls hook `"invoicing.finalize_invoice"` and then, inside one `atomic()`:
  1. `lock_invoice(pk, not_found=NotFound(), actor=actor, organization_id=invoice.organization_id, min_role=require_role)`, which first runs `locking.lock_row(Invoice, pk)`;
  2. inside it, `recheck_caller(min_role=require_role)` runs only when `require_role` is not None;
  3. inside it, the invoice is re-read with `select_for_update`. If it is missing: `NotFound()`. Then, if the status is not `InvoiceStatus.DRAFT`: `InvoiceStateConflict(TRANSITION_REFUSED.format(action="finalize", status=...))`. If it has no lines: `BadRequest(NO_LINES)`;
  4. reads `InvoiceSequence.objects.select_for_update().filter(organization_id=...)`. If the row is missing, creates it with `last_number = max(int(n[4:]) over the organization's non-null numbers, default 0)`;
  5. `n = bump_sequence(org_id)` (module-level call, so tests can patch `invoicing.services.bump_sequence`). `bump_sequence` runs `update(last_number=F("last_number") + 1)` and reads the value back;
  6. sets `number = f"INV-{n:06d}"`, `issued_at = issued_at or timezone.now()`, `due_at = issued_at + timedelta(days=<fresh Organization>.payment_terms_days)` and `status = InvoiceStatus.OPEN`, then saves;
  7. `audit_services.record_event(org, actor, "invoice.finalized", inv, "draft", "open", InvoiceReadSerializer(inv).data)`;
  8. calls `settle_if_due(inv, actor=actor)`. For a zero-total invoice (`amount_due == 0`) this sets `status = InvoiceStatus.PAID`, saves, and records `"invoice.paid"` from `"open"` to `"paid"` with the same actor.
- It never catches `OperationalError`.
- `settle_if_due(invoice: Invoice, *, actor) -> Invoice` (`invoicing.services`) is the one place an invoice becomes paid. It runs inside the caller's transaction on the caller's fresh invoice. When `invoice.amount_due == 0` and the status is `InvoiceStatus.OPEN` or `InvoiceStatus.UNCOLLECTIBLE`, it saves `status = InvoiceStatus.PAID` and records `"invoice.paid"` from the prior status to `"paid"` with the given actor. Otherwise it changes nothing. Finalize step 8 calls it, and so do Blocks 5 and 7.
- The view action `@action(detail=True, methods=["post"])` named `finalize` calls `finalize_invoice(invoice, actor=request.user, require_role=Role.ADMIN)` inside `api_lock_conflict(INVOICE_LOCKED)`. It returns 200 with `InvoiceReadSerializer`.
- Add `"finalize": "admin"` to `InvoiceViewSet.min_roles`.

**Acceptance** (`tests/test_invoice_finalize.py`)
- **Transition:** finalizing a draft with a line returns 200 with status `open`.
- **Numbering:**
  - Two finalizes in `acme` give `INV-000001` and `INV-000002`, and `last_number` is 2.
  - `beta`'s first is `INV-000001`.
  - Saving a duplicate `(organization, number)` raises `IntegrityError`, and so does a second `InvoiceSequence` for the same organization.
  - After deleting `acme`'s sequence row when `INV-000003` exists, the next finalize gives `INV-000004`, and exactly one row exists with `last_number` 4.
  - The first finalize with no sequence row gives `INV-000001` and a row with `last_number` 1.
  - With `INV-000001` and `INV-000002` finalized and `INV-000002` removed by queryset `delete()`, the next finalize is `INV-000003`.
- **Empty draft:** finalizing an empty draft gets 400 `{"detail": "Cannot finalize an invoice with no lines."}`. The invoice stays a draft with a null number, and the next successful finalize is `INV-000001`.
- **Refused statuses:** finalize on `open`, `paid`, `void` and `uncollectible` each get 409 `{"detail": "Cannot finalize an invoice with status '<status>'."}`. The status, number, dates and amounts are unchanged, and no audit row is written.
- **Dates:**
  - With the clock frozen at 2026-03-01T10:00:00Z and terms of 14 days: `issued_at` is 2026-03-01T10:00:00Z and `due_at` is 2026-03-15T10:00:00Z.
  - Changing terms to 30 applies to the next finalize only.
  - Calling the service directly with `issued_at=2026-01-31T00:00:00Z` and terms 30 gives `due_at` 2026-03-02T00:00:00Z.
- **Zero total:**
  - A draft with one line of `unit_amount` 0 gives 200 with status `paid`, `INV-000001`, dates set, `total` 0 and `amount_due` 0. Exactly one `invoice.finalized` row (draft→open, `data.status` `open`) and one `invoice.paid` row (open→paid, `data.status` `paid`) exist.
  - A draft with discount `"100"` and a 1000 line at 20% tax finalizes to `paid` with `total` 0.
- **Audit actor:**
  - The service with `actor=None` writes one `invoice.finalized` row with a null actor, from `draft` to `open`.
  - The API writes it with the admin as actor.
  - The row's `data` equals the detail `GET` taken right after the finalize.
- **Kept on finalize:**
  - A draft whose customer was archived after creation finalizes (200, `open`).
  - A line whose price was deactivated before finalize keeps its link and `unit_amount`.
  - After finalize, deactivating the linked price leaves the line's `unit_amount` and `total` unchanged.
- **Roles:** a member and a viewer get 403 on `finalize/`. An owner and an admin get 200.
- **Lock order:**
  - The first block statement is an `UPDATE` of the invoice row.
  - The `select_for_update` spy records calls on the `Invoice` and `InvoiceSequence` querysets inside the atomic block.
- **Hook races:**
  - A hook at `"invoicing.finalize_invoice"` that demotes the admin to member gives 403, and nothing changes: no number, the sequence row is unchanged, and there is no audit row.
  - A hook at `"invoicing.add_line"` that finalizes the draft gives 409 `DRAFT_ONLY`. The invoice reads `open` with one line and `total` 1000, and its `invoice.finalized` `data.total` is 1000.
  - Hooks at `"invoicing.update_draft"` and `"invoicing.delete_draft"` that finalize give 409 `DRAFT_ONLY`, and both invoices read `open`.
- **Locked database:** patching `invoicing.services.bump_sequence` to raise `OperationalError("database is locked")` and calling the service with `actor=None` raises that `OperationalError`. The invoice stays a draft with null number and dates, the sequence row is unchanged, and no audit row is written.
- **Locked database, API:** add the case finalize (admin) to the parametrized `test_locked_database_gives_409` in `tests/test_invoice_locked_db.py`. It gives 409 with the invoice-locked body, and the invoice stays a draft with a null number.
- **File-based races** (new `tests/concurrent_scenarios/invoicing.py`, run with `run_scenario`):
  - `concurrent_finalize_two_drafts`: both return 200 with `INV-000001` and `INV-000002`, and exactly one sequence row exists.
  - `concurrent_finalize_same_draft`: one 200 and one 409 `Cannot finalize an invoice with status 'open'.`, one number and one audit row.
  - `concurrent_line_and_finalize`: finalize 200; the line gets 201 (two lines, `total` 1500) or 409 (one line, `total` 1000). The `total` equals the sum of line totals and the `invoice.finalized` `data.total`, and no response is 500.

- **Migrations:** `tests/test_migrations.py` passes, and `invoicing/migrations/` holds only `0001_initial.py`, with no `0002_invoicesequence`.

**Exercise:** `uv run pytest tests/test_invoice_finalize.py tests/test_invoice_locked_db.py tests/test_migrations.py -q`.

Interfaces:
- Produces: `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`)
- Produces: `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`
- Produces: `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`
- Produces: `invoicing.services.bump_sequence(organization_id: int) -> int`
- Produces: `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`
- Produces: `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`
- Produces: `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`
- Produces: `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`
- Produces: `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`
- Consumes: Block 1: `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above)
- Consumes: Block 1: `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`
- Consumes: Block 1: `invoicing.services.delete_draft(*, invoice, actor) -> None`
- Consumes: Block 2: `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`
- Consumes: Block 2: `tests.factories.make_line(invoice=None, **kw) -> LineItem`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`

Satisfies: invoice-lifecycle ("Allowed invoice transitions": Draft to open; "Zero-total invoices are paid on finalize"; "Refused invoice transitions" for finalize; "Finalizing requires at least one line"; "Finalize sets issue and due dates"; "Finalize service accepts an explicit issue time and actor"), invoice-numbering ("Sequential per-organization invoice numbers"; "Missing sequence row is created safely"; "Numbers are never reused": Number of a deleted invoice not reissued), invoice-drafts ("Archived customers cannot be invoiced": Draft finalized after its customer is archived; Price deactivated before finalize; Deactivated price keeps issued amount), invoicing-concurrency ("Services take the write lock first" for finalize; Two finalizes at the same time; Same draft finalized twice at the same time; Line added while the draft is finalized; Line change and finalize at the same time; Draft PATCH and DELETE lose to a finalize; Caller's role is re-checked on the fresh read; Finalize service passes a locked database on to its caller), invoicing-audit (`invoice.finalized` and zero-total `invoice.paid` rows)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 4. Void and mark-uncollectible

This block delivers `POST …/invoices/<id>/void/` and `POST …/invoices/<id>/mark-uncollectible/` (admin and above), with refused transitions as 409.

**Services**
- `void_invoice` (hook `"invoicing.void_invoice"`) and `mark_uncollectible` (hook `"invoicing.mark_uncollectible"`) each:
  1. call `lock_invoice(pk, not_found=NotFound(), actor=actor, organization_id=invoice.organization_id, min_role=Role.ADMIN)`, which first runs `locking.lock_row(Invoice, pk)`;
  2. inside it, `recheck_caller(min_role=Role.ADMIN)` runs;
  3. inside it, the invoice is re-read with `select_for_update` (`NotFound()` if gone);
  4. check the status against `InvoiceStatus` members.
- Void is allowed from `open` and `uncollectible`. Otherwise it raises `InvoiceStateConflict(TRANSITION_REFUSED.format(action="void", status=...))`.
- Mark-uncollectible is allowed from `open` only. Otherwise it raises `action="mark uncollectible"`.
- On success each saves `status` and records:
  - `"invoice.voided"` from the prior status to `"void"`;
  - or `"invoice.marked_uncollectible"` from `"open"` to `"uncollectible"`.
  - In both cases the actor is the requesting user and `data` is `InvoiceReadSerializer`.
- Payments and credit notes are left as recorded.

**Viewset**
- `@action(detail=True, methods=["post"])` named `void`.
- `@action(detail=True, methods=["post"], url_path="mark-uncollectible")` named `mark_uncollectible`.
- Add `"void": "admin"` and `"mark_uncollectible": "admin"` to `min_roles`.
- Each action calls its service inside `api_lock_conflict(INVOICE_LOCKED)` and returns 200 with the read form.

**Acceptance** (`tests/test_invoice_void.py`)
- **Allowed transitions:** open→void, open→uncollectible and uncollectible→void each return 200 with the new status.
- **Refused transitions:**
  - void on `draft`, `paid` and `void`; mark-uncollectible on `draft`, `paid`, `void` and `uncollectible`.
  - Each gets 409 `{"detail": "Cannot <void|mark uncollectible> an invoice with status '<status>'."}`.
  - The status, number, `issued_at`, `due_at` and amounts are unchanged, and the audit row count is unchanged.
  - Example: void of `paid` gets `{"detail": "Cannot void an invoice with status 'paid'."}`.
- **Audit:** one `invoice.marked_uncollectible` row (open→uncollectible) and one `invoice.voided` row (uncollectible→void) are written. Each `data` equals the detail `GET` taken right after the event.
- **Number not reused:** finalize `INV-000001`, void it, finalize another draft → `INV-000002`.
- **Roles:** a member and a viewer get 403 `{"detail": "You do not have permission to perform this action."}` on both actions, with the invoice unchanged. An admin and an owner succeed.
- **Lock order:** the first block statement is an `UPDATE` of the invoice row, and the `Invoice` `select_for_update` spy fires inside the atomic block.
- **Locked database:** add the cases void and mark-uncollectible (admin) to the parametrized `test_locked_database_gives_409` in `tests/test_invoice_locked_db.py`. Each gives 409 with the invoice-locked body.

**Exercise:** `uv run pytest tests/test_invoice_void.py tests/test_invoice_locked_db.py -q`.

Interfaces:
- Produces: `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`
- Produces: `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`
- Produces: `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`
- Consumes: Block 3: `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`
- Consumes: Block 3: `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`
- Consumes: Block 3: `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`

Satisfies: invoice-lifecycle ("Allowed invoice transitions": Open to void, Open to uncollectible, Uncollectible to void; "Refused invoice transitions" for void and mark-uncollectible, Voiding a paid invoice), invoice-numbering ("Numbers are never reused": Voided number not reused), invoicing-access ("Only admins and above…": member refused finalize/void/mark-uncollectible), invoicing-audit (`invoice.voided`, `invoice.marked_uncollectible`; Refused action writes no row), invoicing-concurrency ("Services take the write lock first" for void and mark-uncollectible)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 5. Payments with clearing settlement

This block delivers the `payments` app and `GET/POST /api/orgs/<slug>/payments/` plus detail (member and above write).

**Wiring**
- Append `"payments"` to `INSTALLED_APPS` after `"invoicing"`.
- Register `tenant_router.register("payments", PaymentViewSet, basename="payments")`.
- `Payment` has the fields:
  - `organization`: FK, PROTECT
  - `invoice`: FK `invoicing.Invoice`, PROTECT, `related_name="payments"`
  - `amount`: `PositiveBigIntegerField`, check `payment_amount_gte_1`
  - `currency`: `CharField(3)`
  - `method`: `CharField(max_length=100)`
  - `received_at`: `DateTimeField`
  - `created_at`: `auto_now_add`

**Settlement**
- `record_payment` settles through Block 3's `invoicing.services.settle_if_due`. This block adds no second way for an invoice to become paid.

**`record_payment`** (hook `"payments.record_payment"`)
1. Calls `lock_invoice(invoice.pk, not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}), actor=actor, organization_id=invoice.organization_id, min_role=require_role)`, which first runs `locking.lock_row(Invoice, invoice.pk)`.
2. Inside it, `recheck_caller(min_role=require_role)` runs when `require_role` is set.
3. Inside it, the invoice is re-read with `select_for_update` (missing → `ValidationError({"invoice": [INVALID_PK.format(pk=...)]})`).
4. Checks status: a status not in `(InvoiceStatus.OPEN, InvoiceStatus.UNCOLLECTIBLE)` gives `ValidationError({"invoice": [PAYMENT_STATUS]})`.
5. Checks currency: `currency or invoice.currency`, compared upper case. A mismatch gives `{"currency": [PAYMENT_CURRENCY_MISMATCH.format(currency=invoice.currency)]}`.
6. Checks amount: more than `amount_due` gives `{"amount": [AMOUNT_EXCEEDS_DUE.format(amount_due=amount_due)]}`.
7. Creates the payment with `received_at or timezone.now()`.
8. Runs `Invoice.objects.filter(pk=...).update(amount_paid=F("amount_paid") + amount)` and refreshes.
9. Records `"payment.created"` (null/null states, `PaymentReadSerializer` data), then calls `settle_if_due`.

All checks use only the fresh read, never the instance passed in.

**Constants** (added to `invoicing/messages.py`; `payments/services.py` imports them from there and defines no message strings of its own)
- `PAYMENT_STATUS = "Payments can be recorded only on open or uncollectible invoices."`
- `PAYMENT_CURRENCY_MISMATCH = "Payment currency must match the invoice currency ({currency})."`
- `AMOUNT_EXCEEDS_DUE = "Amount exceeds the amount due ({amount_due})."`

**Serializers, filter and viewset**
- `PaymentCreateSerializer` has:
  - `invoice`: `TenantPrimaryKeyRelatedField(queryset=Invoice.objects.all())`
  - `amount`: `IntegerField(min_value=1)`
  - `method`: `CharField()`
  - `currency`: `CurrencyField(required=False)`
  - `received_at`: `DateTimeField(required=False)`
- `PaymentReadSerializer.Meta.fields` is `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`, all read-only.
- `PaymentFilter.invoice` is `django_filters.NumberFilter(field_name="invoice_id")`.
- `PaymentViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "member"}`;
  - `get_queryset()` returns `Payment.objects.filter(organization=self.organization).order_by("id")`;
  - `create` calls `record_payment(..., actor=request.user, require_role=Role.MEMBER)` in `api_lock_conflict(INVOICE_LOCKED)` and responds 201 with the read form.

**Test support**
- `tests.factories.make_payment(invoice=None, **kw)`:
  - defaults: `amount=100`, `currency=invoice.currency`, `method="card"`, `received_at=timezone.now()`;
  - with no invoice, builds an `open` invoice with `make_invoice(status="open")`;
  - raises `invoice.amount_paid` by `amount` with an `F()` update and refreshes the passed invoice.
- `assert_invoice_consistent` also asserts that `amount_paid` equals the `Sum` of the invoice's payments.
- `tests/test_layering.py`:
  - add `"payments"` to `PACKAGES`;
  - set `ALLOWED["payments"] = {"tenancy", "customers", "catalog", "audit", "invoicing"}`.
- `tests/test_no_float.py`: also asserts `payments/services.py` exists and scans `payments/`.

**Acceptance** (`tests/test_payments.py`)
- **Recording:**
  - 4000 on a 10000 open invoice returns 201, `amount_paid` 4000, `amount_due` 6000 and status `open`.
  - With the clock frozen, the read keys match exactly. The defaulted `currency` is `EUR`, `received_at` and `created_at` equal the frozen time, and the client's `organization` and `created_at` are ignored.
  - `amount` 0 gets `{"amount": ["Ensure this value is greater than or equal to 1."]}`.
  - `"eur"` gives `EUR`, and `"EU1"` gets the 3-letter message.
- **Check order:**
  - On a paid `EUR` invoice with `USD` 999999: the status error.
  - On an open `EUR` invoice with `USD` 999999: the currency error.
- **Refusals:**
  - A payment on a draft, a paid or a void invoice gets the status 400, with the invoice unchanged.
  - 6001 against 6000 due gets `{"amount": ["Amount exceeds the amount due (6000)."]}`.
  - 600 then 600 against 1000 gives 201 and then `{"amount": ["Amount exceeds the amount due (400)."]}`.
  - `USD` on a `EUR` invoice gets the currency error.
- **Settlement:**
  - A clearing payment returns 201, and an immediate read shows `paid` with `amount_due` 0.
  - Uncollectible→paid by a late payment works the same way.
  - The clearing payment writes exactly one `payment.created` row and one `invoice.paid` row (open→paid, the member as actor).
- **Audit states:** finalize, payment, mark-uncollectible and void rows carry draft/open, null/null, open/uncollectible and uncollectible/void.
- **Filter:**
  - `?invoice=<A>` lists exactly A's two payments.
  - `?invoice=<beta id>` and `?invoice=<unknown id>` each return 200 with `{"count": 0, "next": null, "previous": null, "results": []}`, and the two bodies are identical.
- **Access:**
  - A viewer gets 200 on list and detail, and 403 on POST.
  - An owner's `PUT`, `PATCH` and `DELETE` on detail get 405 `{"detail": "Method \"<METHOD>\" not allowed."}`.
  - A `beta` owner gets 404.
  - A `beta` invoice id gets `{"invoice": [Invalid pk]}`.
- **PROTECT:** `delete()` on an invoice with a payment raises `ProtectedError`.
- **Rollback:** patching `audit.services.record_event` to write its row and then raise makes the request fail. `amount_paid` is unchanged, and no `Payment` and no `payment.created` row exist.
- **Stale instance:** calling `record_payment` with a stale in-memory invoice (loaded at due 1000) and amount 500, after a 600 API payment, raises the "(400)" error. The invoice reads `open`, 600 and 400.
- **Caller removed:** a hook at `"payments.record_payment"` that deletes the member's membership gives 404 `{"detail": "Not found."}`, with no Payment row and no audit row.
- **Locked database:** add the case payment (member) to the parametrized `test_locked_database_gives_409` in `tests/test_invoice_locked_db.py`. It gives 409 with the invoice-locked body, and nothing is written.
- **Lock order:** the first block statement is an `UPDATE` of the invoice row, and the `Invoice` spy fires in the atomic block.
- **File-based race:** `invoicing.concurrent_payments` (two threads paying 600 against 1000) gives one 201 and one 400 with the "(400)" body, no 500 or 409. The invoice reads 600 paid and 400 due, with exactly one `Payment` and one `payment.created`.
- `make_payment()` passes `full_clean()`, the layering test passes, the no-float test passes, and `makemigrations --check` passes.

**Exercise:** `uv run pytest tests/test_payments.py tests/test_invoice_locked_db.py tests/test_layering.py tests/test_no_float.py -q`.

Interfaces:
- Produces: `payments.models.Payment` (fields above)
- Produces: `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`
- Produces: `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`
- Produces: `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`)
- Produces: `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`)
- Produces: `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`
- Produces: `tests.factories.make_payment(invoice=None, **kw) -> Payment`
- Produces: `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`
- Consumes: Block 1: `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above)
- Consumes: Block 1: `invoicing.messages.INVOICE_LOCKED: str`
- Consumes: Block 3: `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`
- Consumes: Block 4: `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`
- Consumes: Block 4: `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`
- Consumes: Block 2: `tests.support.assert_invoice_consistent(invoice) -> None`
- Consumes: Block 3: `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`
- Consumes: Block 1: `invoicing.messages.INVALID_PK: str`

Satisfies: invoice-payments (all requirements and scenarios), invoice-lifecycle ("Allowed invoice transitions": Open to paid, Uncollectible to paid by late payment), invoicing-concurrency ("Services take the write lock first" for payments; Stale client view does not bypass the limit; Two payments at the same time; Caller removed before the change is made; Write lock not obtained in time), invoicing-audit (`payment.created`, `invoice.paid`; States recorded on each row; Clearing payment writes two rows; "Change and audit row roll back together"), invoicing-access ("Payments, refunds and credit notes are immutable" for payments; tenant scoping and viewer scenarios for payments), invoicing-wiring (apps installed for `payments`; factory for `Payment`), invoice-money ("No float in money code" for `payments`)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 6. Refunds limited by their payment

This block delivers `GET/POST /api/orgs/<slug>/refunds/` plus detail (admin and above write). A refund is allowed in any invoice status and never changes the invoice's status, `amount_paid` or `amount_due`.

**Model**
- `Refund` has the fields:
  - `organization`: FK, PROTECT
  - `payment`: FK `payments.Payment`, PROTECT, `related_name="refunds"`
  - `amount`: `PositiveBigIntegerField`, check `refund_amount_gte_1`
  - `reason`: `TextField`; the serializer uses `CharField()`, required and not blank
  - `created_at`: `auto_now_add`

**`record_refund`** (hook `"payments.record_refund"`)
1. Calls `lock_invoice(payment.invoice_id, not_found=ValidationError({"payment": [INVALID_PK.format(pk=payment.pk)]}), actor=actor, organization_id=payment.organization_id, min_role=Role.ADMIN)`, which first runs `locking.lock_row(Invoice, payment.invoice_id)`.
2. Inside it, `recheck_caller(min_role=Role.ADMIN)` runs and the invoice is re-read with `select_for_update`.
3. Re-reads the payment with `select_for_update` (missing → `{"payment": [INVALID_PK.format(pk=...)]}`).
4. Computes `refunded = Refund.objects.filter(payment=...).aggregate(Sum("amount"))` (0 when there are none) and `remaining = payment.amount - refunded`.
5. If `amount > remaining`: `ValidationError({"amount": [REFUND_EXCEEDS_PAYMENT.format(remaining=remaining)]})`, with the new constant `REFUND_EXCEEDS_PAYMENT = "Refunds would exceed the payment amount ({remaining} remaining)."` in `invoicing/messages.py`.
6. Creates the refund.
7. Runs `Invoice.objects.filter(pk=...).update(amount_refunded=F("amount_refunded") + amount)`.
8. Records `"refund.created"` (null/null, `RefundReadSerializer` data).

**Serializers and viewset**
- `RefundReadSerializer.Meta.fields` is `("id", "organization", "payment", "amount", "reason", "created_at")`.
- `RefundCreateSerializer` has:
  - `payment`: `TenantPrimaryKeyRelatedField(queryset=Payment.objects.all())`
  - `amount`: `IntegerField(min_value=1)`
  - `reason`
- `RefundViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin"}`;
  - `get_queryset()` returns `Refund.objects.filter(organization=self.organization).order_by("id")`;
  - registered as `"refunds"`;
  - `create` calls the service inside `api_lock_conflict(INVOICE_LOCKED)`.

**Test support**
- `tests.factories.make_refund(payment=None, **kw)`:
  - defaults: `amount=50`, `reason="Refund"`;
  - raises the invoice's `amount_refunded` with an `F()` update.
- `assert_invoice_consistent` also asserts that `amount_refunded` equals the `Sum` of refunds on the invoice's payments.

**Acceptance** (`tests/test_refunds.py`)
- **Recording:**
  - 500 of a 3000 payment on a paid invoice returns 201, and `amount_refunded` is 500.
  - With the clock frozen, the read keys are exact: `amount` 500, `reason` "Duplicate charge", the client's `organization` and `created_at` ignored, and `created_at` equal to the frozen time.
  - `amount` 0 gets the min-value message.
- **Limit:**
  - With 2500 already refunded, 501 gets `{"amount": ["Refunds would exceed the payment amount (500 remaining)."]}`, and the refund total stays 2500.
  - 500 returns 201, and the total is 3000.
- **Status and balance unchanged:**
  - On a void invoice: 201, still `void`, same `amount_paid` and `amount_due`, `amount_refunded` 1000.
  - On a paid invoice: still `paid` with `amount_due` 0.
  - On an open and on an uncollectible invoice: 201 with status and `amount_due` unchanged.
- **Roles and access:**
  - A member and a viewer get 403 on POST, with `amount_refunded` unchanged.
  - An owner's `PUT`, `PATCH` and `DELETE` get 405.
  - A `beta` owner gets 404.
  - A `beta` payment id gets `{"payment": [Invalid pk]}`.
  - A viewer gets 200 on list and detail.
- **PROTECT:** `delete()` on a payment that has a refund raises `ProtectedError`.
- **Audit:** one `refund.created` row whose `data` equals the detail `GET`.
- **Lock order:** the first block statement is an `UPDATE` of the payment's invoice row, and the `Invoice` spy fires inside the atomic block.
- **Locked database:** add the case refund (admin) to the parametrized `test_locked_database_gives_409` in `tests/test_invoice_locked_db.py`. It gives 409 with the invoice-locked body, and `amount_refunded` is unchanged.
- `make_refund()` passes `full_clean()`.

**Exercise:** `uv run pytest tests/test_refunds.py tests/test_invoice_locked_db.py -q`.

Interfaces:
- Produces: `payments.models.Refund` (fields above)
- Produces: `invoicing.messages.REFUND_EXCEEDS_PAYMENT: str`
- Produces: `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`
- Produces: `payments.serializers.RefundReadSerializer` (`Meta.fields` = `("id", "organization", "payment", "amount", "reason", "created_at")`)
- Produces: `payments.views.RefundViewSet` at `/api/orgs/<slug>/refunds/`
- Produces: `tests.factories.make_refund(payment=None, **kw) -> Refund`
- Consumes: Block 5: `payments.models.Payment` (fields above)
- Consumes: Block 5: `tests.factories.make_payment(invoice=None, **kw) -> Payment`
- Consumes: Block 1: `invoicing.messages.INVOICE_LOCKED: str`
- Consumes: Block 2: `tests.support.assert_invoice_consistent(invoice) -> None`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`

Satisfies: payment-refunds (all requirements and scenarios), invoicing-access (member refused refunds; "Payments, refunds and credit notes are immutable" for refunds; tenant scoping and viewer scenarios for refunds), invoicing-concurrency ("Services take the write lock first" for refunds), invoicing-audit (`refund.created`), invoicing-wiring (factory for `Refund`)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`; block 5 (Payments with clearing settlement): `payments.models.Payment` (fields above); block 5 (Payments with clearing settlement): `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`; block 5 (Payments with clearing settlement): `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`; block 5 (Payments with clearing settlement): `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`); block 5 (Payments with clearing settlement): `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`); block 5 (Payments with clearing settlement): `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`; block 5 (Payments with clearing settlement): `tests.factories.make_payment(invoice=None, **kw) -> Payment`; block 5 (Payments with clearing settlement): `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 7. Credit notes, and the full money-movement picture

This block delivers `GET/POST /api/orgs/<slug>/credit-notes/` plus detail (admin and above write). A credit note is allowed on open invoices only and settles the invoice when it brings `amount_due` to 0. This block also proves the cross-record behaviour that needs every money record.

**Model**
- `CreditNote` has the fields:
  - `organization`: FK, PROTECT
  - `invoice`: FK `invoicing.Invoice`, PROTECT, `related_name="credit_notes"`
  - `amount`: `PositiveBigIntegerField`, check `credit_note_amount_gte_1`
  - `reason`: `TextField`
  - `created_at`: `auto_now_add`

**`issue_credit_note`** (hook `"payments.issue_credit_note"`)
1. Calls `lock_invoice(invoice.pk, not_found=ValidationError({"invoice": [INVALID_PK.format(pk=invoice.pk)]}), actor=actor, organization_id=invoice.organization_id, min_role=Role.ADMIN)`, which first runs `locking.lock_row(Invoice, invoice.pk)`.
2. Inside it, `recheck_caller(min_role=Role.ADMIN)` runs.
3. Inside it, the invoice is re-read with `select_for_update` (missing → `{"invoice": [INVALID_PK.format(pk=...)]}`).
4. Checks status: if it is not `InvoiceStatus.OPEN`, `{"invoice": [CREDIT_NOTE_STATUS]}`, with the new constant `CREDIT_NOTE_STATUS = "Credit notes can be issued only on open invoices."` in `invoicing/messages.py`.
5. Checks amount: more than `amount_due` gives `{"amount": [AMOUNT_EXCEEDS_DUE.format(amount_due=amount_due)]}`, imported from `invoicing.messages`.
6. Creates the credit note and runs an `F()` update of `amount_credited`.
7. Records `"credit_note.created"`, then calls `settle_if_due`.

**Serializers and viewset**
- `CreditNoteReadSerializer.Meta.fields` is `("id", "organization", "invoice", "amount", "reason", "created_at")`.
- `CreditNoteViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin"}`;
  - registered as `"credit-notes"`;
  - `get_queryset()` returns `CreditNote.objects.filter(organization=self.organization).order_by("id")`;
  - `create` calls `issue_credit_note(..., actor=request.user)` inside `locking.api_lock_conflict(INVOICE_LOCKED)` and responds 201 with `CreditNoteReadSerializer`.

**Test support**
- `tests.factories.make_credit_note(invoice=None, **kw)`:
  - defaults: `amount=100`, `reason="Credit"`;
  - raises `amount_credited` with an `F()` update.
- `assert_invoice_consistent` also asserts that `amount_credited` equals the `Sum` of credit notes.

**Acceptance** (`tests/test_credit_notes.py`, `tests/test_invoicing_flows.py`)
- **Issuing:**
  - 2000 on 10000 due returns 201, `amount_credited` 2000, `amount_due` 8000 and status `open`.
  - With the clock frozen, the read keys are exact ("Goodwill").
- **Refusals:**
  - On a draft, a paid, a void and an uncollectible invoice: 400 `{"invoice": ["Credit notes can be issued only on open invoices."]}`, with the invoice unchanged.
  - 8001 against 8000 gets `{"amount": ["Amount exceeds the amount due (8000)."]}`.
- **Settlement:** a credit note for the full due returns 201 and the invoice becomes `paid` with `amount_due` 0. An `invoice.paid` row is written.
- **Mixed movements:** a 10000 invoice with payment 3000, credit 2000 and refund 500 reads 3000 / 2000 / 500 / 5000.
- **Void keeps records:** voiding with a 3000 payment and a 1000 credit returns 200 `void`. `GET …/payments/?invoice=<id>` still lists the payment, the credit note is still listed, and the invoice reads 3000 / 1000 / 0.
- **One row per event:**
  - Finalize A, partial payment P, credit C, refund part of P, mark B uncollectible, void open D.
  - Exactly one row exists per event, and each `data` equals the detail `GET` taken right after its event.
  - A's `invoice.finalized` `data` shows `amount_paid` 0 and `amount_credited` 0, while a final read shows the movements.
- **Roles:**
  - A member's POST to finalize, void, mark-uncollectible, refunds and credit-notes each get 403, and status, number, `amount_refunded`, `amount_credited` and `amount_due` are unchanged.
  - An admin, and separately an owner, finalizes, refunds, credits, marks uncollectible and voids: 200 for actions, 201 for creates.
  - A viewer's every write across all five routes gets 403, and table row counts and amounts are unchanged.
- **Routes:** an admin's `GET` on `invoices/`, `invoice-lines/`, `payments/`, `refunds/` and `credit-notes/` each return 200 with a paginated list (`count`, `next`, `previous`, `results`).
- **Cross-organization:**
  - A `beta` owner gets 404 for GET, PATCH and DELETE on an `acme` invoice, line, payment, refund and credit note, and the records are unchanged.
  - An admin creating a line, payment, refund or credit note pointing at a `beta` invoice or payment gets the field-keyed Invalid pk 400.
- **Immutability:** an owner's `PUT`, `PATCH` and `DELETE` on a credit note get 405.
- **PROTECT:** `delete()` on a price linked by a finalized line, on a payment with a refund, and on an open invoice with a payment and a credit note each raise `ProtectedError`. Everything still exists, and the totals are unchanged.
- **Lock order:** the first block statement is an `UPDATE` of the invoice row, and the `Invoice` spy fires inside the atomic block.
- **Locked database, credit note** (`tests/test_invoice_locked_db.py`): add the case credit note (admin) to the parametrized `test_locked_database_gives_409`. It gives 409 `{"detail": "The invoice is being changed by another request. Try again."}`. The test now covers all twelve API operations, and its unchanged-data check covers the row counts of all six invoicing tables.
- **Factories:** all five factories called with only their parents return rows that pass `full_clean()`.

**Exercise:** `uv run pytest tests/test_credit_notes.py tests/test_invoicing_flows.py tests/test_invoice_locked_db.py -q`.

Interfaces:
- Produces: `payments.models.CreditNote` (fields above)
- Produces: `invoicing.messages.CREDIT_NOTE_STATUS: str`
- Produces: `payments.services.issue_credit_note(*, invoice, amount, reason, actor) -> CreditNote`
- Produces: `payments.serializers.CreditNoteReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "reason", "created_at")`)
- Produces: `payments.views.CreditNoteViewSet` at `/api/orgs/<slug>/credit-notes/`
- Produces: `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`
- Consumes: Block 3: `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`
- Consumes: Block 5: `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`
- Consumes: Block 1: `invoicing.messages.INVOICE_LOCKED: str`
- Consumes: Block 1: `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`
- Consumes: Block 5: `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`
- Consumes: Block 6: `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`
- Consumes: Block 4: `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`
- Consumes: Block 4: `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`
- Consumes: Block 3: `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`
- Consumes: Block 2: `tests.factories.make_line(invoice=None, **kw) -> LineItem`
- Consumes: Block 6: `tests.factories.make_refund(payment=None, **kw) -> Refund`

Satisfies: invoice-credit-notes (all requirements and scenarios), invoice-money ("Invoice amount fields": Amounts after mixed movements), invoice-lifecycle ("Voiding keeps existing money records"), invoicing-access (all requirements: cross-organization 404 and link scenarios for every viewset, Viewer reads, Viewer write refused, Member refused privileged actions, Admin and owner allowed privileged actions, immutability for credit notes), invoicing-audit (`credit_note.created`; One row per event), invoicing-concurrency ("Services take the write lock first" for credit notes; the API's 409 on a locked database for credit notes, completing the twelve-operation parametrized test: "Write lock not obtained in time", "Draft write lock not obtained in time"), invoice-numbering ("Deleting a referenced price, payment or invoice is refused"), invoicing-wiring ("Routes resolve"; "Factories build valid rows")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`; block 5 (Payments with clearing settlement): `payments.models.Payment` (fields above); block 5 (Payments with clearing settlement): `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`; block 5 (Payments with clearing settlement): `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`; block 5 (Payments with clearing settlement): `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`); block 5 (Payments with clearing settlement): `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`); block 5 (Payments with clearing settlement): `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`; block 5 (Payments with clearing settlement): `tests.factories.make_payment(invoice=None, **kw) -> Payment`; block 5 (Payments with clearing settlement): `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`; block 6 (Refunds limited by their payment): `payments.models.Refund` (fields above); block 6 (Refunds limited by their payment): `invoicing.messages.REFUND_EXCEEDS_PAYMENT: str`; block 6 (Refunds limited by their payment): `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`; block 6 (Refunds limited by their payment): `payments.serializers.RefundReadSerializer` (`Meta.fields` = `("id", "organization", "payment", "amount", "reason", "created_at")`); block 6 (Refunds limited by their payment): `payments.views.RefundViewSet` at `/api/orgs/<slug>/refunds/`; block 6 (Refunds limited by their payment): `tests.factories.make_refund(payment=None, **kw) -> Refund`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 8. Django admin: view-only invoicing records and the guarded draft delete

This block registers all six models in Django admin as view-only operator tools. The one exception is a draft invoice, which can be deleted from its own delete page under the write-lock rule.

**View-only base**
- `invoicing.admin.ViewOnlyAdmin(admin.ModelAdmin)`:
  - `has_add_permission` → `False`;
  - `has_change_permission` → `False`;
  - `has_delete_permission` → `False`;
  - `get_actions` pops `"delete_selected"`.
- Register `InvoiceAdmin`, `LineItemAdmin` and `InvoiceSequenceAdmin` in `invoicing/admin.py`, and `PaymentAdmin`, `RefundAdmin` and `CreditNoteAdmin` in `payments/admin.py`, which imports `ViewOnlyAdmin`. No inlines are offered anywhere.
- `InvoiceAdmin.has_delete_permission(request, obj=None)` returns `obj is not None and obj.status == InvoiceStatus.DRAFT`.
- `InvoiceAdmin.get_deleted_objects` calls `super()` and then removes `LineItem`'s verbose name from `perms_needed`, so a draft's lines do not block its delete.
- `LineItemAdmin` delete is always `False`.

**Draft delete POST** (`InvoiceAdmin.delete_view` overridden for `POST`; `GET` keeps Django's confirmation page)
1. Reads the object outside any transaction. If it does not exist, returns `self._get_obj_does_not_exist_redirect(request, opts, object_id)`, the redirect to the admin index. Only then does it check `has_delete_permission` (403 when false).
2. Calls `hooks.before_transaction("invoicing.admin_delete", invoice_id=pk)`.
3. Inside `transaction.atomic()`:
   - calls `locking.lock_row(Invoice, pk)`;
   - re-reads the invoice;
   - if it is missing: returns `self._get_obj_does_not_exist_redirect(request, opts, object_id)`;
   - if it is not a draft: raises `PermissionDenied`;
   - otherwise deletes it (CASCADE removes the lines) and redirects to `admin:invoicing_invoice_changelist`.
4. On `OperationalError` where `locking.is_database_locked(exc)`, renders `TemplateResponse` with template `admin/invoicing/invoice/delete_locked.html` (new file under `invoicing/templates/`, extends `admin/base_site.html`), status 409, showing `INVOICE_LOCKED`.

**Acceptance** (`tests/test_admin_invoicing.py`, using a superuser and Django's test `Client.force_login`)
- **Registration:** `admin.site._registry` contains `Invoice`, `LineItem`, `InvoiceSequence`, `Payment`, `Refund` and `CreditNote`, and `call_command("check", fail_level="WARNING")` stays clean.
- **No add or change:**
  - `GET` on each of the six add pages returns 403.
  - Posting the change form of an open invoice (new `number` and `status`), a draft (new `discount_percent`), a line (new `quantity`), a payment (larger `amount`) and the `InvoiceSequence` (lower `last_number`) each return 403.
  - Row counts and every posted field are unchanged.
  - `GET` on the open invoice's change page returns 200.
- **No delete of issued records:** `GET` and `POST` on the delete page of an open invoice, its line, a payment, a refund, a credit note and the `InvoiceSequence` each return 403, and all rows remain. No changelist offers `delete_selected`.
- **Draft delete:**
  - Posting the delete confirmation for a draft with one line redirects, and the draft and its line are gone.
  - `GET` and `POST` on the `LineItem` delete page of one of two draft lines return 403. Both lines remain, and the totals equal the line sums.
- **Write lock first:** capturing the delete POST with `block_statements`, the first statement is an `UPDATE` of the invoice row, and every invoice `SELECT` for the status check comes after it.
- **Losing to a finalize:** a hook at `"invoicing.admin_delete"` that finalizes the draft as an admin gives 403. The invoice and its line remain, the invoice reads `open` with its number, dates and `total`, and exactly one `invoice.finalized` row exists.
- **Draft gone before the delete:** a hook at `"invoicing.admin_delete"` that deletes the draft makes the POST redirect to `reverse("admin:index")`. Separately, a POST for an invoice id that no longer exists redirects the same way. Nothing else is deleted: other invoices, lines and audit rows are unchanged.
- **Locked database:** patching `tenancy.locking.lock_row` to raise `OperationalError("database is locked")` gives status 409 with a page containing "The invoice is being changed by another request. Try again.", and the draft and line are unchanged.

**Exercise:** `uv run pytest tests/test_admin_invoicing.py tests/test_smoke.py -q`.

Interfaces:
- Produces: `invoicing.admin.ViewOnlyAdmin(admin.ModelAdmin)`
- Produces: `invoicing.admin.InvoiceAdmin`, `invoicing.admin.LineItemAdmin`, `invoicing.admin.InvoiceSequenceAdmin`, `payments.admin.PaymentAdmin`, `payments.admin.RefundAdmin`, `payments.admin.CreditNoteAdmin`
- Consumes: Block 3: `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`
- Consumes: Block 1: `invoicing.messages.INVOICE_LOCKED: str`
- Consumes: Block 7: `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`
- Consumes: Block 6: `tests.factories.make_refund(payment=None, **kw) -> Refund`
- Consumes: Block 1: `invoicing.models.InvoiceStatus(models.TextChoices)`

Satisfies: invoicing-wiring ("Every new model is in admin"), invoice-numbering ("Numbers are never reused": Django admin refuses deleting issued records, Django admin refuses adding and changing invoicing records, Draft deleted in Django admin, Admin draft delete takes the write lock first, Admin draft delete loses to a finalize, Admin draft delete write lock not obtained in time, Single draft line cannot be deleted in Django admin)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`; block 5 (Payments with clearing settlement): `payments.models.Payment` (fields above); block 5 (Payments with clearing settlement): `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`; block 5 (Payments with clearing settlement): `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`; block 5 (Payments with clearing settlement): `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`); block 5 (Payments with clearing settlement): `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`); block 5 (Payments with clearing settlement): `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`; block 5 (Payments with clearing settlement): `tests.factories.make_payment(invoice=None, **kw) -> Payment`; block 5 (Payments with clearing settlement): `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`; block 6 (Refunds limited by their payment): `payments.models.Refund` (fields above); block 6 (Refunds limited by their payment): `invoicing.messages.REFUND_EXCEEDS_PAYMENT: str`; block 6 (Refunds limited by their payment): `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`; block 6 (Refunds limited by their payment): `payments.serializers.RefundReadSerializer` (`Meta.fields` = `("id", "organization", "payment", "amount", "reason", "created_at")`); block 6 (Refunds limited by their payment): `payments.views.RefundViewSet` at `/api/orgs/<slug>/refunds/`; block 6 (Refunds limited by their payment): `tests.factories.make_refund(payment=None, **kw) -> Refund`; block 7 (Credit notes, and the full money-movement picture): `payments.models.CreditNote` (fields above); block 7 (Credit notes, and the full money-movement picture): `invoicing.messages.CREDIT_NOTE_STATUS: str`; block 7 (Credit notes, and the full money-movement picture): `payments.services.issue_credit_note(*, invoice, amount, reason, actor) -> CreditNote`; block 7 (Credit notes, and the full money-movement picture): `payments.serializers.CreditNoteReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "reason", "created_at")`); block 7 (Credit notes, and the full money-movement picture): `payments.views.CreditNoteViewSet` at `/api/orgs/<slug>/credit-notes/`; block 7 (Credit notes, and the full money-movement picture): `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 9. Invoice list filters and a constant query count

This block delivers filtering on `GET …/invoices/` and a list whose query count does not grow with the number of invoices.

**Filter** (`invoicing/filters.py`, `InvoiceFilter(django_filters.FilterSet)`)
- `status = ChoiceFilter(choices=InvoiceStatus.choices)`
- `customer = NumberFilter(field_name="customer_id")`. A foreign or unknown id gives an empty page, not a 400.
- `issued_at = DateFromToRangeFilter(field_name="issued_at")`. This yields the `issued_at_after` and `issued_at_before` parameters, both inclusive over whole UTC days.

**Viewset**
- Set `InvoiceViewSet.filterset_class = InvoiceFilter`.
- Change `get_queryset()` to `Invoice.objects.filter(organization=self.organization).prefetch_related("lines").order_by("-id")`.

**Acceptance** (`tests/test_invoice_lists.py`)
- `?status=open&customer=<X>` lists exactly X's open invoices, from a mix of open and paid invoices for X and Y.
- `?customer=<beta customer id>` and `?customer=<unknown id>` each return 200 with `{"count": 0, "next": null, "previous": null, "results": []}`, and the two bodies are identical.
- **Date range:**
  - Invoices issued 2026-02-28, 2026-03-01, 2026-03-31 and 2026-04-01.
  - `?issued_at_after=2026-03-01&issued_at_before=2026-03-31` lists exactly the 03-01 and 03-31 invoices.
  - An invoice issued 2026-03-31T23:59:59Z is included.
- **Query count:** `django_assert_num_queries` measures `GET …/invoices/` with 1 invoice and with 10 invoices, each with lines, a payment, a refund and a credit note. Both runs use the same number of queries.

**Exercise:** `uv run pytest tests/test_invoice_lists.py -q`.

Interfaces:
- Produces: `invoicing.filters.InvoiceFilter` (`status`, `customer`, `issued_at` → `issued_at_after` / `issued_at_before`)
- Consumes: Block 1: `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`
- Consumes: Block 7: `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`
- Consumes: Block 6: `tests.factories.make_refund(payment=None, **kw) -> Refund`
- Consumes: Block 5: `tests.factories.make_payment(invoice=None, **kw) -> Payment`
- Consumes: Block 2: `tests.factories.make_line(invoice=None, **kw) -> LineItem`

Satisfies: invoicing-lists ("Invoice list filters": Filter by status and customer, Filter by a foreign or unknown customer id, Filter by issued date range; "Invoice list query count is constant")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`; block 5 (Payments with clearing settlement): `payments.models.Payment` (fields above); block 5 (Payments with clearing settlement): `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`; block 5 (Payments with clearing settlement): `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`; block 5 (Payments with clearing settlement): `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`); block 5 (Payments with clearing settlement): `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`); block 5 (Payments with clearing settlement): `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`; block 5 (Payments with clearing settlement): `tests.factories.make_payment(invoice=None, **kw) -> Payment`; block 5 (Payments with clearing settlement): `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`; block 6 (Refunds limited by their payment): `payments.models.Refund` (fields above); block 6 (Refunds limited by their payment): `invoicing.messages.REFUND_EXCEEDS_PAYMENT: str`; block 6 (Refunds limited by their payment): `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`; block 6 (Refunds limited by their payment): `payments.serializers.RefundReadSerializer` (`Meta.fields` = `("id", "organization", "payment", "amount", "reason", "created_at")`); block 6 (Refunds limited by their payment): `payments.views.RefundViewSet` at `/api/orgs/<slug>/refunds/`; block 6 (Refunds limited by their payment): `tests.factories.make_refund(payment=None, **kw) -> Refund`; block 7 (Credit notes, and the full money-movement picture): `payments.models.CreditNote` (fields above); block 7 (Credit notes, and the full money-movement picture): `invoicing.messages.CREDIT_NOTE_STATUS: str`; block 7 (Credit notes, and the full money-movement picture): `payments.services.issue_credit_note(*, invoice, amount, reason, actor) -> CreditNote`; block 7 (Credit notes, and the full money-movement picture): `payments.serializers.CreditNoteReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "reason", "created_at")`); block 7 (Credit notes, and the full money-movement picture): `payments.views.CreditNoteViewSet` at `/api/orgs/<slug>/credit-notes/`; block 7 (Credit notes, and the full money-movement picture): `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`; block 8 (Django admin: view-only invoicing records and the guarded draft delete): `invoicing.admin.ViewOnlyAdmin(admin.ModelAdmin)`; block 8 (Django admin: view-only invoicing records and the guarded draft delete): `invoicing.admin.InvoiceAdmin`, `invoicing.admin.LineItemAdmin`, `invoicing.admin.InvoiceSequenceAdmin`, `payments.admin.PaymentAdmin`, `payments.admin.RefundAdmin`, `payments.admin.CreditNoteAdmin`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 10. InvoiceSequence seeding data migration

This block delivers `invoicing/migrations/0002_seed_invoice_sequences.py`, which depends on `("invoicing", "0001_initial")`. It is a `RunPython(forward, reverse)` that uses only `apps.get_model("tenancy", "Organization")`, `apps.get_model("invoicing", "Invoice")` and `apps.get_model("invoicing", "InvoiceSequence")`.

- `forward` creates one `InvoiceSequence` for each organization without one. Its `last_number` is `max(int(number[4:]))` over that organization's non-null numbers, or 0 when it has none. Existing rows are left untouched.
- `reverse` runs `InvoiceSequence.objects.all().delete()`.

The test (new `tests/test_invoice_sequence_migration.py`) is marked `@pytest.mark.django_db(transaction=True)`. It uses `MigrationExecutor` as `tests/test_migrations.py` does:
1. migrates to `("invoicing", "0001_initial")`;
2. creates, through historical models:
   - `acme` with `INV-000001` and `INV-000007`;
   - `beta` with no invoices;
   - `gamma` with an existing sequence row;
3. migrates to `("invoicing", "0002_seed_invoice_sequences")`;
4. migrates back;
5. in `finally`, migrates to the graph's leaf nodes.

**Acceptance**
- **Forward:**
  - The test asserts the node exists in the graph, failing until the migration is added.
  - `acme` and `beta` each have exactly one row, with `last_number` 7 and 0.
  - `gamma`'s row keeps the values it had before migrating.
- **Backward:** no `InvoiceSequence` rows remain, and the invoices still exist with their numbers.
- `tests/test_migrations.py` still passes (`migrate` on an empty file, and `makemigrations --check --dry-run` reports "No changes detected").
- `uv run ruff check .` stays clean (migrations are excluded).

**Exercise:** `uv run pytest tests/test_invoice_sequence_migration.py tests/test_migrations.py -q`, then the full gate: `uv run ruff check . && uv run python manage.py check && uv run pytest -q`.

Interfaces:
- Produces: `invoicing/migrations/0002_seed_invoice_sequences.py` (`dependencies = [("invoicing", "0001_initial")]`, `RunPython(forward, reverse)`)
- Consumes: Block 3: `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`)

Satisfies: invoice-sequence-migration ("Data migration seeds InvoiceSequence rows": Forward migration seeds sequences, Backward migration removes sequences), invoicing-wiring ("Migrations agree with models")

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- Signatures from earlier blocks, to use as written: block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.InvoiceStatus(models.TextChoices)` with `DRAFT="draft"`, `OPEN="open"`, `PAID="paid"`, `VOID="void"`, `UNCOLLECTIBLE="uncollectible"`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.Invoice` (fields above; property `amount_due -> int`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.models.LineItem` (fields above; `invoice` FK `related_name="lines"`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.messages.CUSTOMER_ARCHIVED: str`, `invoicing.messages.DRAFT_ONLY: str`, `invoicing.messages.INVOICE_LOCKED: str`, `invoicing.messages.INVALID_PK: str`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.lock_invoice(invoice_id: int, *, not_found: Exception, actor=None, organization_id: int | None = None, min_role: str | None = None) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.builders.build_invoice(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.InvoiceReadSerializer` (`Meta.fields` tuple in the 22-key order above); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.serializers.LineItemReadSerializer` (`Meta.fields` = `("id", "invoice", "description", "quantity", "unit_amount", "price", "tax_rate", "subtotal", "discount", "tax", "total")`); block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.update_draft(*, invoice, data, actor) -> Invoice`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.services.delete_draft(*, invoice, actor) -> None`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `invoicing.views.InvoiceViewSet` at `GET/POST /api/orgs/<slug>/invoices/` and `GET/PATCH/DELETE /api/orgs/<slug>/invoices/<id>/`; block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): `tests.factories.make_invoice(organization=None, customer=None, **kw) -> Invoice`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.LineAmounts(NamedTuple)` with `subtotal: int`, `discount: int`, `tax: int`, `total: int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.round_half_up(value: Decimal) -> int`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.money.compute_line(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.build_line(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.builders.recalculate_totals(invoice: Invoice) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.messages.PRICE_INACTIVE: str`, `invoicing.messages.PRICE_CURRENCY_MISMATCH: str`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.add_line(*, invoice, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.update_line(*, line, data, actor) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.services.delete_line(*, line, actor) -> None`; block 2 (Invoice lines with half-up money arithmetic): `invoicing.views.LineItemViewSet` at `/api/orgs/<slug>/invoice-lines/`; block 2 (Invoice lines with half-up money arithmetic): `tests.factories.make_line(invoice=None, **kw) -> LineItem`; block 2 (Invoice lines with half-up money arithmetic): `tests.support.assert_invoice_consistent(invoice) -> None`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.models.InvoiceSequence` (`organization` OneToOne PROTECT, `last_number: PositiveIntegerField`); block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.exceptions.InvoiceStateConflict(tenancy.exceptions.Conflict)`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.messages.TRANSITION_REFUSED = "Cannot {action} an invoice with status '{status}'."`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.bump_sequence(organization_id: int) -> int`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.settle_if_due(invoice: Invoice, *, actor) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing/migrations/0001_initial.py`, regenerated to include `InvoiceSequence`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `invoicing.services.finalize_invoice(invoice: Invoice, *, actor, issued_at: datetime | None = None, require_role: str | None = None) -> Invoice`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `POST /api/orgs/<slug>/invoices/<id>/finalize/` → 200 `InvoiceReadSerializer`; block 3 (Finalize: numbering, dates, zero-total settlement and audit): `tests/concurrent_scenarios/invoicing.py` with `concurrent_finalize_two_drafts() -> dict`, `concurrent_finalize_same_draft() -> dict`, `concurrent_line_and_finalize() -> dict`; block 4 (Void and mark-uncollectible): `invoicing.services.void_invoice(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `invoicing.services.mark_uncollectible(*, invoice, actor) -> Invoice`; block 4 (Void and mark-uncollectible): `POST /api/orgs/<slug>/invoices/<id>/void/` and `POST /api/orgs/<slug>/invoices/<id>/mark-uncollectible/` → 200 `InvoiceReadSerializer`; block 5 (Payments with clearing settlement): `payments.models.Payment` (fields above); block 5 (Payments with clearing settlement): `invoicing.messages.PAYMENT_STATUS: str`, `invoicing.messages.PAYMENT_CURRENCY_MISMATCH: str`, `invoicing.messages.AMOUNT_EXCEEDS_DUE: str`; block 5 (Payments with clearing settlement): `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member") -> Payment`; block 5 (Payments with clearing settlement): `payments.serializers.PaymentReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "currency", "method", "received_at", "created_at")`); block 5 (Payments with clearing settlement): `payments.filters.PaymentFilter` (`invoice = NumberFilter(field_name="invoice_id")`); block 5 (Payments with clearing settlement): `payments.views.PaymentViewSet` at `/api/orgs/<slug>/payments/`; block 5 (Payments with clearing settlement): `tests.factories.make_payment(invoice=None, **kw) -> Payment`; block 5 (Payments with clearing settlement): `tests/concurrent_scenarios/invoicing.py` function `concurrent_payments() -> dict`; block 6 (Refunds limited by their payment): `payments.models.Refund` (fields above); block 6 (Refunds limited by their payment): `invoicing.messages.REFUND_EXCEEDS_PAYMENT: str`; block 6 (Refunds limited by their payment): `payments.services.record_refund(*, payment, amount, reason, actor) -> Refund`; block 6 (Refunds limited by their payment): `payments.serializers.RefundReadSerializer` (`Meta.fields` = `("id", "organization", "payment", "amount", "reason", "created_at")`); block 6 (Refunds limited by their payment): `payments.views.RefundViewSet` at `/api/orgs/<slug>/refunds/`; block 6 (Refunds limited by their payment): `tests.factories.make_refund(payment=None, **kw) -> Refund`; block 7 (Credit notes, and the full money-movement picture): `payments.models.CreditNote` (fields above); block 7 (Credit notes, and the full money-movement picture): `invoicing.messages.CREDIT_NOTE_STATUS: str`; block 7 (Credit notes, and the full money-movement picture): `payments.services.issue_credit_note(*, invoice, amount, reason, actor) -> CreditNote`; block 7 (Credit notes, and the full money-movement picture): `payments.serializers.CreditNoteReadSerializer` (`Meta.fields` = `("id", "organization", "invoice", "amount", "reason", "created_at")`); block 7 (Credit notes, and the full money-movement picture): `payments.views.CreditNoteViewSet` at `/api/orgs/<slug>/credit-notes/`; block 7 (Credit notes, and the full money-movement picture): `tests.factories.make_credit_note(invoice=None, **kw) -> CreditNote`; block 8 (Django admin: view-only invoicing records and the guarded draft delete): `invoicing.admin.ViewOnlyAdmin(admin.ModelAdmin)`; block 8 (Django admin: view-only invoicing records and the guarded draft delete): `invoicing.admin.InvoiceAdmin`, `invoicing.admin.LineItemAdmin`, `invoicing.admin.InvoiceSequenceAdmin`, `payments.admin.PaymentAdmin`, `payments.admin.RefundAdmin`, `payments.admin.CreditNoteAdmin`; block 9 (Invoice list filters and a constant query count): `invoicing.filters.InvoiceFilter` (`status`, `customer`, `issued_at` → `issued_at_after` / `issued_at_before`)
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->