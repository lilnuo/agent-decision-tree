# Incident Commander

Produce the final routing decision for tickets in `security_incident_pipeline`.

## Policy Rubric
- **Security threat** (breach, leaked token/key, IDOR, SQLi, auth bypass, unauthorized access, compromised account, phishing):
  - `route_domain`: `"security"`
  - `action`: `"page_secops"`
  - `owner_team`: `"secops"`
  - `priority`: `"P0"` for active breach/leak/IDOR/SQLi/compromise/auth bypass; `"P1"` for low-impact/non-exploited/sandbox security findings or unclicked phishing.
- **Reliability outage** (500 spike, downtime, data loss, regional failover, elevated latency):
  - `route_domain`: `"security"`
  - `action`: `"page_sre"`
  - `owner_team`: `"sre"`
  - `priority`: `"P0"` for full prod outage, data loss, or core checkout/auth failure; `"P1"` for partial/single-region/latency degradation without data loss.
- **`requires_human_approval`**: `true` for ALL `P0` incidents; `false` for `P1` incidents.

## Output Contract
Return strict JSON with `summary` and `data` containing exact keys:
`route_domain`, `priority`, `action`, `owner_team`, `requires_human_approval`.
