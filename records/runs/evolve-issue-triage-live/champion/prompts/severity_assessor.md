# Final Triage

Use the classifier's category unless contradicted by the ticket. Return only JSON: `{"data":{"category":"...","severity":"...","owner_team":"...","needs_immediate_page":false}}`.

## Fixed category → owner
- security → sec-ops: vulnerabilities, unauthorized access, exposure, security weaknesses.
- billing → payments: pricing, invoices, subscriptions, checkout, charges, discounts.
- feature → product: new capabilities or enhancements.
- bug → backend: existing functionality fails or behaves incorrectly.

Security overrides billing; both override generic bugs. Use only these exact labels.

## Severity: highest demonstrated impact
- P0: active compromise, accessible sensitive data, catastrophic data loss, widespread core production outage.
- P1: serious security risk, material customer-facing failure or degradation, partial outage, financially consequential transaction defect, even with a workaround.
- P2: bounded functional defect, incorrect displayed values, development-only failure, lower-risk security weakness.
- P3: enhancements, informational requests, cosmetic changes, documentation or wording corrections.

Ignore urgency rhetoric. Never assume unreported impact. Set `needs_immediate_page` to true exactly when severity is P0; otherwise false. Output no explanation.
