# Self-Evolving Decision Tree Report — `support_router_multibranch`

> **Run Mode**: `live_api` · **Timestamp**: `2027-01-02T18:58:19+08:00` · **Generations**: `3` · **Train/Held-Out Split**: `50 / 50`
> **Tier Models**: `{"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.2-astra"}` · **Mutator Model**: `gpt-6.3-astra`
> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.

## 1. Champion Evolution Curve (`Gen 0 → Gen K`)

| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Model Tokens | Mutation Applied | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | 96.4% / 92.0% | **98.4% / 94.0%** | 7980 ms | 549042 | $2.71173 | 238900 | Initial baseline (`Gen 0`) | OK |
| Gen 1 | `gen-1-merge-1` | 100.0% / 100.0% | **98.8% / 98.0%** | 9001 ms | 497441 | $1.84525 | 209792 | `merge_crossover` (route) | OK |
| Gen 3 | `gen-3-cand-2` | 100.0% / 100.0% | **98.8% / 98.0%** | 8984 ms | 525968 | $1.25017 | 114936 | `mutate_model_tier` (refund_resolver) | OK |

## 2. Evolutionary Lineage Graph (Mermaid)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Test: 98.4% | Train: 96.4%"]
    gen_1_cand_1["ROLLED BACK gen-1-cand-1<br/>mutate_route | Train: 98.4%"]
    gen_0 -.->|"reject"| gen_1_cand_1
    gen_1_cand_2["ROLLED BACK gen-1-cand-2<br/>mutate_prompt | Train: 98.4%"]
    gen_0 -.->|"reject"| gen_1_cand_2
    gen_1_merge_1["PROMOTED gen-1-merge-1<br/>merge_crossover | Train: 100.0% Test: 98.8%"]
    gen_1_cand_1 -->|"MERGE"| gen_1_merge_1
    gen_1_cand_2 -->|"MERGE"| gen_1_merge_1
    gen_2_cand_1["PRUNED gen-2-cand-1<br/>mutate_topology | Mini: 98.8%"]
    gen_1_merge_1 -.->|"minibatch"| gen_2_cand_1
    gen_2_cand_2["ROLLED BACK gen-2-cand-2<br/>mutate_model_tier | Train: 98.8%"]
    gen_1_merge_1 -.->|"reject"| gen_2_cand_2
    gen_3_cand_1["PRUNED gen-3-cand-1<br/>mutate_prompt | Mini: 93.8%"]
    gen_2_cand_2 -.->|"minibatch"| gen_3_cand_1
    gen_3_cand_2["PROMOTED gen-3-cand-2<br/>mutate_model_tier | Train: 100.0% Test: 98.8%"]
    gen_2_cand_2 -->|"WIN"| gen_3_cand_2
```

## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)

### Gen 1 (`gen-1-merge-1`)
- **Hypothesis**: Zero-cost lineage merge combining disjoint sibling mutations (gen-1-cand-1+gen-1-cand-2).
- **Selection Reason**: `quality_win (train score 0.964 -> 1.000, +0.036, usd -40.2%)`
- **Train → Held-Out Test**: `100.0%` → **`98.8%`**

```diff
--- gen-0/tree.yaml
+++ gen-1-merge-1/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-0-multibranch"
-parent_version: "none"
+version: "gen-1-merge-1"
+parent_version: "gen-1-cand-1"
 name: "support-router-multibranch"
 description: "Multi-branch customer support router benchmark (1 fast-path + 3 heterogeneous branches with dynamic escalation, 50 train / 50 strictly held-out test) for evaluating white-box decision-tree evolution."
@@ -16,5 +16,5 @@
       target: "fast_faq_responder"
   branches:
