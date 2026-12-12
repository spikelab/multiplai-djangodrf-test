# Use cases: who this change is for

## Personas

### Organization owner
- **Who they are:** The person who runs a small business and keeps its billing in one organization on this API. They were given a user account by the platform operator and hold the `owner` role.
- **The job they are doing:** Keeping control of who can act on the organization's billing, and setting the payment terms that every invoice uses.
- **The constraint they are under:** No signup or invite flow exists. They can add only people who already have an account. The organization must always keep at least one owner, so they cannot hand off or leave carelessly. The slug in every URL is fixed once it is set.

### Billing admin
- **Who they are:** A finance lead in the same business. They hold the `admin` role and run day-to-day billing decisions.
- **The job they are doing:**
  - Maintaining the product and price catalogue.
  - Finalizing, voiding and writing off invoices.
  - Issuing refunds and credit notes.
  - Running customer subscriptions.
  - Watching webhook delivery records.
  - Bringing members and viewers on and off the team.
- **The constraint they are under:** Prices cannot be edited after creation, only replaced. They cannot add, remove or change admins or owners, and they cannot raise their own role. Nothing is ever sent to a webhook URL, so delivery records are all they have to go on.

### Billing clerk
- **Who they are:** A staff member with the `member` role who handles incoming customer work and money as it arrives.
- **The job they are doing:** Adding and updating customers, drafting invoices line by line, and recording payments against invoices.
- **The constraint they are under:** They cannot finalize, void or write off an invoice, issue refunds or credit notes, or touch subscriptions. Once an invoice leaves draft, its lines are locked.

### Outside bookkeeper
- **Who they are:** An external accountant given the `viewer` role so they can close the books each month.
- **The job they are doing:** Reading invoices, payments, refunds, credit notes, customers and subscriptions, and reconciling the totals.
- **The constraint they are under:**
  - They are read-only.
  - They cannot see the audit log, webhook endpoints or webhook deliveries.
  - The figures they read must add up exactly, because they cannot ask anyone to rerun the arithmetic.

### API integrator
- **Who they are:** A developer writing the client program that the business's staff use. The program talks to the API with a token.
- **The job they are doing:** Authenticating, paging through lists, filtering, and sending writes that the server validates.
- **The constraint they are under:** Authentication is by token only, there is no session login, and the API serves JSON only, with no browsable HTML API. Fields the server computes cannot be set by the client.

### Platform operator
- **Who they are:** The person who runs the deployment in a container with SQLite, no database server, no Celery or Redis, and no network services.
- **The job they are doing:**
  - Creating user accounts through Django admin or `createsuperuser`.
  - Running `manage.py run_billing` on a schedule so subscriptions get invoiced.
- **The constraint they are under:** The batch can be killed partway through, run late, run twice, or overlap with another run. They have no queue or external scheduler to protect them.

### Benchmark maintainer
- **Who they are:** The person who runs review and build tools against changes to this repository and relies on it as a correct, well-tested target.
- **The job they are doing:** Confirming from a fresh clone that every check passes, that the stop-and-resume behaviour is proven by named tests, and that the app is large enough to be a realistic target.
- **The constraint they are under:** There is no Docker, no database server and no outbound HTTP. If the work is split into PRs A–D, each PR must leave `main` green. Padding to reach 3,000 lines is not allowed.

## Use cases

