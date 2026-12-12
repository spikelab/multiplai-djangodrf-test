# Respec Proposal: invoicing-api/webhooks-store

Proposed spec delta derived from `implementation-notes.md`. **Nothing here has been applied** — no requirements or design file was modified by the build. Apply it deliberately (or fold it into the next change) using the ADDED/MODIFIED/REMOVED delta format.

## ADDED Requirements

_None proposed._

## MODIFIED Requirements

### Requirement: Fresh clone passes every check
The check SHALL run on a fresh clone of the head of the webhooks-store branch, the commit that merges, not on a fresh clone of `main` after the merge. That head SHALL be taken after the build's last commit, including the pipeline's own commit and every refactor, review-fix and respec commit. Until the build has made its last commit, the check SHALL NOT be run and the report SHALL NOT be produced.

On that fresh clone, dependencies SHALL first be installed with `uv sync`. That install step is the only step allowed to use the network: it may download from the package index or use a uv cache already filled in the container. After it, `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run` SHALL all pass without Docker, a database server or outbound network access. The app and its test run SHALL open no outbound connection.

The verification report SHALL record the SHA of the branch-head commit it checked. The report SHALL be written outside the repository, for example to `<tmp>/verification.md`, and SHALL NOT be committed to the branch it verifies, because committing it would move the head away from the SHA it names. The report is valid for the merge only while the branch head equals that SHA. If any commit lands on the branch after the checked SHA, the report no longer counts, and the check SHALL be run again on a fresh clone of the new head.

A fresh-clone check of `main` after the merge is outside this build: it is done by the whole-repo review before the `base-v1` tag. The report SHALL NOT claim a result for `main` after the merge.

#### Scenario: All commands pass
- **WHEN** `uv sync` has run on a fresh clone of the head of the webhooks-store branch, and then each of the five commands is run with network services unavailable and `UV_OFFLINE=1` set
- **THEN** each exits 0, `pytest -q` reports no failures or errors, and `makemigrations --check --dry-run` prints `No changes detected`

#### Scenario: Report names the checked commit and makes no post-merge claim
- **WHEN** the verification report is produced for the five commands
- **THEN** it states the SHA of the webhooks-store branch head the fresh clone was made from
- **AND** it states no result for a fresh clone of `main` after the merge, and notes that this check is done by the whole-repo review before the `base-v1` tag

#### Scenario: Report is produced after the last build commit and is not committed
- **WHEN** the build's pipeline commit, refactor passes and review-fix passes have all been committed, and the verification report is then produced
- **THEN** the SHA in the report equals the branch head at the time of the merge
- **AND** the report file is outside the repository, and `git status` on the branch shows no new or changed file from producing it

#### Scenario: A later commit makes the report stale
- **WHEN** a verification report names SHA `X`, and a further commit then lands on the webhooks-store branch so that its head is no longer `X`
- **THEN** that report does not count for the merge, and the check is run again on a fresh clone of the new head, producing a report that names the new head's SHA

_Motivated by:_ Block 6 (implementer), SPEC_IMPACT `clarify`: "The verification report has to check the commit that merges, with nothing committed after it. That commit doesn't exist yet: this change is uncommitted, and the pipeline's commit plus the refactor and fix passes will move the head. So the report has to be written after the pipeline's last commit." Supported by Block 6 (test_writer): "The verification report (fresh clone, five commands, cloc, <tmp>/verification.md) is a post-implementation step and has no test in this file." The existing text requires the report to name "the commit that merges", but it does not say when that commit is fixed or where the report lives. If the report were committed, it would move the head it names.

### Requirement: One pending delivery per active subscribed endpoint
`record_event` from `tenancy-core` SHALL be extended so that every audited event with one of the 13 event types creates exactly one `WebhookDelivery` for each endpoint that belongs to the event's organization, has `active = true`, and lists the event type in `event_types`. A new delivery SHALL have `status = pending`, `attempts = 0`, `last_error = ""` and `next_attempt_at` equal to the time it was created. Inactive endpoints, endpoints not subscribed to the type, and endpoints of other organizations SHALL get no delivery. Fan-out SHALL apply to events from API requests, membership changes and `manage.py run_billing`.