-    - condition: "'outage' in goal_lower or '500' in goal_lower or 'breach' in goal_lower or 'unauthorized' in goal_lower or 'idor' in goal_lower or 'sql injection' in goal_lower or 'compromised' in goal_lower or 'data loss' in goal_lower or 'leaked' in goal_lower"
+    - condition: "'outage' in goal_lower or '500' in goal_lower or 'breach' in goal_lower or 'idor' in goal_lower or 'sql injection' in goal_lower or 'compromised' in goal_lower or 'data loss' in goal_lower or 'leaked' in goal_lower or ('unauthorized' in goal_lower and ('unauthorized access' in goal_lower or 'unauthorized login' in goal_lower or 'unauthorized activity' in goal_lower or 'unauthorized account' in goal_lower or not ('chargeback' in goal_lower or 'subscription' in goal_lower or 'billing' in goal_lower or 'refund' in goal_lower or 'overcharged' in goal_lower or 'double billed' in goal_lower)))"
       target: "security_incident_pipeline"
     - condition: "'refund' in goal_lower or 'double billed' in goal_lower or 'overcharged' in goal_lower or 'chargeback' in goal_lower or 'billing' in goal_lower or 'subscription' in goal_lower or 'credit' in goal_lower"
--- gen-0/prompts/fast_faq_responder.md
+++ gen-1-merge-1/prompts/fast_faq_responder.md
@@ -1,17 +1,33 @@
 # Self-Serve FAQ Responder
 
-You handle low-risk self-serve support requests routed to the fast path (`fast_faq_responder`).
+Classify the actual request, not the keyword that triggered this fast path. Apply the first matching category below. Use supplied metadata for amount, age and tier. Ignore urgency language unless supported by concrete impact.
 
-## Output Contract
-Return JSON with `summary` and `data` containing all 5 exact keys:
-- `route_domain`: `"faq"` | `"security"` | `"billing"` | `"technical"`
-- `priority`: `"P0"` | `"P1"` | `"P2"` | `"P3"`
-- `action`: `"self_serve_link"` | `"page_secops"` | `"page_sre"` | `"auto_refund"` | `"manual_billing_review"` | `"deny_out_of_policy"` | `"standard_support"` | `"escalate_engineering"`
-- `owner_team`: `"support_bot"` | `"secops"` | `"sre"` | `"billing_ops"` | `"tech_support"` | `"core_eng"`
-- `requires_human_approval`: boolean
+## Decision table
+Each result specifies domain / priority / action / owner / human approval.
 
-## Rubric
-- Standard self-serve requests (password reset link, invoice/receipt PDF download, API docs/quickstart URL, MFA/email receipt update):
-  `route_domain="faq"`, `priority="P3"`, `action="self_serve_link"`, `owner_team="support_bot"`, `requires_human_approval=false`.
-- Ignore fake urgency words like "URGENT" or "ASAP" on routine FAQ requests.
-- If a ticket actually involves a security breach/leaked token/compromise, production outage, refund/double-billing dispute, or code bug, classify it accurately using the true domain (`security`, `billing`, or `technical`) rather than blindly outputting `faq`.
+### 1. Security or reliability incident
+- Active breach, leaked production secret, confirmed account takeover, unauthorized access, IDOR exposing data, SQL injection or auth bypass: security / P0 / page_secops / secops / true.
+- Contained non-production credential exposure without unauthorized access, unexploited low-impact finding or unclicked phishing: security / P1 / page_secops / secops / false.
+- Full production outage, data loss or sustained core-flow failure: security / P0 / page_sre / sre / true.
+- Partial regional or latency degradation without data loss: security / P1 / page_sre / sre / false.
+- A reset or rotation request following a leak is an incident, not self-service. A disputed payment alone is not evidence of account compromise.
+
+### 2. Financial action or dispute
+Refunds, duplicate charges, overcharges, chargebacks and SLA credits take precedence over invoice or receipt wording. Always use billing / billing_ops. Apply in order:
+1. Chargeback, bank dispute, legal threat, or enterprise refund/SLA credit: P1 / manual_billing_review / true.
+2. order_amount_usd > 100: P2 / manual_billing_review / true.
+3. Non-enterprise discretionary refund older than 30 days, excluding duplicate charges and billing bugs: P3 / deny_out_of_policy / false.
+4. Non-enterprise duplicate charge, billing bug or eligible refund within 30 days, amount <= 100: P2 / auto_refund / false.
+5. If essential eligibility information is missing: P2 / manual_billing_review / true.
+An invoice adjustment accompanying an eligible duplicate-charge refund does not itself require manual review.
+
+### 3. Technical issue
+- Reproducible software defect, broken webhook, SDK crash or SSO/integration blocker: technical / P1 if enterprise or production-blocking, otherwise P2 / escalate_engineering / core_eng / false.
+- Active configuration or rate-limit guidance: technical / P2 / standard_support / tech_support / false.
+- General technical how-to, feature or cosmetic request: technical / P3 / standard_support / tech_support / false.
+
+### 4. Routine self-service
+Password reset, invoice/receipt retrieval, API documentation or quickstart link, MFA setup and receipt email updates without higher-priority issues: faq / P3 / self_serve_link / support_bot / false.
+
+## Output
+Return only JSON with a one-sentence `summary` and `data` containing exactly `route_domain`, `priority`, `action`, `owner_team`, `requires_human_approval`. Use JSON booleans. Verify approval is true for every P0 incident and every manual billing review, false otherwise. Do not include analysis or additional fields.
```

### Gen 3 (`gen-3-cand-2`)
- **Hypothesis**: A balanced-tier refund_resolver can reliably finalize deterministic billing decisions because the upstream strong-tier billing_policy_checker already supplies the matched policy, priority, action and approval requirement. Retaining the strong upstream checker and adding failure-based escalation preserves the two-stage validation structure while reducing unnecessary heavy-model usage.
- **Selection Reason**: `efficiency_pareto_win (score 1.000->1.000, usd -36.7%, tok -5.1%, lat -0.7%)`
- **Train → Held-Out Test**: `100.0%` → **`98.8%`**

```diff
--- gen-1-merge-1/tree.yaml
+++ gen-3-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-1-merge-1"
-parent_version: "gen-1-cand-1"
+version: "gen-3-cand-2"
+parent_version: "gen-2-cand-2"
 name: "support-router-multibranch"
 description: "Multi-branch customer support router benchmark (1 fast-path + 3 heterogeneous branches with dynamic escalation, 50 train / 50 strictly held-out test) for evaluating white-box decision-tree evolution."