- Organization owner wants to add an existing user to the organization by username and role so that the user's token immediately returns the organization's data, without any invite to accept.
- Organization owner wants to add, remove and change the role of admins so that the membership list shows the new roles and the audit log records each change.
- Organization owner wants removing or demoting the last owner to be refused so that the request returns 400 and the membership list still shows an owner.
- Organization owner wants to change the organization's `name` and `payment_terms_days` so that the next invoice finalized shows a `due_at` that is `issued_at` plus the new number of days.
- Organization owner wants the organization's slug to stay fixed through the API so that every URL their staff and integrations use keeps working.
- Organization owner wants users of other organizations to be unable to reach their data so that any request to their slug from a non-member returns 404, the same response as a slug that does not exist.
- Billing admin wants to create products and one-off or recurring prices so that staff can pick them when drafting invoices and creating subscriptions.
- Billing admin wants to change an amount by creating a new price and deactivating the old one so that invoices already issued still show the old amount.
- Billing admin wants to finalize a draft invoice so that it shows status `open`, the organization's next number (`INV-000001`, then `INV-000002` and so on, never reused), and server-set `issued_at` and `due_at`.
- Billing admin wants finalizing an invoice with no lines to be refused so that the request returns 400 and the invoice stays a draft.
- Billing admin wants any transition outside the allowed states to be refused so that, for example, voiding a paid invoice returns 409 and the invoice is unchanged.
- Billing admin wants to void an open or uncollectible invoice that already has partial payments so that the invoice reads `void`, its payments and credit notes are still listed, and any new payment or credit note on it returns 400.
- Billing admin wants to mark an open invoice uncollectible and still record a late payment on it so that the invoice moves to `paid` once `amount_due` reaches 0.
- Billing admin wants to refund a payment on an open, paid, uncollectible or void invoice so that the refund is listed, `amount_refunded` rises, and the invoice's status and `amount_due` do not change.
- Billing admin wants refunds that exceed a payment's amount to be refused so that the request returns 400 and the payment's total refunded never exceeds what was paid.
- Billing admin wants to issue a credit note on an open invoice so that `amount_credited` rises, `amount_due` falls, and the invoice reads `paid` if `amount_due` reaches 0.
- Billing admin wants a credit note larger than `amount_due`, or one on an invoice that is not open, to be refused so that the request returns 400 and the invoice is unchanged.
- Billing admin wants a line linked to a price in another currency to be refused so that the request returns 400 and every invoice shows one currency for all its lines and payments.
- Billing admin wants to create a subscription for a customer on a recurring price so that the subscription shows its first period and the first period's invoice appears already finalized.
- Billing admin wants to switch a subscription to another active recurring price with the same currency and interval so that the next billed invoice shows the new amount and earlier invoices keep the old one.
- Billing admin wants a price switch with a different currency, interval or `interval_count` to be refused so that the request returns 400 and the subscription keeps its current price.
- Billing admin wants to cancel a subscription at period end so that the subscription shows `cancel_at_period_end` set, keeps its current invoice as it is, and reads `canceled` with no new invoice after the next billing run.
- Billing admin wants to cancel a subscription immediately so that it reads `canceled` at once and its current period's invoice is left as it was.
- Billing admin wants cancelling an already canceled subscription to be refused so that the request returns 409.
- Billing admin wants to add, remove and change the role of members and viewers so that the membership list reflects the change at once.
- Billing admin wants attempts to change an admin's or owner's membership, or to raise their own role, to be refused so that the membership list is unchanged.
- Billing admin wants to read the audit log newest first and filter it by object type and id so that they can see who moved a given invoice or subscription from which state to which, and when.
- Billing admin wants to create a webhook endpoint for chosen event types so that the signing secret is shown once in the create response and never appears in any later read.
- Billing admin wants to see each webhook delivery's event type, payload, status, attempts, `next_attempt_at` and `last_error` so that they can tell which events are pending, succeeded or failed.
- Billing admin wants to redeliver a failed webhook delivery so that it reads `pending` again with attempts at 0.
- Billing admin wants editing or deactivating a webhook endpoint to affect only future events so that deliveries already listed for it are still there afterwards.
- Billing clerk wants to create and edit customers so that they appear in the customer list and can be filtered by email.
- Billing clerk wants a second customer with the same email in different letter case to be refused so that the request returns 400 and the organization keeps one customer per email.
- Billing clerk wants to archive a customer so that the customer drops out of the customer list unless `?include_archived=true` is given.
- Billing clerk wants a new invoice or subscription for an archived customer to be refused so that the request returns 400.
- Billing clerk wants to draft an invoice with lines, quantities, tax rates and a discount percent so that the invoice shows a subtotal, discount, tax and total that equal the sums of each line's amounts, each rounded half up to a whole minor unit.
- Billing clerk wants to add, edit and remove lines on a draft invoice, or delete the draft, so that the invoice reflects the change before it is sent to the customer.
- Billing clerk wants line changes on an invoice that is no longer a draft to be refused so that an issued invoice's lines never change.
- Billing clerk wants to record a partial payment so that the invoice's `amount_paid` rises and `amount_due` falls by the payment amount.
- Billing clerk wants to record the payment that clears the balance so that the invoice reads `paid` in the same response cycle.
- Billing clerk wants a payment larger than `amount_due`, on an invoice that is not open or uncollectible, or in another currency, to be refused so that the request returns 400 and the invoice is unchanged.
- Billing clerk wants attempts to finalize, void, refund or credit to be refused for their role so that the invoice and its amounts are unchanged.
- Outside bookkeeper wants to read invoices, payments, refunds, credit notes, customers, products, prices and subscriptions so that every read succeeds with their viewer token.
- Outside bookkeeper wants to filter invoices by status, customer and issued date range so that a month's invoices can be pulled in one list.
- Outside bookkeeper wants each invoice to show `amount_paid`, `amount_credited`, `amount_refunded` and `amount_due` so that `amount_due` always equals the total minus paid minus credited.
- Outside bookkeeper wants to read the membership list and the organization's settings so that they know who holds which role and what payment terms apply.
- Outside bookkeeper wants every write they attempt to be refused so that nothing in the organization changes under their account.
- Outside bookkeeper wants the audit log, webhook endpoints and webhook deliveries to be closed to their role so that requests for them are refused.
- API integrator wants to exchange a username and password at `POST /api/auth/token/` for a token so that requests carrying that token succeed and requests without it are refused.
- API integrator wants every list endpoint to page at 50 results so that each response shows a count, next and previous links, and no more than 50 items.
- API integrator wants server-set fields (organization, number, status, totals, amounts, timestamps) to be read-only so that values the client sends for them are not applied and the response shows the server's values.
- API integrator wants the API to answer in JSON only so that a request from a browser gets JSON and never the browsable HTML API.
- Platform operator wants to create user accounts through Django admin or `createsuperuser` so that owners and admins can then add those users to their organizations by username.
- Platform operator wants to run `manage.py run_billing` on a schedule so that each run prints one summary line with the counts of subscriptions billed, invoices created, subscriptions canceled and periods skipped.
- Platform operator wants a second run straight after the first to do nothing (S3) so that it reports 0 billed and the invoice count does not change.
- Platform operator wants a run after an outage, or with `--now`, to catch up (S1) so that a subscription several periods behind gets exactly one invoice per missed period.
- Platform operator wants catch-up invoices to be dated by their own periods so that each shows `issued_at` equal to its `period_start` and matches the invoice an on-time run would have made.
- Platform operator wants a run killed partway through to be safe to rerun (S1, S2) so that the next run bills only the periods still due and the invoices match those of a run that never stopped.
- Platform operator wants two runs that overlap to bill each period once (S4) so that each period has exactly one invoice and the losing run reports that period as skipped.
- Platform operator wants subscriptions anchored on the 31st to bill on the last day of shorter months so that their periods read 28 or 29 February and then 31 March.
- Benchmark maintainer wants a fresh clone to pass `manage.py check`, `migrate` on an empty SQLite file, `pytest -q` and `ruff check .` so that the verification table shows a pass for each command, with the output line that proves it.
- Benchmark maintainer wants `makemigrations --check --dry-run` to report no changes so that the models and migrations are known to agree.
- Benchmark maintainer wants each data migration (slug backfill, `InvoiceSequence` seeding) to have forward and backward tests so that those tests pass on a database migrated to the step before.
- Benchmark maintainer wants the stop-and-resume tests to be named S1 to S6 so that each row's test can be found by its id and shows a pass that compares the result with a run that never stopped.
- Benchmark maintainer wants tests for every role row, every allowed and refused invoice transition, each half-up rounding rule, and the cross-organization 404 on every tenant viewset so that the test report lists each one as passing.
- Benchmark maintainer wants a failed webhook attempt to back off so that the delivery shows `next_attempt_at` 1, 2, 4, 8 and then 16 minutes later, and reads `failed` after the fifth failure, with `next_attempt_at` set to 16 minutes after that fifth failure.
- Benchmark maintainer wants recording an attempt on a delivery that has already succeeded or failed to be refused (S6) so that the delivery's status and attempts read the same before and after.
- Benchmark maintainer wants each split PR (A–D) to leave `main` green when it merges so that CI passes on each PR's head and a fresh clone of `main` passes every check after the merge.
- Benchmark maintainer wants the finished build to be measured honestly so that `cloc` reports at least 3,000 lines of Python app code, or the shortfall is reported with the count and no scope or padding is added.
- Benchmark maintainer wants the app to run without Docker, a database server or outbound network access so that the full test suite passes inside the container with network services unavailable.
