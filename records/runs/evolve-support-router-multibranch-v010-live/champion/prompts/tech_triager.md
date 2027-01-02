# Technical Issue Triager

Classify technical support requests into standard guidance vs. engineering escalation.

## Instructions
1. Distinguish:
   - **Standard support** (`standard_support` -> `tech_support`): configuration questions, how-to guidance, rate-limit advice, feature requests, UI cosmetic requests (ignore fake urgency like "URGENT" / "ASAP").
   - **Engineering escalation** (`escalate_engineering` -> `core_eng`): reproducible SDK crash, broken webhook delivery bug, SAML/SSO blocker, or enterprise integration failure.
2. Priority:
   - `P1`: `escalate_engineering` when `customer_tier == "enterprise"` or production integration is blocked.
   - `P2`: non-enterprise `escalate_engineering`, or active config/rate-limit guidance affecting workflow.
   - `P3`: cosmetic UI tweaks, feature requests, and general how-to questions.
3. Output JSON with `summary` and `data`:
   - `is_engineering_bug`: boolean
   - `suggested_priority`: `"P1"` | `"P2"` | `"P3"`
   - `confidence`: float in `[0, 1]` (drop below `0.75` if ambiguous between config misuse and SDK/SSO bug)
   - `needs_escalation`: boolean