#### Scenario: Each of the 13 event types fans out
- **WHEN** for each of the 13 event types a test sets up two active endpoints subscribed to it, one inactive endpoint subscribed to it, one active endpoint subscribed only to a different type, and one active subscribed endpoint in another organization, then triggers the event through the action that produces it
- **THEN** exactly one pending delivery with `attempts = 0` exists for each of the two active subscribed endpoints, and none exists for the other three endpoints

#### Scenario: Refund event is produced on a partly paid invoice
- **WHEN** for `refund.created` the test's setup finalizes an invoice with a total of 1000, records a payment `p` of 500 on it, and the triggering action refunds 50 of `p`
- **THEN** the refund is accepted, the invoice is still `open`, and each of the two active endpoints subscribed to `refund.created` has exactly one pending `refund.created` delivery
- **AND** the amounts are a fixture choice: any payment below the invoice total and any refund no larger than that payment meet this scenario

#### Scenario: run_billing renewals fan out
- **WHEN** `manage.py run_billing` bills one period of a subscription in an organization with one active endpoint subscribed to `subscription.renewed`
- **THEN** that endpoint has exactly one pending `subscription.renewed` delivery for the period

#### Scenario: Organization with no endpoints
- **WHEN** an audited event is recorded in an organization that has no webhook endpoints
- **THEN** the audit row is written and the `WebhookDelivery` table row count is unchanged

_Motivated by:_ Block 1 (test_writer), SPEC_IMPACT `clarify`: "The spec leaves the amount of the pre-recorded payment `p` open; I used 500 on the 1000 invoice so the refund of 50 is valid and the invoice stays open." The proposal records the fixture so the next build does not have to choose again. It also states the constraint that matters: the refund must be valid, and the invoice must not be fully settled. The payment `p` is named in the build's scenario detail, not in the requirement text above, so the scenario uses that name.

### Requirement: Exponential backoff on failure
`record_attempt(delivery, ok=False, error=<text>)` on a `pending` delivery SHALL increment `attempts` by 1, set `last_error` to `<text>`, and set `next_attempt_at` to the call time plus 2^(n−1) minutes, where n is the new `attempts` value: 1, 2, 4, 8 and 16 minutes. When `error` is `None` or omitted, `last_error` SHALL be set to the empty string `""`. For failures 1 to 4, the delivery SHALL stay `pending`. On failure 5, the delivery SHALL become `failed`, with `next_attempt_at` set to the call time plus 16 minutes. This follows the backoff use case: `next_attempt_at` moves 1, 2, 4, 8 and then 16 minutes later, and the delivery reads `failed` after the fifth failure. A `failed` delivery accepts no further attempts; only redeliver makes it `pending` again.

This is the confirmed product decision for failure 5. The use case states that a failed delivery keeps `next_attempt_at` 16 minutes after the fifth failure, so the value is kept and not cleared; the plan's earlier default of clearing it is replaced by this rule. On a `failed` delivery, `next_attempt_at` only records when the next attempt would have been due under the schedule. It schedules nothing: `record_attempt` refuses the delivery (see S6) until redeliver resets it.

#### Scenario: Five failures follow the schedule
- **WHEN** with the clock frozen at time T a test calls `record_attempt(ok=False, error="timeout n")` five times on one pending delivery, re-reading it from the database after each call
- **THEN** after calls 1 to 4 the delivery is `pending` with `attempts` 1, 2, 3, 4, `next_attempt_at` T+1, T+2, T+4, T+8 minutes and `last_error` `timeout 1` to `timeout 4`; after call 5 it is `failed` with `attempts = 5`, `next_attempt_at` T+16 minutes and `last_error = "timeout 5"`

#### Scenario: Success after earlier failures
- **WHEN** a pending delivery with `attempts = 2` gets `record_attempt(ok=True)`
- **THEN** it is `succeeded` with `attempts = 3` and `next_attempt_at` null

#### Scenario: Failure with no error text
- **WHEN** a pending delivery whose `last_error` is `"timeout"` gets `record_attempt(ok=False, error=None)`
- **THEN** the stored delivery is `pending` with `attempts` raised by 1 and `last_error = ""`

_Motivated by:_ Block 2 (test_writer): "For a failure with no error text (`error=None`) I chose to require `last_error == ""`, which matches the design's `error or ""`." The agent marked this `SPEC_IMPACT: none` because the design already says it. The spec itself only covers `error=<text>`, though, and a test now pins the `None` case. Writing it into the requirement keeps the spec and the tests in agreement.

