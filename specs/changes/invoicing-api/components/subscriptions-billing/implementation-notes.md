# Implementation Notes

Surprises reported by the build's agents in their `SURPRISES:` / `SPEC_IMPACT:`
slots, appended as they happened. `contradicts` means the block could only be
built by doing something the spec/design does not say (or says otherwise).
These notes are the input to the end-of-build respec proposal (`respec.md`);
no spec file is edited from them automatically.

## Block 1 — Subscriptions app and calendar-month period arithmetic (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The project has no property-testing library (Hypothesis is not installed), so the pure functions in `periods.py` have example tests only. I also put the `INSTALLED_APPS` order check in the new test file rather than in `tests/test_settings.py`, because that existing file already passes with `subscriptions` appended after `payments`, and leaving it alone avoids changing another pre-existing test file. Concern: the layering change touches an existing test file whose topic matches no `### Requirement:` heading. The block itself asks for that change. The declaration below cites "Component leaves main green", the closest heading.

## Block 2 — Subscription model, invoice period link, view-only admin and factory (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  `make_subscription` takes `billing_anchor_day` from `current_period_start.day`, which is the UTC day because every datetime is aware UTC. In the Invoice admin test, the add and change posts don't assert a status code; the spec only requires that nothing is linked, so the test checks the database instead.

## Block 2 — Subscription model, invoice period link, view-only admin and factory (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  `make_subscription` worked out `current_period_end` even when the caller passed one, so the anchor-day-0 test failed with a `ValueError` from the period function instead of the database's `IntegrityError`. Django's generated `invoicing/0003` also had extra dependencies on `customers` and `tenancy`, which I removed to match the spec.

## Block 3 — Subscription list, retrieve and create with a finalized first invoice (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec only asks for "an error on `customer`/`price`" for another organization's records. The tests assert the exact `Invalid pk "<id>" - object does not exist.` body from the global constraints. The non-member 404 test also fails today, but only because the route is missing; it relies on the existing tenant guard. The `subscription.created` audit test checks only `data["id"]` and `data["status"]`, not the whole serializer output.

## Block 4 — Change a subscription's price with PATCH (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec leaves three things open, and the tests pick one answer for each. (1) It does not say which refusal wins when a new price both fails a subscribable rule (inactive price, inactive product, not recurring) and mismatches the current price's currency, interval or interval_count. The tests follow the block's step order, so the subscribable check comes first: an inactive EUR price sent to a USD subscription gets `{"price": ["Price is not active."]}`, not the mismatch message (`test_unsubscribable_price_gets_the_create_messages[inactive-price]`). (2) The spec says a no-op or refused PATCH leaves the subscription "unchanged". The tests take that to include `updated_at`, so a no-op must not save the row, while a valid change sets `updated_at` to the request time. (3) The audit table gives no `data` for `subscription.price_changed`. The tests expect the subscription's read form after the change (`data["price"]` is the new price id), the same serializer that create uses. The spec could state all three.

## Block 5 — Cancel a subscription immediately or at period end (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The block says the race scenario is added under tests/, so I wrote `tests/concurrent_scenarios/subscriptions.py` as test support; the module did not exist yet. The stale-instance service test uses `actor=None, require_role=None`; the spec implies this works (`require_role: str | None`, and run_billing hooks cancel through the service) but never states the null-actor case for this service outright.

## Block 5 — Cancel a subscription immediately or at period end (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The block lists `CancelSerializer` under `subscriptions/views.py`. I put it in `subscriptions/serializers.py`, where the project keeps its other subscription serializers, and the view uses it through `write_serializer_classes`. A POST with no body still gets the `default=True` (no false value from form-style input).

## Block 5 — Cancel a subscription immediately or at period end (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec puts `CancelSerializer` in `subscriptions/views.py`, but the implementation has it in `subscriptions/serializers.py` next to the other subscription serializers, and the view imports it from there. I left it there because that matches the project's layout and works the same way.

## Block 6 — `run_billing`: renew due subscriptions one guarded period at a time (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  (1) `reference_snapshot` returns the invoice snapshot together with the subscription snapshot (also available as `tests.billing_support.snapshot`), because S3 says "the invoice snapshot plus subscription_snapshot equal the reference". (2) `invoice_snapshot` accepts any `line_<column>` field, not only `line_price` and `line_unit_amount`. (3) The `REASON_PERIOD_MISMATCH` test fills `{end}` with the stored `current_period_end` (ISO), which the spec table leaves open. (4) The hook that cancels a subscription after the run listed it expects an all-zero summary line, since the run counts nothing for it. (5) `finalize_invoice` calls its own `before_transaction` hook, so every hook in these tests filters on `subscriptions.billing_period`.

## Block 6 — `run_billing`: renew due subscriptions one guarded period at a time (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  `run(*, now, stdout, stderr)` takes `stdout` because the interface requires it, but never writes to it: the command prints the summary line itself and `run` writes only the refusal lines to stderr. The `OutcomeKind` member values (lowercase strings) are my choice; the spec names only the members.

## Block 7 — Skipped periods: locked database and uniqueness conflicts (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  none. The spec doesn't say what `resolve_conflict` does when no invoice exists for the period, so no test covers that case. The test that a locked re-read counts the period once relies on the re-read calling `locking.lock_row` after the `subscriptions.billing_conflict` hook, as the block says.

## Block 7 — Skipped periods: locked database and uniqueness conflicts (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec doesn't say what `resolve_conflict` does when the invoice for the period no longer exists. I return `ADVANCED` with the current period end, so the run bills that period. `resolve_conflict`'s `now` parameter is required by the interface but isn't used. Block 6's `test_messages_and_result_types` listed the exact enum members, so it had to change once Block 7 added `ADVANCED`.

## Block 7 — Skipped periods: locked database and uniqueness conflicts (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec's `resolve_conflict` table doesn't cover a conflicting invoice that has been deleted before the re-read. The code returns `ADVANCED` with the current period end so the run goes on and bills the period, and I left that as it was.

## Block 1 — Fix finding afb9ad63c8 (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec's first-match table for "Uniqueness conflict counted as skipped" puts "current_period_start already at or past that period's start → continue from the re-read period" ahead of the refusal checks. Read literally, `resolve_conflict` on these bad rows would return `ADVANCED`. The finding asks for that early exit to be fixed, so the direct `resolve_conflict` test requires `REFUSED` with `REASON_PERIOD_MISMATCH`. The run-level conflict test passes with either fix, because after `ADVANCED` the next `bill_next_period` call refuses. The tests also set the bad rows with ORM writes, which rules out a fix that adds a database check constraint for end > start; the finding's own test recipe requires those writes to succeed. Of the listed locations, the README lines and the migration lines get no test of their own: the README already describes the required behaviour, and the migration is covered only by those ORM writes succeeding.

## Block 1 — Fix finding afb9ad63c8 (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec's first-match table for "Uniqueness conflict counted as skipped" puts "current_period_start already at or past that period's start → continue from the re-read period" before the refusal checks. Read literally, that sends these bad rows through the shortcut. Following the finding, the shortcut now applies only when the re-read period ends after it starts. I added no database check constraint, because the tests set these rows through the ORM.

## Block 1 — Fix finding afb9ad63c8 (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `unfixed-findings.md:8` still lists this finding as "not attempted" even though `06af281` fixed it. Also, the spec's first-match table for "Uniqueness conflict counted as skipped" puts the "at or past" case ahead of the refusal checks. The fix narrows that case to periods that end after they start, which the implementer has already recorded.
