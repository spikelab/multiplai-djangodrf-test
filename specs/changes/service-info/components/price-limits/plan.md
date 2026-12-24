# Plan: price-limits

Estimate: 30 | 3 | by hand

Add the view `price_limits` to `config/views.py` beside `version`, and route it in `config/urls.py`. Take the limit from `catalog.validation.MAX_PERIOD_MONTHS`. Test it in `tests/`. The full test suite is slow: run only the tests for the changed code.
