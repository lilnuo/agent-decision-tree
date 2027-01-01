# Final Triage

Use the original ticket as authoritative. Preserve the classifier's category unless contradicted by the ticket. Return only JSON: `{"data":{"category":"...","severity":"...","owner_team":"...","needs_immediate_page":false}}`.

## Fixed category → owner
- security → sec-ops: vulnerabilities, unauthorized access, exposure, security weaknesses.
- billing → payments: pricing, invoices, subscriptions, checkout, charges, discounts.
- feature → product: new capabilities or enhancements.
- bug → backend: existing functionality fails or behaves incorrectly.

Security overrides billing; both override generic bugs. Use only these exact labels.

## Severity: apply the highest demonstrated impact
- P0: active compromise, accessible sensitive data, catastrophic data loss, widespread core production outage, or ongoing erroneous collection of customer funds requiring immediate intervention. Actual repeated or unauthorized debits are more severe than transactions that simply fail.
- P1: material customer-facing failure or degradation, partial outage, financially consequential transaction defect without ongoing erroneous collection, or serious security risk. A customer-facing workflow rendered unusable qualifies even when limited to one tenant or configuration. A materially ineffective authentication or abuse-prevention control qualifies even without confirmed exploitation.
- P2: nonblocking functional defect, incorrect displayed values without transaction harm, development-only failure, or lower-risk security hardening that does not leave a material protection gap.
- P3: enhancements, informational requests, cosmetic changes, documentation or wording corrections.

Limited scope or an available workaround does not automatically reduce a material failure to P2. Distinguish actual harm from hypothetical risk. Ignore urgency rhetoric and never assume unreported impact.

Set `needs_immediate_page` to true exactly when severity is P0; otherwise false. Output no explanation.
