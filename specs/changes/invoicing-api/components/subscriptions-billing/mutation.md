# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.94 (281 killed / 300)
- Score after the survivor round: 0.98 (295 killed / 300)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 33
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 61 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)
- 99 mutants inside type annotations were not run: an annotation is not behaviour a test can check
- Sampled: 300 of 492 mutants ran (`mutation.max_mutants`); the sample is deterministic

## Files mutated

- `config/settings.py`
- `config/urls.py`
- `invoicing/models.py`
- `invoicing/serializers.py`
- `subscriptions/__init__.py`
- `subscriptions/admin.py`
- `subscriptions/apps.py`
- `subscriptions/billing.py`
- `subscriptions/management/__init__.py`
- `subscriptions/management/commands/__init__.py`
- `subscriptions/management/commands/run_billing.py`
- `subscriptions/messages.py`
- `subscriptions/models.py`
- `subscriptions/periods.py`
- `subscriptions/serializers.py`
- `subscriptions/services.py`
- `subscriptions/views.py`

## Survivor round

The test writer added or edited tests, committed as f9591859 (`test(mutation): kill surviving mutants`).

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `subscriptions/billing.py` | 72 | `core/ReplaceComparisonOperator_Eq_GtE` |
| `subscriptions/billing.py` | 74 | `core/NumberReplacer` |
| `subscriptions/billing.py` | 279 | `core/ReplaceBinaryOperator_Mul_Div` |
| `subscriptions/serializers.py` | 32 | `core/ReplaceFalseWithTrue` |
| `subscriptions/services.py` | 196 | `core/ReplaceComparisonOperator_Eq_GtE` |
