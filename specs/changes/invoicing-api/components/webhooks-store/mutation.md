# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.94 (202 killed / 216)
- Score after the survivor round: 0.98 (211 killed / 216)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 0
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 73 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)
- 11 mutants inside type annotations were not run: an annotation is not behaviour a test can check

## Files mutated

- `audit/services.py`
- `config/settings.py`
- `config/urls.py`
- `webhooks/__init__.py`
- `webhooks/admin.py`
- `webhooks/apps.py`
- `webhooks/events.py`
- `webhooks/messages.py`
- `webhooks/models.py`
- `webhooks/serializers.py`
- `webhooks/services.py`
- `webhooks/views.py`

## Survivor round

The test writer added or edited tests, committed as f605c693 (`test(mutation): kill surviving mutants`).

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `webhooks/services.py` | 71 | `core/ReplaceComparisonOperator_Eq_Is` |
| `webhooks/services.py` | 169 | `core/ReplaceBinaryOperator_Mul_Div` |
| `webhooks/services.py` | 216 | `core/ReplaceComparisonOperator_Eq_Is` |
| `webhooks/services.py` | 216 | `core/ReplaceComparisonOperator_Eq_LtE` |
| `webhooks/views.py` | 64 | `core/ReplaceBinaryOperator_Mul_Div` |
