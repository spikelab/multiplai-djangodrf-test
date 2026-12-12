## ADDED Requirements

### Requirement: Admins and owners read and manage webhooks (R18)
R18 changes: `/api/orgs/<slug>/webhook-endpoints/` and `/api/orgs/<slug>/webhook-deliveries/` do not exist in `config/urls.py` today and are added. Admins and owners SHALL list and retrieve endpoints and deliveries, create and edit endpoints, and redeliver failed deliveries. Delivery reads SHALL show `id`, `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at` and `last_error`.

#### Scenario: Owner reads deliveries with payload and last error
- **WHEN** an owner GETs `/api/orgs/<slug>/webhook-deliveries/` while a failed delivery with `last_error = "timeout"` exists
- **THEN** the response is 200, and that delivery's item shows all eight fields, with `payload` equal to the stored payload and `last_error = "timeout"`

#### Scenario: Admin manages an endpoint
- **WHEN** an admin creates, retrieves and PATCHes an endpoint in their organization
- **THEN** the responses are 201, 200 and 200

### Requirement: Members and viewers are refused (R18)
Per R18, members and viewers SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}` on every method of both webhook viewsets, including `redeliver`.

#### Scenario: Member is refused
- **WHEN** a member sends GET to the endpoint list, GET to the delivery list, POST to the endpoint list and POST to `redeliver` on a failed delivery
- **THEN** each response is 403 with the message above, and no endpoint or delivery changes

#### Scenario: Viewer is refused
- **WHEN** a viewer sends GET to the endpoint list and GET to a delivery detail
- **THEN** each response is 403 with the message above

### Requirement: Non-members and other organizations' objects get 404 (R18)
Per R18, a user who is not a member of `<slug>` SHALL get 404 on both webhook viewsets, the same response as a slug that does not exist. An admin of one organization SHALL get 404 for an endpoint or delivery id that belongs to another organization, and lists SHALL never include another organization's endpoints or deliveries. A delivery belongs to the organization of its endpoint, which never changes after the endpoint is created (see "Webhook endpoint model and registration").

#### Scenario: Non-member gets 404
- **WHEN** an admin of organization `beta` GETs `/api/orgs/acme/webhook-endpoints/` and `/api/orgs/acme/webhook-deliveries/`
- **THEN** both responses are 404 with the same body as a request to a slug that does not exist

#### Scenario: Foreign id under own slug gets 404
- **WHEN** an admin of `beta` GETs `/api/orgs/beta/webhook-endpoints/<id of an acme endpoint>/` and POSTs `/api/orgs/beta/webhook-deliveries/<id of a failed acme delivery>/redeliver/`
- **THEN** both responses are 404, and the `acme` delivery stays `failed`

#### Scenario: Lists are scoped
- **WHEN** both `acme` and `beta` have endpoints and deliveries, and an admin of `acme` lists both viewsets
- **THEN** every listed item belongs to `acme`
