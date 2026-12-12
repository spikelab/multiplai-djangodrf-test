# Implementation Notes

Surprises reported by the build's agents in their `SURPRISES:` / `SPEC_IMPACT:`
slots, appended as they happened. `contradicts` means the block could only be
built by doing something the spec/design does not say (or says otherwise).
These notes are the input to the end-of-build respec proposal (`respec.md`);
no spec file is edited from them automatically.

## Block 1 — Draft invoices: create, read, PATCH and DELETE under the tenant router (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  In pytest-django, `in_atomic_block` is always true because of the outer test transaction, so the spy also checks that the lock `UPDATE` ran before each `select_for_update` call. There is no `make_line` factory in this block, so the tests insert `LineItem` rows through the ORM with their amounts set.

## Block 1 — Draft invoices: create, read, PATCH and DELETE under the tenant router (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `PatchUpdateMixin` answers with the serializer it validated with, so `InvoiceViewSet` overrides `partial_update` (still going through `perform_update`) to answer in the read form. The spec's "a change to discount_percent recomputes amounts" is not done in this block, because `recalculate_totals` arrives later; `update_draft` only stores the new percentage.

## Block 2 — Invoice lines with half-up money arithmetic (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec names no error body for a negative `unit_amount`, so I pinned DRF's default `min_value=0` message. In the hook race tests, a draft finalized before the transaction is simulated by setting its status to `open` directly, because the finalize service comes in a later block. Hypothesis is not installed, so there are no property tests.

## Block 2 — Invoice lines with half-up money arithmetic (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  (1) The line serializers' `description` has a 500-character limit taken from the model field; the spec said only `CharField()`, and without the limit an over-long description would be stored and the saved line would then fail `full_clean()`. (2) The `update_line`/`delete_line` signatures carry no organization, so the services read `line.invoice.organization_id` before the hook point to pass to `lock_invoice`. (3) `update_draft` now writes `discount_percent` only when it actually changes, so a no-op discount `PATCH` no longer bumps `updated_at`. (4) `InvoiceViewSet.get_queryset` now preloads lines (`prefetch_related("lines")`), since every invoice read includes them.

## Block 2 — Invoice lines with half-up money arithmetic (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  The new mixin has to come first in the bases, ahead of DRF's `CreateModelMixin` and the project's `PatchUpdateMixin`, because both define `create`/`partial_update`. The spec's base list for `LineItemViewSet` stays intact after it.

## Block 3 — Finalize: numbering, dates, zero-total settlement and audit (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The migration test allows `0002_seed_invoice_sequences` and `0003_invoice_subscription` alongside `0001_initial`, so Blocks 10 and subscriptions-billing will not break it. The sequence-row-rebuilt test reaches `INV-000003` with three real finalizes rather than setting the number directly. The "changed terms" test changes the terms through the owner's `PATCH /api/orgs/acme/`.

## Block 3 — Finalize: numbering, dates, zero-total settlement and audit (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  The finalize service sets the invoice's `organization` to the fresh `Organization` read, so the audit call and `settle_if_due` use current data without another query. `InvoiceSequence` is not registered in Django admin yet. The admin block covers that, and the smoke system check still passes without it.

## Block 4 — Void and mark-uncollectible (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The payments app is not installed yet, so "payments and credit notes are left as recorded" is checked only through the invoice's stored amount fields, not through `Payment` or `CreditNote` rows.

## Block 5 — Payments with clearing settlement (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  Without the `payments` app, `Invoice` has no `payments` reverse relation. So `assert_invoice_consistent` checks the payment sum only when `payments` is installed, and otherwise requires `amount_paid` == 0. The rollback test patches `audit.services.record_event` on the module, so `payments/services.py` must call it through the module attribute (`from audit import services as audit_services`). `ruff format --check` lists 12 files under `tests/` (including `tests/test_payments.py`, `tests/factories.py` and `tests/concurrent_scenarios/invoicing.py`), but CI runs only `ruff check`, which passes.

## Block 5 — Payments with clearing settlement (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `invoicing.views.ReadFormMixin` defined `partial_update`, so any viewset using it got a PATCH route. On payments that route crashed instead of giving 405. I split it into `ReadFormMixin` (create only) and `ReadFormPatchMixin` (adds PATCH), used by the invoice and line viewsets. `invoicing` has no admin module yet, so I registered no Payment admin.

