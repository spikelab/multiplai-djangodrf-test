## ADDED Requirements

### Requirement: run_billing command entry point
`manage.py run_billing [--now <ISO datetime>]` SHALL be provided as a management command of the `subscriptions` app. R22 (`main()` in `manage.py`) stays as it is and dispatches the command. Without `--now`, the run uses `django.utils.timezone.now()`. A `--now` value with no offset is read as UTC. A value that cannot be parsed raises `CommandError("Invalid --now value: <value>")`, and nothing is billed.

#### Scenario: Command runs with --now
- **WHEN** `call_command("run_billing", "--now", "2027-03-01T00:00:00Z")` runs
- **THEN** it completes without error and bills against that time

#### Scenario: Naive --now is UTC
- **WHEN** `run_billing --now 2027-03-01T00:00:00` runs
- **THEN** it bills exactly the periods that `--now 2027-03-01T00:00:00Z` would bill

#### Scenario: Invalid --now
- **WHEN** `run_billing --now yesterday` runs
- **THEN** it raises `CommandError` with message `Invalid --now value: yesterday`, and the invoice count the test read beforehand is unchanged

### Requirement: Renew due subscriptions
For each `active` subscription whose `current_period_end` ≤ now and whose `cancel_at_period_end` is false, the run SHALL do the following, then repeat until `current_period_end` > now, giving one invoice per missed period:

1. Create and finalize the invoice for the next period (the period starting at `current_period_end`) at the subscription's current price, with `issued_at` = that period's start. The run passes a null acting user to the finalize service, since a management command has no requesting user.
2. Advance `current_period_start` and `current_period_end` to that period.
3. Record `subscription.renewed`.

Subscriptions that are not yet due, or that are `canceled`, are not touched.

The run SHALL bill a due subscription as usual in each of these cases, which can arise after the subscription was created:
- Its customer has been archived. The archived-customer refusal of `invoices-payments` applies to invoices and subscriptions created through the API, not to renewals of an existing subscription. To stop billing that customer, an admin cancels the subscription.
- Its price, or that price's product, has been deactivated. Deactivation only stops new subscriptions and price changes onto that price or product. To change or stop the billing, an admin PATCHes the subscription's price or cancels the subscription. The renewal invoice's line is created by this component, not through the `…/invoice-lines/` API, and SHALL link the deactivated price with its `unit_amount`. The active-price rule of `invoices-payments` ("Adding lines to a draft") applies only to lines created through the `…/invoice-lines/` API, so it does not refuse this line.

Before billing a period, the run SHALL check the following on the fresh read of "One transaction per subscription period":
- The subscription's price is `recurring`, with an `interval` of `month` or `year` and an `interval_count` of at least 1.
- Its price and its customer belong to the subscription's organization.
- Its `billing_anchor_day` is between 1 and 31.
- Its `current_period_end` is the end the period rules give for a period starting at `current_period_start`.

Neither the API nor Django admin can make a subscription fail these checks. The API never makes such a subscription, and Django admin cannot add or change a subscription. Under the operator-admin rule of `tenancy-core`, every field of a price except `active` is read-only on the Django admin `Price` change page, and the `organization` of a customer, product or price is read-only on its change page, so staff cannot change a subscribed price's `type`, `interval`, `interval_count`, `currency` or `unit_amount`, or move a subscribed price or customer to another organization, in admin. A subscription can come to fail these checks only through code outside the API and Django admin that writes the rows directly, such as the Django shell. For a subscription that fails any check, the run SHALL write nothing for it: no invoice, no period advance and no audit row. It SHALL write one line to stderr, `run_billing: subscription <id> not billed: <reason>`, leave the subscription out of every count in the summary, and go on with the next subscription. Such a subscription does not end the run. A later run checks it again. Until the rows are corrected, every run leaves the subscription unbilled, and this shows only as that stderr line on each run. A due subscription with `cancel_at_period_end` set is canceled under "Cancel at period end during the run" without these checks, since no period is billed.

Each renewal bills the currency and `unit_amount` of the price on the period's fresh read. Because a price's fields other than `active` cannot change after creation, through the API or in Django admin, a renewal bills the same currency and `unit_amount` as every earlier period on that price, and invoices already issued keep the amounts on their lines.

#### Scenario: Three periods behind
- **WHEN** a monthly subscription whose current period ends 2027-02-15T00:00:00Z is billed with `--now 2027-04-20T00:00:00Z`
- **THEN** exactly three new invoices exist, with `period_start` 2027-02-15, 2027-03-15 and 2027-04-15 and `issued_at` equal to each one's `period_start`. The subscription's current period is now 2027-04-15 to 2027-05-15.

