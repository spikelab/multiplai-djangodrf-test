## ADDED Requirements

### Requirement: Health endpoint stays anonymous and unchanged
`GET /api/health/` SHALL stay routed in `config/urls.py` to `health()` in `config/views.py` with permission `AllowAny`, returning `{"status": "ok"}` (R13 and R14 unchanged). The baseline is captured by the existing test `test_health_answers_without_login` in `tests/test_smoke.py` (R24), which this component SHALL NOT edit and which SHALL keep passing.

#### Scenario: Anonymous health check
- **WHEN** a client with no credentials sends `GET /api/health/`
- **THEN** the response is 200 with body `{"status": "ok"}` and `Content-Type: application/json`

#### Scenario: Existing smoke test is untouched and passes
- **WHEN** `uv run pytest -q tests/test_smoke.py::test_health_answers_without_login` runs on the PR branch
- **THEN** it passes, and `git diff main -- tests/test_smoke.py` run by the PR reviewer shows no change to that function
