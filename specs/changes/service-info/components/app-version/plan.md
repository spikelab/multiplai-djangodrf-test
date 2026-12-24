# Plan: app-version

Estimate: 30 | 3 | by hand

Add the view `version` to `config/views.py` beside `health`, and route it in `config/urls.py`. Read the version from `pyproject.toml` (`[project] version`) so that it has one source. Test it in `tests/`. Add one line about it to `README.md`. The full test suite is slow: run only the tests for the changed code.
