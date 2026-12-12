# Plan: Stored webhook endpoints and deliveries with retry state, and final build verification

> File: webhooks-store.md · Date: 2026-12-11

**Objective** — Store webhook endpoints and one pending delivery per subscribed endpoint for every audited event, with retry state, backoff and redelivery and without sending anything, then verify the finished build against the overall Done means.

## Context

- This is component D. It covers plan item 7, Stop and resume row S6, interview answer Q5's event list, and assumption I1. It also runs the final verification, including the 3,000-line count.
- It depends on:
  - `tenancy-core`, for R20, R1, R11, R12, and `record_event` with its `data`;
  - `invoices-payments` and `subscriptions-billing`, whose events it fans out.
- Row owned here: R18.

## Outcome

**Models**

- The app `webhooks` is added (R1).
- `WebhookEndpoint`: organization, url, event_types, active, signing_secret.
- `WebhookDelivery`: endpoint, event_type, payload JSON, status (`pending`, `succeeded` or `failed`), attempts, next_attempt_at, last_error.

**Event types**

- Event types are a fixed list of 13 audited actions, and each type name is the same as the action it reports:
  - invoices: `invoice.finalized`, `invoice.paid`, `invoice.voided`, `invoice.marked_uncollectible`;
  - money: `payment.created`, `refund.created`, `credit_note.created`;
  - subscriptions: `subscription.created`, `subscription.renewed`, `subscription.canceled`;
  - memberships: `membership.created`, `membership.updated`, `membership.deleted`.
- Every other audit action, including the webhook audit actions, is written to the audit log only and produces no deliveries. It is not an event type. Adding an audit action elsewhere does not change this list.
- An endpoint listing an unknown type gets 400.

**Fan-out**

- `record_event` is extended so that every audited event creates one pending delivery per active endpoint of the organization that is subscribed to its type.
- The deliveries are written in the same transaction as the audit row. This covers `run_billing` and membership changes too.
- The payload is `{type, created_at, organization: <slug>, data: <the event's read serializer output>}`.
- Editing or deactivating an endpoint affects only future events. Existing deliveries are kept.

**Signing secret**

- It is generated with `secrets` when the endpoint is created and is returned only in the create response.
- No later read, list or update response includes it.

**`record_attempt(delivery, ok, error)`**

- On a pending delivery, it increments `attempts`.
- On success, it sets the delivery `succeeded`.
- On failure, it sets `last_error` and schedules `next_attempt_at` with exponential backoff.
- After 5 failed attempts, the delivery is `failed`.
- S6: calling it on a delivery that is already `succeeded` or `failed` raises an error and leaves the delivery unchanged.
- **Confirmed product decision:** failure n = 1–5 sets next_attempt_at = now + 2^(n−1) minutes (1, 2, 4, 8, 16 minutes). Failures 1–4 leave the delivery `pending`; failure 5 sets `failed` and keeps next_attempt_at at now + 16 minutes rather than clearing it.
  - This replaces the earlier default of clearing next_attempt_at on failure 5, and was confirmed before specs were written.
  - On a `failed` delivery, next_attempt_at only records when the next attempt would have been due. It schedules nothing: `record_attempt` refuses the delivery (S6) until redeliver resets it.

**Redeliver**

- `POST …/webhook-deliveries/<id>/redeliver/` (admin and above) resets a failed delivery to `pending` with `attempts` at 0.
- Redelivering a delivery that is not failed gets 409. This is a default; the inputs do not say.

**Access** (R18, I1)

- Admins and owners can manage endpoints and read endpoints and deliveries, including payloads and `last_error`.
- Deliveries are read-only, apart from the redeliver action.
- Members and viewers get 403. Non-members get 404 (R20).
- The app sends no HTTP: there is no sender, and the endpoint url is only stored.

**Admin and factories**

- Both models are registered in admin (R12). Factories are added.

**Final verification**

- `cloc --include-lang=Python` runs over the app directories, with tests and migrations excluded, and must report at least 3,000 lines of code.
- If an honest build falls short, the work stops and reports the count, and no scope or padding is added.

## Constraints / out of scope

- No outbound HTTP, no sender, no background worker, no Celery.
- No resume behaviour beyond row S6.
- No new runtime dependency.

## Done means

1. On a fresh clone, all of these pass: `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run`.
2. For each of the 13 event types, a test triggers the event and finds exactly one pending delivery per active subscribed endpoint, with the payload form above. An inactive or unsubscribed endpoint gets none.
3. A test shows that a failure after `record_event` rolls back both the audit row and its deliveries.
4. The create response contains the signing secret. GET, list and PATCH responses do not.
5. A backoff test records five failures and asserts each `next_attempt_at` and the final `failed` status, using the confirmed schedule: T+1, T+2, T+4 and T+8 minutes while `pending`, then `failed` with next_attempt_at kept at T+16 minutes.
6. `test_S6_…` calls `record_attempt` on a succeeded delivery and on a failed one. Each call raises, and status, attempts, next_attempt_at and last_error are unchanged.
7. Redelivering a failed delivery leaves it `pending` with attempts 0. Editing or deactivating an endpoint leaves its existing deliveries listed.
8. Member and viewer get 403 on both webhook viewsets, and a non-member gets 404.
9. The `cloc` output line shows at least 3,000 lines of Python app code, or the shortfall is reported with the count.
10. A pass/fail table lists each overall Done-means command, run from a fresh clone of the webhooks-store branch head (its SHA recorded), with the output line that proves it. The fresh-clone check of `main` after the merge is done by the whole-repo review before `base-v1`.