## Block 5 — Payments with clearing settlement (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  `Payment.organization` has `related_name="payments"`, which the spec's field list doesn't mention. I left it alone because removing it would mean a new migration.

## Block 6 — Refunds limited by their payment (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  (1) The spec doesn't say what happens when a payment is deleted between validation and the transaction. I assumed the refund gets 400 `{"payment": [Invalid pk]}` (step 3). (2) Admin registration for `Refund`, required by invoicing-wiring, is not tested here because no `admin.py` exists in `invoicing` or `payments` yet. (3) The existing `make_payment` body is not `ruff format`-clean. I left it unchanged because CI only runs `ruff check`.

## Block 6 — Refunds limited by their payment (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  (1) Instead of a separate `0002_refund` migration, I regenerated `payments/0001_initial` to include `Refund`, following the block 3 precedent for `invoicing/0001_initial`. Any existing database that already applied `payments/0001` needs rebuilding. (2) `Refund` is not yet registered in Django admin, as invoicing-wiring requires, because no `admin.py` exists in `invoicing` or `payments`. A later block has to add it.

## Block 7 — Credit notes, and the full money-movement picture (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec does not say whether `reason` may be blank; the tests require it to be present and not blank, as refunds do. The audit row's `object_type` is "creditnote" (from `_meta.model_name`). `tests/factories.py` already failed `ruff format --check` because of `make_payment`'s wrapping; left as is.

## Block 7 — Credit notes, and the full money-movement picture (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  No admin registrations exist yet for the invoicing or payments models, although the invoicing-wiring spec requires them; no test in this block covers that, so I left it alone. I regenerated payments/0001_initial.py to add CreditNote, as block 6 did for Refund, instead of adding a 0002.

## Block 7 — Credit notes, and the full money-movement picture (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  `payments/admin.py` doesn't exist, so `Payment`, `Refund` and `CreditNote` aren't registered in Django admin, which the invoicing-wiring spec requires; this block's tests don't check it.

## Block 8 — Django admin: view-only invoicing records and the guarded draft delete (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The hook installed by a test also receives finalize_invoice's own "invoicing.finalize_invoice" point, so each test hook acts only on "invoicing.admin_delete". The write-lock test accepts the invoice pk in the UPDATE either quoted or bare, because lock_row may be given the URL's string object_id rather than an int. The draft delete GET test checks the `perms_lacking` and `protected` context keys of Django 5.2's delete_view.

## Block 8 — Django admin: view-only invoicing records and the guarded draft delete (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  Django's normal post-delete redirect goes to the admin index when change permission is false, so the draft delete builds its own redirect to `admin:invoicing_invoice_changelist`. The delete reuses `invoicing.services.lock_invoice` with a private "invoice gone" exception rather than calling `lock_row` and re-reading by hand.

## Block 8 — Django admin: view-only invoicing records and the guarded draft delete (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  The draft delete locks and re-reads the invoice through `invoicing.services.lock_invoice` rather than calling `locking.lock_row(Invoice, pk)` directly as step 3 of the block text says. The behaviour and SQL order are the same, and it matches the design's single-lock-path rule.

## Block 9 — Invoice list filters and a constant query count (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  `InvoiceViewSet.get_queryset()` already uses the block's planned queryset (`prefetch_related("lines").order_by("-id")`), so `test_list_query_count_is_the_same_for_one_and_ten_invoices` passes now and is left out of RED_EXPECTED.

## Block 9 — Invoice list filters and a constant query count (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  django-filter's `DateFromToRangeFilter` adds a single form field, `issued_at`, not two. The parameter names `issued_at_after` and `issued_at_before` come from that field's widget, so the wiring test's check on form field names failed against the filter the plan specifies.

## Block 10 — InvoiceSequence seeding data migration (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The interface says `RunPython(forward, reverse)`, but the functions are named `seed_sequences` / `remove_sequences`, like the existing tenancy data migration (`fill_slugs` / `clear_slugs`). No test or module depends on the names.

## Block 1 — Fix finding afd6e7dde8 (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  I did not test a permission being revoked between the first check and the fresh read. Django's `ModelBackend` caches permissions on `request.user` for the rest of the request, so such a test would pin down caching behaviour rather than this fix.

## Block 1 — Fix finding afd6e7dde8 (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The review's suggested fix, plain `super().has_delete_permission(...)`, would have blocked every draft delete, because the parent class `ViewOnlyAdmin` always returns `False`. The fix uses `super(ViewOnlyAdmin, self)` to reach Django's model-permission check instead.
