# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.90 (9 killed / 10)
- Score after the survivor round: 0.90 (9 killed / 10)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 0
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 47 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)

## Files mutated

- `invoicing/admin.py`

## Survivor round

The test writer changed no files; the first-run score stands.

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `invoicing/admin.py` | 58 | `core/ReplaceComparisonOperator_Eq_LtE` |
