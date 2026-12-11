## Unfixed review findings

Accepted review findings that buildme left unfixed, each with the reason.

- Block 1 (Draft invoices: create, read, PATCH and DELETE under the tenant router): [Minor] The PATCH lock-order test sends only `discount_percent`, so the customer re-read that `update_draft` makes when the customer changes is never captured. The spec's 'every SELECT of the ... customer ... comes after that UPDATE' therefore has no test for draft PATCH. The code itself is correct: `_invoiceable_customer` runs inside the atomic block after `lock_invoice`. To close the gap, add a parametrized case that PATCHes `{"customer": other.pk}` and include `customers_customer` in `reads`. (`tests/test_invoice_drafts.py:749`) — not attempted (raised by the review after the kept fix; one fix pass per block)
