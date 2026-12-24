# Capability: customer-csv-import

## ADDED Requirements

### Requirement: Import customers through the API
The system SHALL import customers of one organization from CSV text posted as `{"csv": "<text>"}` to `/api/orgs/<slug>/customers/import/`. The first line is the header `name,email`. A row is matched to an existing customer of that organization by email, regardless of case. The answer counts the rows as `created`, `updated` or `unchanged`.

#### Scenario: New customers are created
- **WHEN** a member posts a CSV with two rows whose emails no customer of the organization has
- **THEN** the answer is 200 with `created` 2, `updated` 0 and `unchanged` 0, and the customer list holds both

#### Scenario: The same file twice changes nothing
- **WHEN** a member posts the same valid two-row CSV a second time
- **THEN** the second answer is 200 with `created` 0, `updated` 0 and `unchanged` 2, and the customer list holds each customer once

#### Scenario: A new name updates the customer with that email
- **WHEN** a customer has the email `ana@example.com` and a member posts a row with the email `ANA@Example.com` and another name
- **THEN** the answer is 200 with `created` 0, `updated` 1 and `unchanged` 0, and that customer has the new name

#### Scenario: A viewer may not import
- **WHEN** a viewer posts a valid CSV
- **THEN** the answer is 403 and no customer is created

### Requirement: An import is all or nothing
The system SHALL save no row of a file that has any invalid row. A row is invalid when its name is empty, its email is not an email address, its email is already on an earlier row of the file regardless of case, or its email is that of an archived customer. Errors name the line in the file, counting the header as line 1.

#### Scenario: One bad row saves nothing
- **WHEN** a member posts a CSV whose line 2 is valid and whose line 3 has the email `not-an-email`
- **THEN** the answer is 400, its `errors` list has one entry with `line` 3, and the customer of line 2 is not in the customer list

#### Scenario: An email repeated in the file
- **WHEN** a member posts a CSV whose lines 2 and 3 have the emails `bo@example.com` and `BO@example.com`
- **THEN** the answer is 400, its `errors` list has one entry with `line` 3, and no customer is created

#### Scenario: An archived customer's email
- **WHEN** a member posts a CSV whose line 2 has the email of an archived customer
- **THEN** the answer is 400, its `errors` list has one entry with `line` 2, and that customer stays archived with its old name

#### Scenario: A file saved by a spreadsheet
- **WHEN** a member posts a CSV that starts with a byte order mark and has CRLF line ends, with one new row
- **THEN** the answer is 200 with `created` 1

### Requirement: Import customers from the command line
The system SHALL offer `python manage.py import_customers <slug> <file.csv>`, with the same rules. It prints `created=<n> updated=<n> unchanged=<n>` on standard output. With `--dry-run` it prints the same line and saves nothing.

#### Scenario: The command imports a file
- **WHEN** an operator runs the command for an existing organization with a file of two new customers
- **THEN** it exits 0 and standard output holds `created=2 updated=0 unchanged=0`

#### Scenario: A dry run saves nothing
- **WHEN** an operator runs the command with `--dry-run` on a file of two new customers, and then runs it again without `--dry-run`
- **THEN** the second run exits 0 and its standard output holds `created=2 updated=0 unchanged=0`

#### Scenario: An unknown organization
- **WHEN** an operator runs the command with the slug `no-such-org`
- **THEN** it exits 1 and standard error holds `no-such-org`

#### Scenario: A bad row on the command line
- **WHEN** an operator runs the command with a file whose line 3 has the email `not-an-email`
- **THEN** it exits 1, standard error holds `line 3`, and a later run with only the file's valid row holds `created=1`
