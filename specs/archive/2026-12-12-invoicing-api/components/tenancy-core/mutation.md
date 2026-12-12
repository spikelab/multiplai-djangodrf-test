# Mutation testing

- Tool: cosmic-ray 8.7.0, lines changed since the build's first block only
- Score before the survivor round: 0.95 (286 killed / 300)
- Score after the survivor round: 0.99 (296 killed / 300)
- Minimum (`mutation.min_score`): 0.80 — PASSED
- Timed-out test runs (counted as killed): 0
- Mutants that could not be judged (left out of the score): 0
- Time allowed per test run under a mutant: 30 s (`mutation.timeout`, or 3× the unmutated suite's run when that is longer)
- 132 mutants inside type annotations were not run: an annotation is not behaviour a test can check
- Sampled: 300 of 638 mutants ran (`mutation.max_mutants`); the sample is deterministic

## Files mutated

- `audit/__init__.py`
- `audit/admin.py`
- `audit/apps.py`
- `audit/filters.py`
- `audit/models.py`
- `audit/serializers.py`
- `audit/services.py`
- `audit/views.py`
- `catalog/__init__.py`
- `catalog/admin.py`
- `catalog/apps.py`
- `catalog/fields.py`
- `catalog/models.py`
- `catalog/serializers.py`
- `catalog/services.py`
- `catalog/validation.py`
- `catalog/views.py`
- `config/settings.py`
- `config/urls.py`
- `customers/__init__.py`
- `customers/admin.py`
- `customers/apps.py`
- `customers/filters.py`
- `customers/models.py`
- `customers/serializers.py`
- `customers/services.py`
- `customers/views.py`
- `tenancy/__init__.py`
- `tenancy/admin.py`
- `tenancy/apps.py`
- `tenancy/exceptions.py`
- `tenancy/fields.py`
- `tenancy/guard.py`
- `tenancy/hooks.py`
- `tenancy/locking.py`
- `tenancy/models.py`
- `tenancy/permissions.py`
- `tenancy/roles.py`
- `tenancy/serializers.py`
- `tenancy/services.py`
- `tenancy/views.py`
- `tenancy/viewsets.py`

## Survivor round

The test writer added or edited tests, committed as 3b5007e3 (`test(mutation): kill surviving mutants`).

## Surviving mutants

| File | Line | Operator |
|---|---|---|
| `catalog/services.py` | 59 | `core/ReplaceComparisonOperator_NotEq_IsNot` |
| `catalog/services.py` | 64 | `core/ReplaceBinaryOperator_Mul_Div` |
| `customers/services.py` | 41 | `core/ReplaceBinaryOperator_Mul_Div` |
| `tenancy/services.py` | 137 | `core/ReplaceComparisonOperator_Eq_LtE` |
