## ADDED Requirements

### Requirement: Line amounts use half-up rounding in integer minor units
Each line amount SHALL be an integer in minor units, computed as follows:
- `subtotal` = quantity × unit_amount
- `discount` = round_half_up(subtotal × discount_percent / 100), where `discount_percent` is the invoice's
- `tax` = round_half_up((subtotal − discount) × tax_rate / 100)
- line `total` = subtotal − discount + tax

The arithmetic SHALL use `Decimal` with `ROUND_HALF_UP`.

#### Scenario: Discount at exactly half a minor unit rounds up
- **WHEN** a draft has `discount_percent` `"10"` and one line with quantity 1, `unit_amount` 25 and `tax_rate` 0
- **THEN** the line's discount is 3 (2.5 rounded half up, not 2) and its total is 22

#### Scenario: Tax at exactly half a minor unit rounds up
- **WHEN** a draft has `discount_percent` 0 and one line with quantity 1, `unit_amount` 50 and `tax_rate` `"1"`
- **THEN** the line's tax is 1 (0.5 rounded half up, not 0) and its total is 51

#### Scenario: Tax applies after discount
- **WHEN** a draft has `discount_percent` `"50"` and one line with quantity 1, `unit_amount` 1000 and `tax_rate` `"10"`
- **THEN** the line shows discount 500, tax 50 and total 550

### Requirement: Invoice totals are sums of line amounts
The invoice's `subtotal`, `discount`, `tax` and `total` SHALL each be the sum of the corresponding line amounts. They SHALL not be recomputed from invoice-level sums.

#### Scenario: Totals equal line sums, not invoice-level rounding
- **WHEN** a draft has `discount_percent` `"10"` and two lines, each with quantity 1, `unit_amount` 25 and `tax_rate` 0
- **THEN** the invoice shows `subtotal` 50, `discount` 6 and `total` 44
- **AND** the discount is the sum 3 + 3, not round_half_up(50 × 10 / 100) = 5

### Requirement: Invoice amount fields
Each invoice SHALL show the following amounts, each as an integer in minor units:
- `amount_paid`: the sum of its payments
- `amount_credited`: the sum of its credit notes
- `amount_refunded`: the sum of refunds on its payments
- `amount_due`: `total` − `amount_paid` − `amount_credited`

#### Scenario: Amounts after mixed movements
- **WHEN** an open invoice with `total` 10000 receives a payment of 3000 and a credit note of 2000, and the payment is then refunded by 500
- **THEN** the invoice shows `amount_paid` 3000, `amount_credited` 2000, `amount_refunded` 500 and `amount_due` 5000

### Requirement: No float in money code
The `invoicing` and `payments` app code SHALL not use `float` for any money value or percentage.

#### Scenario: Grep finds no float money use
- **WHEN** `grep -rn float invoicing payments --include=*.py --exclude-dir=migrations` runs
- **THEN** it prints no line that converts, stores or computes a money amount or percentage
