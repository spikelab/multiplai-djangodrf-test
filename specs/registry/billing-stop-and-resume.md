## ADDED Requirements

### Requirement: S1 – killed run resumes
A run stopped after some subscriptions committed SHALL leave the database such that the next run bills only the periods still due. The test is named `test_S1_…`. It compares the result with a reference database billed by one uninterrupted run of the same data at the same `--now`.

#### Scenario: Resume after kill
- **WHEN** a run is stopped by an exception raised after the first of three due subscriptions commits, and then `run_billing` runs again with the same `--now`
- **THEN** the second run bills only the other two subscriptions, and the set of (subscription, period_start, issued_at, total) values equals the reference

### Requirement: S2 – error inside a period leaves nothing
An error inside one period's transaction SHALL leave no invoice, no audit row and no period advance for that period, and the next run SHALL bill it. The test is named `test_S2_…`. It compares the result with a reference database billed by one uninterrupted run of the same data at the same `--now`. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total) of every invoice. Invoice numbers and `created_at` are not compared, because they depend on the order in which runs handle subscriptions.

#### Scenario: Rerun bills the failed period
- **WHEN** the finalize service is patched to raise once inside a period, and then `run_billing` runs again without the patch
- **THEN** after the first run that period has no invoice, no `invoice.finalized` row, no `subscription.renewed` row and an unadvanced subscription
- **AND** after the second run, the set of (subscription, period_start, period_end, issued_at, due_at, total) values equals the reference

### Requirement: S3 – second run does nothing
A run straight after a completed run at the same `--now` SHALL create no invoice. The test is named `test_S3_…`. It compares the result with a reference database billed by one run of the same data at the same `--now`, with no second run. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total) of every invoice, together with each subscription's status, `current_period_start` and `current_period_end`. Invoice numbers and `created_at` are not compared.

#### Scenario: Immediate rerun
- **WHEN** `run_billing` completes, and then runs again with the same `--now`
- **THEN** the second run's summary reports `subscriptions_billed=0 invoices_created=0`, and the invoice count equals the count after the first run
- **AND** the set of compared values after the second run equals the reference

### Requirement: S5 – price change applies forward only
After a price change, periods billed later SHALL use the new price, and invoices issued earlier SHALL not change. The test is named `test_S5_…`. It bills the two periods after the price change with two runs, one at the end of each period. It compares the result with a reference database that has the same data and the same price change and is billed by one uninterrupted run at the later `--now`. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total, line price id, line unit_amount) of every invoice. Invoice numbers and `created_at` are not compared.

#### Scenario: Billing after a price change
- **WHEN** a subscription's first invoice exists at 1000 minor units, its price is PATCHed to a compatible price of 1500, and `run_billing` bills two further periods, one run at the end of each period
- **THEN** the first invoice still has total 1000 and the same line it had before the change (read by the test before the PATCH), and both new invoices have total 1500 and lines linked to the new price
- **AND** the set of compared values equals the reference

### Requirement: S4 – overlapping runs bill once
Overlapping runs SHALL bill each period at most once. When a period has already been invoiced elsewhere by an accepted period invoice (see "Uniqueness conflict counted as skipped"), the run SHALL count it as skipped, keep exactly one invoice for it, and move the subscription on to its later periods. When the database is locked by another run, the run SHALL count the period as skipped and a later run bills it. On SQLite only one writer can commit at a time, so the test shows both cases without two real processes: it inserts an `open` invoice of the subscription's organization, customer and currency for the period before the run, or patches the invoice insert to report a locked database. The test is named `test_S4_…`.

The reference is a database billed by one uninterrupted run of the same data at the same `--now`, with no inserted invoice and no patch. The compared values are the set of (subscription, period_start, issued_at, total) of every invoice, leaving out the skipped (subscription, period_start) pair in the inserted-invoice case. Invoice numbers and `created_at` are not compared.

#### Scenario: Losing run skips an invoiced period
- **WHEN** an `open` invoice of a due subscription's organization, customer and currency for its next period is inserted, without advancing the subscription, and then `run_billing` runs
- **THEN** the summary reports `periods_skipped=1`
- **AND** the (subscription, period_start) pair has exactly one invoice, the inserted one
- **AND** all other invoices equal the reference on the compared values, including the skipped subscription's later periods

#### Scenario: Losing run skips a locked period and a rerun bills it
- **WHEN** invoice creation for one due subscription's next period is patched to raise `OperationalError("database is locked")` once, `run_billing` runs, and then it runs again with the same `--now` without the patch
- **THEN** the first run reports `periods_skipped=1` and creates no invoice for that period
- **AND** after the second run, each (subscription, period_start) pair has exactly one invoice, and the set of compared values equals the reference