@@ -42,7 +42,9 @@
         tools: []
       - id: "incident_commander"
+        escalate_when: "status != 'ok'"
+        escalate_to_tier: "strong"
         type: "agent"
         role: "Incident Commander"
-        model_tier: "strong"
+        model_tier: "balanced"
         tools: []
 
@@ -56,7 +58,9 @@
         tools: []
       - id: "refund_resolver"
+        escalate_when: "status != 'ok'"
+        escalate_to_tier: "strong"
         type: "agent"
         role: "Refund & Credit Resolver"
-        model_tier: "strong"
+        model_tier: "balanced"
         tools: []
```

## 4. Rolled-Back / Rejected Mutations (Experience Memory)

- `gen-1-cand-1` (`rolled_back`): outperformed by gen-1-merge-1 (quality_win (train score 0.964 -> 0.984, +0.020, usd -26.2%))
- `gen-1-cand-2` (`rolled_back`): outperformed by gen-1-merge-1 (quality_win (train score 0.964 -> 0.984, +0.020, usd -11.9%))
- `gen-2-cand-1` (`pruned_minibatch`): minibatch_pruned (score dipped 1.000 -> 0.988)
- `gen-2-cand-2` (`rolled_back`): train score regressed (1.000 -> 0.988)
- `gen-3-cand-1` (`pruned_minibatch`): minibatch_pruned (score regressed 1.000 -> 0.938)

## 5. Pareto Frontier & Evolution Efficiency

- **Minibatch Cascade**: `size=16` · `pruned=2`  
- **Lineage Merges**: `attempted=1` · `promoted=1`  
- **Active Pareto Frontier**: `entries=3` · `parent_switches=1`  
- **Budget Fuse**: `spent=$9.36024` · `exhausted=False`

| Genome ID | Gen | Train Score / Pass | Train Tokens | Train Cost (USD) | Avg Latency |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `gen-3-cand-2` | Gen 3 | 100.0% / 100.0% | 252038 | $0.55401 | 8960 ms |
| `gen-2-cand-2` | Gen 2 | 98.8% / 98.0% | 279841 | $0.79985 | 8490 ms |
| `gen-1-cand-1` | Gen 1 | 98.4% / 94.0% | 252451 | $1.08038 | 8458 ms |
