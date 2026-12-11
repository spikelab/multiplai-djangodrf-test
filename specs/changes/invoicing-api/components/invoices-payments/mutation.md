# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.96 (289 killed / 300)
- Score after the survivor round: 0.99 (297 killed / 300)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 34
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 49 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)
- 110 mutants inside type annotations were not run: an annotation is not behaviour a test can check
- Sampled: 300 of 809 mutants ran (`mutation.max_mutants`); the sample is deterministic

## Files mutated

- `config/settings.py`
- `config/urls.py`
- `invoicing/__init__.py`
- `invoicing/admin.py`
- `invoicing/apps.py`
- `invoicing/builders.py`
- `invoicing/exceptions.py`
- `invoicing/filters.py`
- `invoicing/messages.py`
- `invoicing/models.py`
- `invoicing/money.py`
- `invoicing/serializers.py`
- `invoicing/services.py`
- `invoicing/views.py`
- `payments/__init__.py`
- `payments/admin.py`
- `payments/apps.py`
- `payments/filters.py`
- `payments/models.py`
- `payments/serializers.py`
- `payments/services.py`
- `payments/views.py`

## Survivor round

The test writer added or edited tests, committed as a1207bc0 (`test(mutation): kill surviving mutants`).

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `invoicing/services.py` | 62 | `core/ReplaceBinaryOperator_Mul_Div` |
| `invoicing/services.py` | 75 | `core/ReplaceBinaryOperator_Mul_Div` |
| `payments/services.py` | 121 | `core/ReplaceBinaryOperator_Mul_Div` |