#### Scenario: Catch-up matches on-time billing
- **WHEN** one subscription is billed once at a time three periods late, and an identical subscription is billed by three runs, each at the moment its period ends
- **THEN** both sets of invoices have the same `period_start`, `period_end`, `issued_at`, `due_at`, line description and totals

#### Scenario: Not yet due
- **WHEN** a subscription's `current_period_end` is after `--now`
- **THEN** the run creates no invoice for it, and its period fields are unchanged

#### Scenario: Canceled subscription untouched
- **WHEN** a subscription with status `canceled` and a past `current_period_end` is in the database
- **THEN** the run creates no invoice for it

#### Scenario: Archived customer still billed
- **WHEN** a due subscription's customer is archived after the subscription was created, and `run_billing` runs past its `current_period_end`
- **THEN** the run completes, the subscription gets one new finalized invoice for its next period and its period advances
- **AND** the summary reports that subscription in `subscriptions_billed` and `periods_skipped=0`

#### Scenario: Deactivated price and product still billed
- **WHEN** a due subscription's price and that price's product are both deactivated after the subscription was created, and `run_billing` runs past its `current_period_end`
- **THEN** the subscription gets one new finalized invoice whose line is linked to that price with its `unit_amount`, and its period advances
- **AND** the summary reports `periods_skipped=0`

#### Scenario: Subscription that breaks the period rules is not billed
- **WHEN** two subscriptions are due, the test sets the first one's `price` through the ORM to a one-off price of the same organization, and `run_billing` runs past both `current_period_end` values
- **THEN** the run completes without raising, and the first subscription has no new invoice, no new audit row and the period fields the test read before the run
- **AND** stderr contains exactly one line beginning `run_billing: subscription <first id> not billed:`
- **AND** the second subscription is billed, and the summary reports `subscriptions_billed=1` and `periods_skipped=0`

#### Scenario: Subscription with a mismatched period end is not billed
- **WHEN** a due monthly subscription with `billing_anchor_day` 15 has its `current_period_end` set through the ORM to a day other than the 15th, and `run_billing` runs past it
- **THEN** the run completes without raising, the subscription has no new invoice and the period fields the test set, and stderr contains one `run_billing: subscription <id> not billed:` line for it

#### Scenario: Django admin cannot stop or reprice a subscription's billing
- **WHEN** a due subscription's first invoice has total 1000 on a monthly `USD` price with `interval_count` 1, a superuser posts the Django admin change form of that price with `type` `one_off`, `interval` `year`, `interval_count` 3, `currency` `EUR` and `unit_amount` 1200, and the change form of the subscription's customer with `organization` set to another organization, and `run_billing` then runs past the subscription's `current_period_end`
- **THEN** a fresh read before the run shows the price's fields and the customer's organization as the test read them before the posts
- **AND** the run bills the subscription with one new invoice of total 1000 in `USD`, with a line of `unit_amount` 1000 linked to that price, and its period advances
- **AND** stderr contains no `run_billing: subscription <id> not billed:` line for it, and the first invoice still has total 1000 and the line the test read before the posts

### Requirement: Cancel at period end during the run
When a due `active` subscription has `cancel_at_period_end` set, the run SHALL set its status to `canceled`, record `subscription.canceled` and create no invoice. Its period fields stay as they were.

#### Scenario: Canceled at the next run with no invoice
- **WHEN** a subscription canceled with `at_period_end` true is billed with `--now` after its `current_period_end`
- **THEN** its status reads `canceled`, its invoice count matches the count the test read before the run, and the summary reports 1 subscription canceled

### Requirement: One transaction per subscription period
Each period billed or canceled SHALL run inside its own `transaction.atomic` block, under the shared rule for guarded changes in "SQLite stays the database" of `tenancy-core`. The block SHALL first take SQLite's write lock with an update to the subscription's row that leaves its values unchanged. Only then SHALL it re-read the subscription, and make every check against that fresh read, never against an instance read earlier in the run. The checks are: its status, whether its `current_period_end` is still ≤ now, `cancel_at_period_end`, its current price, and the checks in "Renew due subscriptions". `select_for_update` is not used, because it takes no lock on SQLite. For a billed period, the invoice, its `invoice.finalized` audit row (written by the finalize service with a null actor), the period advance and the `subscription.renewed` row are committed together or not at all. For a period-end cancel, the status change and the `subscription.canceled` row are committed together or not at all.

The fresh read decides what the period does. A run that waited for the lock therefore acts on the state the other writer committed:
- If the subscription is now `canceled`, the run writes nothing for it, counts nothing for it, and goes on with the next subscription.
- If its `current_period_start` is already at or past the start of the period the run was about to bill, another writer has billed that period. The run writes nothing for that period, counts it as skipped, and continues from the re-read period.
- Otherwise the period is billed, or canceled at period end, as stated above, using the price and `cancel_at_period_end` of the fresh read.

