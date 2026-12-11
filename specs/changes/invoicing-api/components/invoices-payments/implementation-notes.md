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
