## ADDED Requirements

### Requirement: Invoice list filters
`GET …/invoices/` SHALL accept these filters, which combine with AND:
- `status`
- `customer` (an id)
- `issued_at_after` and `issued_at_before` (dates, both inclusive)

The `customer` filter is matched only among the organization's own customers. A `customer` value that is the id of another organization's customer, or an id that no customer has, SHALL get 200 with `count` 0, null `next` and `previous`, and an empty `results` list. Both cases get the same response, and it never lists another organization's invoices. The tenancy-core rule that refuses a foreign related id with 400 `Invalid pk` covers ids sent in a request body, not query parameters; this 200 empty list is a default chosen here.

#### Scenario: Filter by status and customer
- **WHEN** `acme` has open and paid invoices for customers X and Y, and a viewer requests `?status=open&customer=<X id>`
- **THEN** the response lists exactly X's open invoices

#### Scenario: Filter by a foreign or unknown customer id
- **WHEN** `acme` and `beta` each have a customer with one invoice, and a viewer of `acme` requests `GET /api/orgs/acme/invoices/?customer=<beta customer id>`, and separately `?customer=<an id that no customer has>`
- **THEN** each response is 200 with `count` 0, null `next` and `previous`, and an empty `results` list
- **AND** the two response bodies are identical

#### Scenario: Filter by issued date range
- **WHEN** invoices were issued on 2026-02-28, 2026-03-01, 2026-03-31 and 2026-04-01, and a viewer requests `?issued_at_after=2026-03-01&issued_at_before=2026-03-31`
- **THEN** the response lists exactly the invoices issued on 2026-03-01 and 2026-03-31

### Requirement: Invoice list query count is constant
The invoice list SHALL load related rows with `select_related` and `prefetch_related`, so that its query count does not grow with the number of invoices.

#### Scenario: Same query count for 1 and 10 invoices
- **WHEN** a test measures `GET …/invoices/` with `django_assert_num_queries` for 1 invoice, and again for 10 invoices, each with lines, payments, refunds and credit notes
- **THEN** both requests run the same number of queries