### Requirement: Create a webhook endpoint
An admin or owner SHALL create an endpoint with `url` and `event_types`. The client MAY also send `active`. When `active` is omitted it SHALL default to `true`. The server SHALL set `organization` from the URL slug and SHALL ignore any `organization` or `signing_secret` value the client sends.

#### Scenario: Endpoint is created in the caller's organization
- **WHEN** an admin of organization `acme` posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "organization": <id of another org>}` to `/api/orgs/acme/webhook-endpoints/`
- **THEN** the response is 201, the stored endpoint belongs to `acme`, and `active` is `true`

#### Scenario: Endpoint created inactive
- **WHEN** an admin posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "active": false}` to `/api/orgs/<slug>/webhook-endpoints/`
- **THEN** the response is 201 with `active` false, and the stored endpoint has `active` false
- **AND** exactly one new `webhook_endpoint.created` audit row exists for it, with from_state null and to_state `inactive`

#### Scenario: Invalid URL is refused
- **WHEN** an admin posts an endpoint with `url` set to `not a url`
- **THEN** the response is 400 with body `{"url": ["Enter a valid URL."]}` and no endpoint is created

_Motivated by:_ Block 5 (test_writer): "The spec names no test for … create with `active: false`. I added a test for each, following the design text." The audit table in "Webhook state changes are audited" already gives `inactive` as a `to_state` for `webhook_endpoint.created`. That value can only occur if create accepts `active`, but this requirement lists only `url` and `event_types`. The proposal states that `active` is accepted. The agent marked the note `none`.

## REMOVED Requirements

_None proposed._

## Notes considered and not proposed
- Block 1 (test_writer): "`ruff format --check` already reports pre-existing formatting drift in `tests/factories.py` …" — Pre-existing tool state. CI runs only `ruff check`, and the spec does not require `ruff format`. No contract change.
- Block 2 (test_writer): "tests/concurrent_scenarios/__init__.py existed before this block … The network-import `ast` scan passes before the build" — These are notes about the test layout and a rule that already held. "Nothing is sent" is unchanged.
- Block 2 (implementer): "`race_calls` and `tests/concurrent_scenarios/webhooks.py` were already written by the test pass" — Division of work between passes. No spec impact.
- Block 5 (test_writer): added a test for "a PATCH whose endpoint is deleted after `get_object()` (step 3)" — Step 3 of "Edit and deactivate an endpoint without touching existing deliveries" already specifies the 404, and admin delete of a delivery-less endpoint makes it reachable. A scenario would be welcome, but it means restating that whole long requirement for no change in behavior. Left for a human to add if wanted.
- Block 5 (test_writer): added a test for "PUT doing full validation" — This is a real gap: the spec does not say which fields a PUT requires or which body a missing field gets. The note does not quote the error body the test pins, and I will not invent one. Recommend a human add a PUT scenario that quotes the test's expected body, for example for an omitted `url`.
- Block 5 (test_writer): in the create lock-order test, "no `SELECT` of `webhooks_webhookendpoint` is expected … any endpoint `SELECT` comes after the lock `UPDATE`" — The scenario's "every `SELECT` … of the endpoint made for the checks" already allows zero endpoint reads on create. No change needed.
- Block 5 (refactorer): "`update_endpoint` adds `.select_related("organization")` …" — A query optimization that changes no result.
- Block 6 (test_writer): "The organization-delete-refused scenario and the API's scheme-less URL refusal already pass" — These tests pin existing behavior and the spec already states it.
- Block 6 (implementer): "`cloc` is not installed, so the size will be `not measured`." — "Measured app size" already covers this case: no install attempt, mark `not measured`, quote the error, and make no 3,000-line claim. No change.
- Block 6 (refactorer): "The '`organization` read-only once added' code is repeated in five admin classes across four apps … A shared mixin would remove that" — A refactoring idea outside this change. It does not change behavior.
- Block 6 (review fix): `.gitleaks.toml` skipping `generic-api-key` for `specs/changes/*/components/*/reviews/*.json` — No requirement in this change governs secret scanning, so this is not a spec delta for webhooks-store. However, it is an unspecified repository-wide config change that narrows a secret-scan rule for a path pattern. A human should review it under the pipeline's or repository's own policy rather than accept it silently with this change.
