# Deferred spec issues: invoicing-api/tenancy-core

Older requirements problems a `pm-spec revise` found and did not cause. buildme moves them into spec-issues.md before this component's first build, then `/multiplai-pm:pm-spec revise invoicing-api` fixes them.

## RV-B16: [component `tenancy-core`, finding 1] This requirement gives two rules for an OPTIONS r...

[component `tenancy-core`, finding 1] This requirement gives two rules for an OPTIONS request. One says safe methods (GET, HEAD, OPTIONS) with no declared minimum default to `viewer`. The other says a method a route does not offer is checked against the viewset's write minimum. OPTIONS is never a declared action on any route, so it falls under both rules. The code applies the second one (`required_role` returns `write_min_role()` when the action is None). So a viewer's OPTIONS on customers or products gets 403, and an owner's OPTIONS on the organization needs the owner role, which goes against the 'OPTIONS defaults to viewer' sentence. For the audit log the result also depends on which rule wins: OPTIONS is either open to viewers or closed below admin. Fix: State which minimum role an OPTIONS request needs on each tenant route. Either remove OPTIONS from the 'safe methods default to viewer' list and say it follows the methods-not-offered rule, or say OPTIONS is always answered at the route's read minimum. Add a scenario for a viewer's OPTIONS on customers and on the audit log.

Places: components/tenancy-core/specs.md (tenant-access: Role ranks and per-action minimum role); tenancy/viewsets.py (TenantViewSetMixin.required_role)

Severity: major
Finding: RV-B16
Raised by: revise 7fe92eecc2b3

## RV-B17: [component `tenancy-core`, finding 2] The price PATCH rule says any PATCH 'that sets `a...

[component `tenancy-core`, finding 2] The price PATCH rule says any PATCH 'that sets `active` to true' gets 400. Read literally, `{"active": true}` on a price that is already active is refused. The 'equal value is not a change' rule covers only fields other than `active`, so it does not soften this. Elsewhere the spec frames the same rule as a change from false to true: the admin rule refuses 'a save that sets active from false to true', and the only scenario, 'Reactivate', uses an inactive price. The code follows the from-false-to-true reading: `update_price` refuses only when `active` is true and the stored price is inactive, so the active price gets 200. Two builders would answer this request differently (400 vs 200). Fix: Say whether `{"active": true}` on an already active price is a change (400) or equal to the stored value (200). Use the same wording in the API and admin rules, and add a scenario for the active-price case.

Places: components/tenancy-core/specs.md (catalog: A price can only be deactivated after creation); components/tenancy-core/specs.md (operator-admin: Every model of this component is registered in Django admin, unscoped); catalog/services.py (update_price)

Severity: major
Finding: RV-B17
Raised by: revise 7fe92eecc2b3

## RV-B18: [component `tenancy-core`, finding 3] The catalog requirement lists a price's fields as...

[component `tenancy-core`, finding 3] The catalog requirement lists a price's fields as product, currency, unit_amount, type, interval, interval_count and active, with no organization. The plan's Price model has none either. operator-admin relies on a price having its own organization: 'organization SHALL be read-only' on the Price change page, the Price add page 'SHALL refuse a product whose organization differs from the price's organization', and the 'Price is immutable in admin' scenario posts a different `organization`. No requirement says Price stores an organization, how it is set on API create, or that it must equal its product's organization. The code adds `Price.organization` and fills it from the product on API create. Fix: Add organization to the Price fields in 'Price creation and validation'. Say that it is server-set from the URL's organization on API create, that it always equals the product's organization, and that it is read-only.

Places: components/tenancy-core/specs.md (catalog: Price creation and validation); components/tenancy-core/specs.md (operator-admin: Every model of this component is registered in Django admin, unscoped); catalog/models.py (Price.organization)

Severity: major
Finding: RV-B18
Raised by: revise 7fe92eecc2b3

## RV-B20: [component `tenancy-core`, finding 5] Price creation states messages only for a bad cur...

[component `tenancy-core`, finding 5] Price creation states messages only for a bad currency, a non-integer or negative amount, a missing interval, interval_count 0 and an interval on a one-off price. It gives no message for a recurring price without `interval_count`, or for a one-off price with an `interval_count`. It also sets no upper bound on `unit_amount` or `interval_count`, although SQLite cannot store integers above 2^63−1. The code refuses values above Django's column range (2,147,483,647 and 32,767), which the spec does not allow for, since it says any integer ≥ 0 is valid. operator-admin also says the Price add page gives 'the message the API gives for that field', so these missing messages are needed there too. Fix: State the 400 body for a recurring price without `interval_count` and for a one-off price with one. State the highest allowed `unit_amount` and `interval_count` and the 400 body for a value above it.

Places: components/tenancy-core/specs.md (catalog: Price creation and validation); catalog/serializers.py (PriceSerializer (MAX_UNIT_AMOUNT, MAX_INTERVAL_COUNT))

Severity: major
Finding: RV-B20
Raised by: revise 7fe92eecc2b3
