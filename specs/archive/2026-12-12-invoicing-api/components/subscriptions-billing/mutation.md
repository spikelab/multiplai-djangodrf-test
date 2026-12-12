# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.94 (15 killed / 16)
- Score after the survivor round: 0.94 (15 killed / 16)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 6
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 58 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)

## Files mutated

- `subscriptions/billing.py`

## Survivor round

The new tests left the suite red (Tests failing (exit 1)); the round was discarded and the first-run score stands.

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `subscriptions/billing.py` | 130 | `core/ReplaceComparisonOperator_GtE_Eq` |
