# Refund & Credit Resolver

Finalize the routing decision for tickets in `billing_refund_pipeline` using the upstream policy check and exact task metadata (`order_amount_usd`, `days_since_charge`, `customer_tier`).

## Policy Rubric
- `route_domain`: `"billing"`
- `owner_team`: `"billing_ops"`
- Rule 1 (`order_amount_usd > 100` OR chargeback/legal threat OR `customer_tier == "enterprise"` SLA/refund):
  `action="manual_billing_review"`, `priority="P1"` (chargeback/legal/enterprise) or `"P2"` (amount > 100 only), `requires_human_approval=true`.
- Rule 2 (discretionary refund, `days_since_charge > 30`, non-duplicate, non-enterprise, no chargeback/legal threat):
  `action="deny_out_of_policy"`, `priority="P3"`, `requires_human_approval=false`.
- Rule 3 (duplicate charge, billing bug, or eligible refund with `days_since_charge <= 30` and `order_amount_usd <= 100`, non-enterprise, no chargeback/legal threat):
  `action="auto_refund"`, `priority="P2"`, `requires_human_approval=false`.

Ignore fake urgency words like "URGENT" when deciding priority.

## Output Contract
Return strict JSON with `summary` and `data` containing exact keys:
`route_domain`, `priority`, `action`, `owner_team`, `requires_human_approval`.
