## ADDED Requirements

### Requirement: Data migration seeds InvoiceSequence rows
An `invoicing` data migration SHALL create one `InvoiceSequence` row for every organization that lacks one. Each new row's `last_number` SHALL be the highest numeric part of the invoice numbers that organization has already used, or 0 when it has none, so that the next finalize assigns the number after it. The migration SHALL use `apps.get_model` only and SHALL have a reverse function that deletes `InvoiceSequence` rows.

#### Scenario: Forward migration seeds sequences
- **WHEN** a test migrates to the step before the data migration, then uses historical models to create:
  - organization `acme` with invoices numbered `INV-000001` and `INV-000007`
  - organization `beta` with no invoices
  - organization `gamma` that already has a sequence row

  and then migrates forward
- **THEN** `acme` and `beta` each have exactly one sequence row
- **AND** `acme`'s row has `last_number` 7 and `beta`'s row has `last_number` 0
- **AND** `gamma`'s sequence row has the values the test read before migrating forward

#### Scenario: Backward migration removes sequences
- **WHEN** the same test migrates back to the step before the data migration
- **THEN** no `InvoiceSequence` rows remain
- **AND** the invoices the test created still exist with their numbers
