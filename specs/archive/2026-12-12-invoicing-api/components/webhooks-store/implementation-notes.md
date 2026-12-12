# Implementation Notes

Surprises reported by the build's agents in their `SURPRISES:` / `SPEC_IMPACT:`
slots, appended as they happened. `contradicts` means the block could only be
built by doing something the spec/design does not say (or says otherwise).
These notes are the input to the end-of-build respec proposal (`respec.md`);
no spec file is edited from them automatically.

## Block 1 — Webhooks app and fan-out: one pending delivery per active subscribed endpoint (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec leaves the amount of the pre-recorded payment `p` open; I used 500 on the 1000 invoice so the refund of 50 is valid and the invoice stays open. `ruff format --check` already reports pre-existing formatting drift in `tests/factories.py` (in `make_payment`); I left it alone because CI runs only `ruff check`.

## Block 2 — `record_attempt`: success, exponential backoff and the S6 refusal (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  tests/concurrent_scenarios/__init__.py existed before this block. I only appended `race_calls` to it and changed none of its existing lines. The network-import `ast` scan passes before the build, because the existing code already holds that rule, so it is not in RED_EXPECTED. For a failure with no error text (`error=None`) I chose to require `last_error == ""`, which matches the design's `error or ""`.

## Block 2 — `record_attempt`: success, exponential backoff and the S6 refusal (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  `race_calls` and `tests/concurrent_scenarios/webhooks.py` were already written by the test pass, so this block needed only the three app modules.

## Block 5 — Webhook endpoint API: create with a one-time secret, read, PUT and PATCH (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The spec names no test for a PATCH whose endpoint is deleted after `get_object()` (step 3), for PUT doing full validation, or for create with `active: false`. I added a test for each, following the design text. In the lock-order test for create, no `SELECT` of `webhooks_webhookendpoint` is expected inside the block, because create only inserts. The test requires a membership `SELECT` there, and requires that any endpoint `SELECT` comes after the lock `UPDATE`.

## Block 5 — Webhook endpoint API: create with a one-time secret, read, PUT and PATCH (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  `update_endpoint` adds `.select_related("organization")` to the fresh re-read the spec gives. This changes no results; it only saves the extra query when `fresh.organization` is passed to `record_event`.

## Block 6 — Operator admin for webhooks, and the final build verification report (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The organization-delete-refused scenario and the API's scheme-less URL refusal already pass, because PROTECT and DRF's URLField already behave that way; both tests pin existing behavior. The verification report (fresh clone, five commands, cloc, <tmp>/verification.md) is a post-implementation step and has no test in this file.

## Block 6 — Operator admin for webhooks, and the final build verification report (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The verification report has to check the commit that merges, with nothing committed after it. That commit doesn't exist yet: this change is uncommitted, and the pipeline's commit plus the refactor and fix passes will move the head. So the report has to be written after the pipeline's last commit. In this worktree, ruff, the system check, migrate and makemigrations all pass. `cloc` is not installed, so the size will be `not measured`.

## Block 6 — Operator admin for webhooks, and the final build verification report (refactorer)
- SPEC_IMPACT: none
- SURPRISES:
  The "`organization` read-only once added" code is repeated in five admin classes across four apps (customers, catalog, tenancy, webhooks). A shared mixin would remove that, but it is outside this block's scope.

## Block 6 — Operator admin for webhooks, and the final build verification report (review fix)
- SPEC_IMPACT: none
- SURPRISES:
  gitleaks' `generic-api-key` rule matched reviewer prose and a quoted commit SHA in buildme's generated review records (`reviews/block-06-round-*.json`), none of them a credential. The first answer, a `.gitleaksignore` pinned to file and line, broke whenever a record was regenerated and needed a new entry for every review round. It is replaced by `.gitleaks.toml`, which extends the default rules and skips only `generic-api-key`, only for `specs/changes/*/components/*/reviews/*.json`. Every other rule still scans those files, and test fakes keep the inline `gitleaks:allow` comments. The spec asks for none of this. It exists only so the repository's secret scan passes on the review artifacts the pipeline commits.

## Block 1 — Fix finding 018b1687ef (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec doesn't say what a PUT without `active` should do. I assumed it keeps the stored value, which is what JSON does today and what the finding describes. Under that assumption, `default=True` on the serializer field would be a regression for inactive endpoints, so the guard test pins it down.

## Block 1 — Fix finding 018b1687ef (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `catalog/serializers.py` has the same flaw, outside this PR. `ProductSerializer` and `PriceSerializer` build `active` from the model's `BooleanField(default=True)`, so DRF gives it `required=False` with no default. A form-encoded product or price create without `active` therefore stores `active=False`. That code belongs to tenancy-core, which is not in this PR's diff, so I left it alone; it needs its own follow-up.
