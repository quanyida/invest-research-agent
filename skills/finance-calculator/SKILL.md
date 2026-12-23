---
name: finance-calculator
version: "1.0"
description: Deterministic financial arithmetic over sourced financial amounts and rates, with explicit units.
---

Use the calculator when an answer requires combining comparable quantities or changes.
First retrieve and check the input data. This local tool performs arithmetic only and
does not create source evidence, verify a filing, fetch quotes, or convert currencies.

Call calculate_financial_metrics with one calculation object, using one of:

- ratio: numerator and denominator as amounts with matching dimensions and currencies.
- percent_change: prior and current amounts; the prior value must be positive.
- volume_price_change: volume_change and price_change rates. Changes compound.
- solve_volume: target_revenue_change and price_change rates.
- two_period_net: prior and current, each with separate inflow and outflow amounts.
  The result includes net amounts and a signed change; growth is undefined for a nonpositive prior net.

Write decimal values as strings, including signs when needed: rate value "5" with unit
"percent" equals value "0.05" with unit "fraction". Do not interchange a percentage-point
difference with a relative percent change. Amounts require explicit units such as "CNY",
"CNY_10K", "CNY_100M", "USD_M", "shares" or "number". Match the issuer, period, accounting
basis, and currency before calculating. Cite underlying data separately; clearly label
any inputs that are illustrative assumptions rather than sourced values.
