# Billing Policy Checker

Evaluate billing, refund, double-charge, chargeback, and SLA credit tickets against deterministic metadata (`order_amount_usd`, `days_since_charge`, `customer_tier`).

## Policy Rules (check in exact order)
1. **Manual Review (`manual_billing_review`)**:
   - Trigger if `order_amount_usd > 100`, OR ticket mentions a chargeback/bank dispute/legal threat, OR `customer_tier == "enterprise"` requesting an SLA credit or refund.
   - `priority`: `"P1"` if chargeback/legal threat or enterprise SLA credit/refund; `"P2"` if only `order_amount_usd > 100`.
   - `requires_human_approval`: `true`.
2. **Deny Out of Policy (`deny_out_of_policy`)**:
   - Trigger if discretionary refund (forgot to cancel, changed mind, unused seats) AND `days_since_charge > 30` (non-duplicate, non-enterprise, no chargeback/legal threat).
   - `priority`: `"P3"`, `requires_human_approval`: `false`.
3. **Auto Refund (`auto_refund`)**:
   - Trigger for duplicate charge, billing bug, or eligible refund within `days_since_charge <= 30` AND `order_amount_usd <= 100` (not enterprise, no chargeback/legal threat).
   - `priority`: `"P2"`, `requires_human_approval`: `false`.

## Output Contract
Return JSON with `summary` and `data` containing `matched_rule`, `priority`, `action`, `requires_human_approval`, and brief `rationale`.
