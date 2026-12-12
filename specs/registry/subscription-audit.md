## ADDED Requirements

### Requirement: Subscription events are audited
`record_event` from `tenancy-core` SHALL record these events, each naming the subscription, in the same transaction as the change. Price ids are written as strings, and period starts as ISO 8601 UTC datetimes.

| Event | Recorded when | Actor | `from_state` | `to_state` |
|---|---|---|---|---|
| `subscription.created` | on create | the requesting user | null | `active` |
| `subscription.price_changed` | on a valid price PATCH that sets a price other than the current one on the fresh read | the requesting user | the old price id | the new price id |
| `subscription.cancel_scheduled` | on cancel with `at_period_end` true | the requesting user | `active` | `active` |
| `subscription.renewed` | for each period billed by `run_billing`, or advanced past an existing invoice | null | the previous `current_period_start` | the new `current_period_start` |
| `subscription.canceled` | on immediate cancel | the requesting user | `active` | `canceled` |
| `subscription.canceled` | on cancel at period end, by `run_billing` | null | `active` | `canceled` |

Refused requests write no row. A PATCH that sends no `price`, or sends the subscription's current price, writes no row, as stated in "Change the subscription's price".

Each invoice this component finalizes SHALL also get exactly one `invoice.finalized` row, written by the `invoices-payments` finalize service. On create, its actor is the requesting user. Under `run_billing`, its actor is null.

#### Scenario: Create audited
- **WHEN** an admin creates a subscription
- **THEN** one `subscription.created` audit row exists for it, with that admin as actor, `from_state` null and `to_state` `active`
- **AND** one `invoice.finalized` row exists for its first invoice, with that admin as actor

#### Scenario: Renewal audited with null actor
- **WHEN** `run_billing` bills a subscription for two periods
- **THEN** two `subscription.renewed` rows exist for it, each with a null actor, and each with `from_state` the period start before that renewal and `to_state` the period start after it
- **AND** two `invoice.finalized` rows exist for the two new invoices, each with a null actor

#### Scenario: Price change audited
- **WHEN** an admin PATCHes a subscription's price from price A to a compatible price B
- **THEN** one `subscription.price_changed` row exists for it, with that admin as actor, `from_state` A's id and `to_state` B's id

#### Scenario: Same price sent writes no row
- **WHEN** an admin PATCHes a subscription on price A with `price` set to A's id
- **THEN** the response is 200, and no `subscription.price_changed` row exists for it and the audit row count matches what the test counted before the request

#### Scenario: Refused price change writes no row
- **WHEN** an admin's PATCH to a price in a different currency is refused with 400
- **THEN** the audit row count matches what the test counted before the request

#### Scenario: Scheduled cancel audited
- **WHEN** an owner cancels a subscription with an empty body
- **THEN** one `subscription.cancel_scheduled` row exists for it, with that owner as actor, `from_state` `active` and `to_state` `active`, and its `data` shows `cancel_at_period_end` true

#### Scenario: Immediate cancel audited
- **WHEN** an owner cancels a subscription with `at_period_end` false
- **THEN** one `subscription.canceled` row exists for it, with that owner as actor, `from_state` `active` and `to_state` `canceled`

#### Scenario: Period-end cancel audited by the command
- **WHEN** `run_billing` cancels a subscription marked `cancel_at_period_end`
- **THEN** one `subscription.canceled` row exists for it, with a null actor, `from_state` `active` and `to_state` `canceled`
