# Deferred spec issues: invoicing-api/invoices-payments

Older requirements problems a `pm-spec revise` found and did not cause. buildme moves them into spec-issues.md before this component's first build, then `/multiplai-pm:pm-spec revise invoicing-api` fixes them.

## RV-B1: [component `invoices-payments`, finding 1] The line rules give only lower bounds: `quan...

[component `invoices-payments`, finding 1] The line rules give only lower bounds: `quantity` is an integer of at least 1, and `unit_amount` is a non-negative integer. No upper bound is given for either, or for the amounts computed from them (subtotal = quantity × unit_amount, and the invoice sums). SQLite stores integers as 64-bit values, and the model fields and serializers in the code add no maximum. A line whose quantity × unit_amount goes past that range, for example quantity 10^10 with unit_amount 10^10, therefore fails when it is saved and the request gets a 500. No requirement says what such a value gets, so a builder must guess. It could be a 400 with some message, a fixed cap, or nothing at all. Fix: State the largest allowed `quantity` and `unit_amount`, or the largest line and invoice total. Also state the 400 body a request gets when it goes past that limit, on line create, line edit and a discount_percent change. A line amount that cannot be stored must never give a 500.

Places: components/invoices-payments/specs.md (invoice-drafts: Adding lines to a draft); invoicing/builders.py (build_line / recalculate_totals (no bound on quantity × unit_amount); invoicing/serializers.py LineItemUpdateSerializer (quantity and unit_amount have no max_value))

Severity: major
Finding: RV-B1
Raised by: revise 7fe92eecc2b3

## RV-B2: [component `invoices-payments`, finding 2] The spec says that on a price-linked line a...

[component `invoices-payments`, finding 2] The spec says that on a price-linked line a `unit_amount` the client sends 'SHALL be ignored' (create), or is 'ignored, without an error' (edit without `price`, and edit that sets another price). It does not say what happens when that ignored value is itself invalid, such as -1 or "abc". One reading is that the value is ignored with no error, which gives 200 or 201. The other is that field validation still runs, which gives 400 `Ensure this value is greater than or equal to 0.`. The code validates first and returns 400. Catalog settles the same question for price PATCH explicitly, and the line rules do not, so builders and test writers will differ. Fix: State whether a `unit_amount` that the price rule ignores is still validated. Either say such a value is ignored even when it is not a valid non-negative integer, or say it is validated first and give the 400 body. Add a scenario with an invalid value on a price-linked line.

Places: components/invoices-payments/specs.md (invoice-drafts: Adding lines to a draft); invoicing/serializers.py (LineItemUpdateSerializer.unit_amount (IntegerField(min_value=0) validated before the price rule applies))

Severity: major
Finding: RV-B2
Raised by: revise 7fe92eecc2b3
