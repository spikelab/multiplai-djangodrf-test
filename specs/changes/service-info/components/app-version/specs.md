# Capability: app-version

## ADDED Requirements

### Requirement: The app says its version
`GET /api/version/` SHALL answer 200 with the JSON object `{"name": "multiplai-djangodrf-test", "version": "<version>"}`, where `<version>` is the `version` in `pyproject.toml`'s `[project]` section. It SHALL need no login. Any other method SHALL get 405.

#### Scenario: Version without a login
- **WHEN** someone with no login sends `GET /api/version/`
- **THEN** the response is 200, `name` is `multiplai-djangodrf-test` and `version` is a text that is not empty

#### Scenario: Only reading is allowed
- **WHEN** someone sends `POST /api/version/`
- **THEN** the response is 405

### Requirement: The README names the endpoint
`README.md` SHALL say what `GET /api/version/` returns.

#### Scenario: A reader finds the endpoint
- **WHEN** a person reads `README.md` on GitHub
- **THEN** it names `/api/version/` and says that it needs no login