The write lock serializes each period with API changes to the subscription and with other runs. The (`subscription`, `period_start`) unique constraint stays as a second guard against double billing (see "Uniqueness conflict counted as skipped"). If the database reports that it is locked (`django.db.OperationalError` whose message contains `database is locked`) anywhere in a period's work, including when the write lock cannot be taken within SQLite's busy timeout, the run SHALL roll back that period, count it as skipped, leave the subscription unadvanced, and go on with the next subscription. A later run bills that period.

"Anywhere in a period's work" includes the writes the `invoices-payments` finalize service makes, such as its `InvoiceSequence` update. The finalize service reports a locked database to `run_billing` only as a `django.db.OperationalError` whose message contains `database is locked`, which it passes on unchanged, as `invoices-payments` states. That is the only error from the finalize service that counts as a locked-database skip. The 409 response `The invoice is being changed by another request. Try again.` of `invoices-payments` applies only to API requests; `run_billing` writes no HTTP response. Every other error from the finalize service, including its 409 transition refusals such as `Cannot finalize an invoice with status '<status>'.`, rolls back the current period and ends the run with that error, as stated in "Uniqueness conflict counted as skipped"; periods already committed stay committed.

#### Scenario: Write lock is taken before the re-read
- **WHEN** a test captures the SQL of `run_billing` billing one period of one due subscription with `CaptureQueriesContext`
- **THEN** the first statement after the period's transaction begins is an `UPDATE` of the subscription's row
- **AND** every `SELECT` of the subscription made for the period's checks comes after that `UPDATE`

#### Scenario: Subscription canceled after the run listed it
- **WHEN** a subscription is due, and a hook the test installs in `run_billing` cancels it through the cancel service with `at_period_end` false after the run lists due subscriptions and before that subscription's period transaction starts
- **THEN** the run completes, creates no invoice for it and writes no `subscription.renewed` row for it, and the subscription reads `canceled`
- **AND** exactly one `subscription.canceled` row exists for it, and the summary reports `subscriptions_billed=0` and `periods_skipped=0`

#### Scenario: Period billed by another writer after the run listed it
- **WHEN** a subscription is one period behind, and a hook the test installs in `run_billing` bills that period through the run's period service after the run lists due subscriptions and before that subscription's period transaction starts
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** that period has exactly one invoice and one `subscription.renewed` row, and the subscription's period has advanced once

#### Scenario: Earlier periods survive a later failure
- **WHEN** a subscription is two periods behind and the finalize service is patched to raise on the second period
- **THEN** after the run, the first period's invoice, its `invoice.finalized` row, its `subscription.renewed` row and the advanced period are committed
- **AND** the second period has no invoice, no `invoice.finalized` row and no `subscription.renewed` row

#### Scenario: Locked database skips the period
- **WHEN** two subscriptions are due, and invoice creation for the first one's next period is patched to raise `OperationalError("database is locked")` once
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** the first subscription has no invoice for that period and the period fields the test read before the run
- **AND** the second subscription is billed
- **AND** a second run at the same `--now`, without the patch, bills the first subscription's period and reports `periods_skipped=0`

#### Scenario: Locked database inside the finalize service skips the period
- **WHEN** two subscriptions are due, and the finalize service's `InvoiceSequence` update for the first one's next period is patched to raise `OperationalError("database is locked")` once
- **THEN** the run completes without raising and reports `periods_skipped=1`
- **AND** the first subscription has no invoice, no `invoice.finalized` row and no `subscription.renewed` row for that period, and the period fields the test read before the run
- **AND** the second subscription is billed
- **AND** a second run at the same `--now`, without the patch, bills the first subscription's period and reports `periods_skipped=0`

#### Scenario: Transition refusal from the finalize service ends the run
- **WHEN** a subscription is due, and the finalize service is patched to raise its transition refusal for that subscription's next period, as it does for `Cannot finalize an invoice with status 'open'.`
- **THEN** the run raises that error instead of counting a skip
- **AND** that period has no invoice, no `invoice.finalized` row and no `subscription.renewed` row, and the subscription keeps the period fields the test read before the run

### Requirement: Uniqueness conflict counted as skipped
If inserting a period's invoice raises `IntegrityError` on the (`subscription`, `period_start`) constraint, the run SHALL roll back that period's transaction and count the period as skipped. In a new transaction, it SHALL then take SQLite's write lock with an update to the subscription's row that leaves its values unchanged, and only then re-read the subscription and the existing invoice for that period. This re-read follows the same fresh-read rules as a period under "One transaction per subscription period", never acting on an instance read earlier in the run. The period stays counted as skipped once in every case below, and the first case that applies decides what the run does:

