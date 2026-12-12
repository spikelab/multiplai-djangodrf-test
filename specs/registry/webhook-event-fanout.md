## ADDED Requirements

### Requirement: Webhook delivery model and registration
The `webhooks` app SHALL define `WebhookDelivery` with these fields: `endpoint`, `event_type`, `payload` (JSON), `status` (`pending`, `succeeded` or `failed`), `attempts` (integer), `next_attempt_at` (nullable datetime) and `last_error` (text). The model SHALL be registered in Django admin. Deliveries SHALL be view-only in Django admin: the admin SHALL offer no add, change or delete for `WebhookDelivery`, so that a delivery's `status`, `attempts`, `next_attempt_at` and `last_error` change only through `record_attempt` and redeliver. `tests/factories.py` SHALL gain a plain-function factory for it.

#### Scenario: Delivery is visible in admin
- **WHEN** a superuser opens the `WebhookDelivery` changelist in Django admin
- **THEN** the response is 200 and lists deliveries of every organization

#### Scenario: Delivery cannot be added, changed or deleted in admin
- **WHEN** a superuser sends GET to the `WebhookDelivery` add page, posts the change form of a pending delivery with `status` `succeeded`, and posts the confirmation of that delivery's delete page
- **THEN** each response is 403
- **AND** the delivery still exists with the `status`, `attempts`, `next_attempt_at` and `last_error` the test read before the requests

### Requirement: One pending delivery per active subscribed endpoint
`record_event` from `tenancy-core` SHALL be extended so that every audited event with one of the 13 event types creates exactly one `WebhookDelivery` for each endpoint that belongs to the event's organization, has `active = true`, and lists the event type in `event_types`. A new delivery SHALL have `status = pending`, `attempts = 0`, `last_error = ""` and `next_attempt_at` equal to the time it was created. Inactive endpoints, endpoints not subscribed to the type, and endpoints of other organizations SHALL get no delivery. Fan-out SHALL apply to events from API requests, membership changes and `manage.py run_billing`.

#### Scenario: Each of the 13 event types fans out
- **WHEN** for each of the 13 event types a test sets up two active endpoints subscribed to it, one inactive endpoint subscribed to it, one active endpoint subscribed only to a different type, and one active subscribed endpoint in another organization, then triggers the event through the action that produces it
- **THEN** exactly one pending delivery with `attempts = 0` exists for each of the two active subscribed endpoints, and none exists for the other three endpoints

#### Scenario: run_billing renewals fan out
- **WHEN** `manage.py run_billing` bills one period of a subscription in an organization with one active endpoint subscribed to `subscription.renewed`
- **THEN** that endpoint has exactly one pending `subscription.renewed` delivery for the period

#### Scenario: Organization with no endpoints
- **WHEN** an audited event is recorded in an organization that has no webhook endpoints
- **THEN** the audit row is written and the `WebhookDelivery` table row count is unchanged

### Requirement: Delivery payload form
Each delivery's `payload` SHALL be `{"type": <event type>, "created_at": <ISO 8601 time of the audit row>, "organization": <organization slug>, "data": <the audit row's data>}`, and its `event_type` SHALL equal `payload["type"]`. `data` SHALL be the same snapshot that `record_event` in `tenancy-core` stores in the audit row's `data`, taken under the rules stated there. For a delete event such as `membership.deleted`, that snapshot is the object's read serializer output as it was just before the delete, captured inside the same transaction, and the audit row's `object_id` is the deleted object's id; for every other event it is the read output after the change. The delivery SHALL NOT take its own, separate snapshot.

#### Scenario: Payload for a finalized invoice
- **WHEN** an admin finalizes an invoice in organization `acme` that has one active endpoint subscribed to `invoice.finalized`
- **THEN** the delivery's payload has exactly the keys `type`, `created_at`, `organization` and `data`; `type` is `invoice.finalized`; `organization` is `acme`; `created_at` equals the audit row's timestamp; and `data` equals the invoice read serializer output for that invoice after finalizing

#### Scenario: Payload for a deleted membership
- **WHEN** an owner removes a membership in an organization with an endpoint subscribed to `membership.deleted`, and the test captured that membership's read serializer output just before the delete
- **THEN** the delivery's `data` equals the captured output, including the membership's `id`, and equals the `data` of the `membership.deleted` audit row
- **AND** that audit row's `object_id` equals the deleted membership's id

### Requirement: Deliveries share the audit row's transaction
Deliveries SHALL be written in the same database transaction as the audit row they belong to. If the transaction rolls back, neither the audit row nor its deliveries SHALL remain.

#### Scenario: Failure after record_event rolls back both
- **WHEN** a test calls `record_event` for `invoice.paid` inside `transaction.atomic()` in an organization with one subscribed active endpoint, then raises an exception before the block ends
- **THEN** after the exception, the audit table and the `WebhookDelivery` table have the same row counts the test captured before the block

### Requirement: Nothing is sent
The `webhooks` app SHALL contain no code that opens a network connection or sends HTTP. An endpoint's `url` SHALL only be stored.

#### Scenario: Fan-out with network blocked
- **WHEN** the test suite patches `socket.socket.connect` to raise, then triggers every event type with subscribed endpoints and calls `record_attempt`
- **THEN** no call to the patched `connect` is made and the deliveries are created and updated as specified
