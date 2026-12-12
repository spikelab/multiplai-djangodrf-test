## ADDED Requirements

### Requirement: Token login endpoint
`config/urls.py` SHALL route `POST /api/auth/token/` (R11 and R15 change). Given a valid username and password, it SHALL return `{"token": "<key>"}` with status 200. It needs no prior authentication.

#### Scenario: Valid credentials return a token
- **WHEN** a user with password `pw` posts `{"username": "<username>", "password": "pw"}` as JSON to `/api/auth/token/`
- **THEN** the response is 200 with a `token` string, and that string equals the key of the user's `Token` row

#### Scenario: Second login returns the same token
- **WHEN** the same user posts valid credentials again
- **THEN** the response is 200 with the same `token` value as before

#### Scenario: Token reaches a tenant endpoint
- **WHEN** a member of an organization sends `GET /api/orgs/<slug>/` with `Authorization: Token <key>`
- **THEN** the response is 200

### Requirement: Token login refuses bad credentials
`POST /api/auth/token/` SHALL refuse a wrong password, an unknown username, an inactive user or missing fields with 400.

#### Scenario: Wrong password
- **WHEN** a client posts a valid username with a wrong password
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}` and no `token` key

#### Scenario: Unknown username
- **WHEN** a client posts a username that no account has
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}`

#### Scenario: Inactive user
- **WHEN** a user with `is_active=False` posts their correct password
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}`

#### Scenario: Missing password
- **WHEN** a client posts only `{"username": "<username>"}`
- **THEN** the response is 400 with body `{"password": ["This field is required."]}`

#### Scenario: GET is not allowed
- **WHEN** a client sends `GET /api/auth/token/`
- **THEN** the response is 405 with body `{"detail": "Method \"GET\" not allowed."}`

### Requirement: Invalid token is refused
A request carrying an `Authorization: Token` header with an unknown key SHALL be refused.

#### Scenario: Unknown token key
- **WHEN** a client sends `GET /api/orgs/<slug>/` with `Authorization: Token notarealkey`
- **THEN** the response is 401 with body `{"detail": "Invalid token."}`

### Requirement: Default user model and no signup
The default `django.contrib.auth` User model SHALL stay in use and `AUTH_USER_MODEL` SHALL NOT be overridden in `config/settings.py` (R21 unchanged). Accounts are created only through Django admin or `createsuperuser`; the API SHALL offer no route that creates a user.

#### Scenario: User model is the default
- **WHEN** a test reads `settings.AUTH_USER_MODEL`
- **THEN** it equals `auth.User`

#### Scenario: No signup route
- **WHEN** an anonymous client posts `{"username": "new", "password": "pw"}` to `/api/auth/register/`, `/api/users/` and `/api/signup/`
- **THEN** each response is 404 and no User row is created

#### Scenario: Account created with createsuperuser can log in
- **WHEN** `createsuperuser --noinput` creates a user with `DJANGO_SUPERUSER_PASSWORD` set, and that user posts their credentials to `/api/auth/token/`
- **THEN** the response is 200 with a `token`
