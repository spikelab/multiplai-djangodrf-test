# Accepted consistency findings

The consistency check (or a revise's recheck) raised each finding below, and a
person accepted the specs as they are (`resume --accept` or `revise --accept`).
pm-spec writes this file; every later check is told not to raise these again.

## CC-F93 [major] (contradiction)

When two owners remove each other at the same moment, the plan says the losing request gets 400 with the last-owner message (Outcome R17 and Done means 5). The spec says it gets 404 {"detail": "Not found."}, because the first removal deleted the caller's own membership. A builder or test writer following the plan would expect 400. Fix: Pick one result. Either update the plan to say the losing removal gets 404 when its own membership is gone and 400 otherwise, or change the spec scenario to 400.

Places: components/tenancy-core/plan.md (Outcome: Tenancy and access, R17 (two owner-reducing changes at once); Done means 5); components/tenancy-core/specs.md (memberships: The organization keeps at least one owner / Scenario: Two owners remove each other at the same time)

Accepted 2026-12-11: Already fixed by D13 (a74c2f9): tenancy-core/plan.md lines 61 and 127 now match specs.md (404 when the caller's own membership is gone, 400 otherwise); CC-F93 repeats CC-F69. Checked by the main session.

## CC-F70 [major] (contradiction)

tenancy-core lets staff add and change Customer and Price rows in Django admin, held only to database constraints. That includes a price's type, interval, interval_count and product, and a customer's organization. subscriptions-billing says a subscription that fails the renewal checks ('price is recurring', 'price and customer belong to the subscription's organization') 'can only come from code outside both, such as the Django shell'. A staff edit in admin can produce exactly such a row. It can also change a price's unit_amount, which then changes what renewals bill. Fix: Either make Price, and the Customer organization field, read-only in Django admin apart from `active`, or change subscriptions-billing to name admin Price and Customer edits as a source of such rows.

Places: components/tenancy-core/specs.md (operator-admin: Every model of this component is registered in Django admin, unscoped ('Staff can add and change rows of the other five models')); components/subscriptions-billing/specs.md (billing-run: Renew due subscriptions (paragraph 'The API never makes a subscription that fails these checks...'))

Accepted 2026-12-11: Already fixed by D17 (384d1a3): subscriptions-billing specs.md now matches tenancy-core specs.md 1044-1045 on admin (Price read-only except active; Subscription read-only). Same duplicate-id defect as CC-F93. Checked by the main session.

## CC-F116 [critical] (contradiction)

[component `subscriptions-billing`, finding 1] "Renew due subscriptions" says that under the operator-admin rule of tenancy-core, staff can change Price and Customer rows in Django admin, "held only to the database constraints and the on_delete rules". It says an admin edit to a subscribed price's type, interval or interval_count, or moving a subscribed price or customer to another organization, makes the subscription fail the run's checks. It also says an admin edit to a price's currency or unit_amount changes what later renewals bill. Two scenarios test this: "Django admin edit to a subscribed price stops billing" posts interval_count 3, and "Django admin edit to a subscribed price's amount changes later renewals" posts unit_amount 1200, and both expect the posted values to take effect. tenancy-core's operator-admin requirement now says the opposite. A price is immutable in admin, and on the Price change page every field except active is read-only, with posted values not applied. `organization` is read-only on the Customer, Product and Price change pages, so a row never moves to another organization. Under tenancy-core, both scenarios' admin posts change nothing. The first subscription would then be billed normally, and the second renewal would bill 1000, not 1200. Both scenarios, and the paragraphs that explain them, cannot hold together with tenancy-core. Fix: Make this requirement match tenancy-core. Say that Django admin cannot change a subscribed price's type, currency, interval, interval_count or unit_amount, and cannot move a price or customer to another organization. Say that a subscription can fail the run's checks only through code outside the API and admin, such as the Django shell or the ORM. Replace the two admin-edit scenarios with ORM-based ones, or with scenarios showing that an admin post to the price leaves later renewals unchanged.

Places: components/subscriptions-billing/specs.md (billing-run: Renew due subscriptions (paragraphs on staff edits in Django admin; scenarios 'Django admin edit to a subscribed price stops billing' and 'Django admin edit to a subscribed price's amount changes later renewals')); components/tenancy-core/specs.md (operator-admin: Every model of this component is registered in Django admin, unscoped (Price immutable in admin; organization read-only on change pages; scenarios 'Price is immutable in admin' and 'Organization is fixed on admin change pages'))

Accepted 2026-12-11: Already fixed by D17 (384d1a3): subscriptions-billing specs.md now matches tenancy-core specs.md 1044-1045 on admin (Price read-only except active; Subscription read-only). Same duplicate-id defect as CC-F93. Checked by the main session.
