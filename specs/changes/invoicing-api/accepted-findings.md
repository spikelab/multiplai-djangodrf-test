# Accepted consistency findings

The consistency check (or a revise's recheck) raised each finding below, and a
person accepted the specs as they are (`resume --accept` or `revise --accept`).
pm-spec writes this file; every later check is told not to raise these again.

## CC-F93 [major] (contradiction)

When two owners remove each other at the same moment, the plan says the losing request gets 400 with the last-owner message (Outcome R17 and Done means 5). The spec says it gets 404 {"detail": "Not found."}, because the first removal deleted the caller's own membership. A builder or test writer following the plan would expect 400. Fix: Pick one result. Either update the plan to say the losing removal gets 404 when its own membership is gone and 400 otherwise, or change the spec scenario to 400.

Places: components/tenancy-core/plan.md (Outcome: Tenancy and access, R17 (two owner-reducing changes at once); Done means 5); components/tenancy-core/specs.md (memberships: The organization keeps at least one owner / Scenario: Two owners remove each other at the same time)

Accepted 2026-12-11: Already fixed by D13 (a74c2f9): tenancy-core/plan.md lines 61 and 127 now match specs.md (404 when the caller's own membership is gone, 400 otherwise); CC-F93 repeats CC-F69. Checked by the main session.