- If the subscription is now `canceled`, the run writes nothing for it and goes on with the next subscription.
- If the subscription's `current_period_start` is already at or past that period's start, the run continues from the re-read period.
- If the subscription's `cancel_at_period_end` is now set, the run cancels it under "Cancel at period end during the run": it sets status `canceled`, records `subscription.canceled`, counts it in `subscriptions_canceled`, and leaves its period fields as they were. It does not advance the period.
- If the subscription fails a check in "Renew due subscriptions", the run writes nothing for it, writes the stderr line that requirement gives, does not advance it, and goes on with the next subscription.
- If the existing invoice is not an accepted period invoice (defined below), the run writes nothing for the subscription and does not advance it. It writes one line to stderr, `run_billing: subscription <id> not billed: invoice <invoice id> for period <period_start> cannot be used`, and goes on with the next subscription. Later runs meet the same conflict and report it the same way until an operator resolves it.
- Otherwise the run SHALL take the existing invoice as that period's invoice. It advances `current_period_start` and `current_period_end` to that period without creating or changing any invoice, and records `subscription.renewed`.

An accepted period invoice belongs to the subscription's organization and customer, has the currency of the subscription's current price, and has status `open`, `paid` or `uncollectible`. A draft or a void invoice is not accepted, because a draft can still be deleted and a void invoice bills nothing.

An invoice for a period whose subscription has not advanced can only come from code outside `run_billing`, the API and Django admin, such as the Django shell: `run_billing` commits each invoice together with its period advance, the invoice API ignores the subscription link fields, and Django admin shows them read-only (see "Invoices link to a subscription period").

When the run continues from the re-read period or advances past the existing invoice, it then goes on repeating for that subscription until `current_period_end` > now, so later due periods are billed and `cancel_at_period_end` applies. Later runs therefore never meet the same conflict again for a period the run has advanced past. Any other error, apart from a locked database, rolls back the current period and ends the run with that error; periods already committed stay committed.

#### Scenario: Period already invoiced elsewhere
- **WHEN** subscription S is two periods behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted outside `run_billing` while S's period has not advanced, and the run reaches S
- **THEN** the run completes and reports 1 period skipped
- **AND** that period still has exactly one invoice, the one inserted before the run, with the number and total the test read before the run
- **AND** S's period has advanced past that period, S's second due period has one new invoice, and other due subscriptions in the same run are billed

#### Scenario: Later runs are not stuck
- **WHEN** after that run, `run_billing` runs again at a `--now` one period later
- **THEN** it bills exactly S's next period with one new invoice and reports `periods_skipped=0`

#### Scenario: Unusable existing invoice is not taken
- **WHEN** four subscriptions are each one period behind, and through the ORM the test inserts for each one's next period, without advancing it, a draft invoice, a void invoice, an `open` invoice of another customer of the same organization, and an `open` invoice in another currency, and then `run_billing` runs
- **THEN** the run completes without raising and reports `periods_skipped=4`
- **AND** each of the four subscriptions keeps the period fields the test read before the run, has no new invoice and no new `subscription.renewed` row, and each inserted invoice keeps the status, number and total the test read before the run
- **AND** stderr contains one line beginning `run_billing: subscription <id> not billed: invoice` for each of the four subscriptions

#### Scenario: Subscription canceled between the conflict and the re-read
- **WHEN** subscription S is one period behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S, and a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` false after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** S reads `canceled` with the period fields the test read before the run, and no `subscription.renewed` row exists for S

#### Scenario: Cancel scheduled between the conflict and the re-read
- **WHEN** subscription S is one period behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S, and a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` true after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1` and `subscriptions_canceled=1`
- **AND** S reads `canceled` with the period fields the test read before the run, one `subscription.canceled` row with a null actor exists for S, and no `subscription.renewed` row exists for S

### Requirement: Summary line
The run SHALL write exactly one summary line to stdout in this form:

`run_billing: subscriptions_billed=<n> invoices_created=<n> subscriptions_canceled=<n> periods_skipped=<n>`

`subscriptions_billed` counts the distinct subscriptions that got at least one invoice in the run. `periods_skipped` counts the periods skipped because of a uniqueness conflict, a locked database, or a period found already billed on the fresh read.

#### Scenario: Summary counts
- **WHEN** a run bills one subscription for two periods and one subscription for one period, cancels one subscription at period end, and skips one period
- **THEN** stdout contains exactly one line `run_billing: subscriptions_billed=2 invoices_created=3 subscriptions_canceled=1 periods_skipped=1`
