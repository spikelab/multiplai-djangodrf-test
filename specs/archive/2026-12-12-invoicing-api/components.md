# Components: Multi-tenant invoicing and subscriptions API (MLT-68)

| Component              | Depends on                                              | Ticket   |
|------------------------|---------------------------------------------------------|----------|
| tenancy-core           |                                                         | pending  |
| invoices-payments      | tenancy-core                                            | pending  |
| subscriptions-billing  | tenancy-core, invoices-payments                         | pending  |
| webhooks-store         | tenancy-core, invoices-payments, subscriptions-billing  | pending  |

Why four: The approved change is about 3,000–5,000 lines across eight apps, which is too much for one pull request to be reviewed in one sitting. It splits into four deliverables that can each be reviewed on their own and that follow the plan's suggested split A–D. Webhooks come last, after subscriptions, so that every event type, including those from run_billing, can be tested end to end and the final whole-build checks run once.

## Shared rules

Each row of `today-inventory.md` two or more components' plans describe. Its owner is the component it is assigned to; every other one depends on the owner and cites it.

- R1 `INSTALLED_APPS` (`config/settings.py:24`): described by tenancy-core, invoices-payments, subscriptions-billing, webhooks-store. Owner: `tenancy-core`.
- R2 `REST_FRAMEWORK settings dict (pagination)` (`config/settings.py:87`): described by tenancy-core, invoices-payments. Owner: `tenancy-core`.
- R11 `urlpatterns (root URLconf)` (`config/urls.py:6`): described by tenancy-core, invoices-payments, subscriptions-billing, webhooks-store. Owner: `tenancy-core`.
- R12 `/admin/ (Django admin site)` (`config/urls.py:7`): described by tenancy-core, invoices-payments, subscriptions-billing, webhooks-store. Owner: `tenancy-core`.
- R16 `GET/PATCH /api/orgs/<slug>/ organization settings (does not exist today)` (`config/urls.py:6`): described by tenancy-core, invoices-payments. Owner: `tenancy-core`.
- R20 `Tenant viewsets under /api/orgs/<slug>/ for customers, products, prices, invoices (+finalize/void/mark-uncollectible), payments, refunds, credit notes, subscriptions (+cancel) (none exist today)` (`config/urls.py:6`): described by tenancy-core, invoices-payments, subscriptions-billing, webhooks-store. Owner: `tenancy-core`.
- R25 `CI test job steps (ruff, check, pytest)` (`.github/workflows/ci.yml:19`): described by tenancy-core, invoices-payments. Owner: `tenancy-core`.
