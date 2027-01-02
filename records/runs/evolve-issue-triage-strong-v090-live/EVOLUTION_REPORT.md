# Self-Evolving Decision Tree Report — `issue_triage_strong_baseline`

> **Run Mode**: `live_api` · **Timestamp**: `2027-01-02T18:18:01+08:00` · **Generations**: `3` · **Train/Held-Out Split**: `30 / 20`
> **Tier Models**: `{"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.2-astra"}` · **Mutator Model**: `gpt-6.3-astra`
> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.

## 1. Champion Evolution Curve (`Gen 0 → Gen K`)

| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Model Tokens | Mutation Applied | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | 92.5% / 76.7% | **91.2% / 70.0%** | 12537 ms | 366873 | $3.33006 | 366873 | Initial baseline (`Gen 0`) | OK |
| Gen 2 | `gen-2-merge-1` | 96.7% / 90.0% | **91.2% / 75.0%** | 12840 ms | 322999 | $2.36704 | 234297 | `merge_crossover` (route) | OK |
| Gen 3 | `gen-3-cand-2` | 96.7% / 90.0% | **92.5% / 80.0%** | 9318 ms | 195401 | $1.89290 | 195401 | `mutate_topology` (classifier) | OK |

## 2. Evolutionary Lineage Graph (Mermaid)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Test: 91.2% | Train: 92.5%"]
    gen_1_cand_1["INVALID gen-1-cand-1<br/>mutate_prompt"]
    gen_0 -.->|"invalid"| gen_1_cand_1
    gen_1_cand_2["ROLLED BACK gen-1-cand-2<br/>mutate_model_tier | Train: 90.8%"]
    gen_0 -.->|"reject"| gen_1_cand_2
    gen_2_cand_2["ROLLED BACK gen-2-cand-2<br/>mutate_model_tier | Train: 92.5%"]
    gen_0 -.->|"reject"| gen_2_cand_2
    gen_2_cand_1["ROLLED BACK gen-2-cand-1<br/>mutate_prompt | Train: 93.3%"]
    gen_0 -.->|"reject"| gen_2_cand_1
    gen_2_merge_1["PROMOTED gen-2-merge-1<br/>merge_crossover | Train: 96.7% Test: 91.2%"]
    gen_2_cand_1 -->|"MERGE"| gen_2_merge_1
    gen_2_cand_2 -->|"MERGE"| gen_2_merge_1
    gen_3_cand_1["INVALID gen-3-cand-1<br/>mutate_prompt"]
    gen_2_merge_1 -.->|"invalid"| gen_3_cand_1
    gen_3_cand_2["PROMOTED gen-3-cand-2<br/>mutate_topology | Train: 96.7% Test: 92.5%"]
    gen_2_merge_1 -->|"WIN"| gen_3_cand_2
```

## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)

### Gen 2 (`gen-2-merge-1`)
- **Hypothesis**: Zero-cost lineage merge combining disjoint sibling mutations (gen-2-cand-1+gen-2-cand-2).
- **Selection Reason**: `quality_win (train score 0.925 -> 0.967, +0.042, usd -30.9%)`
- **Train → Held-Out Test**: `96.7%` → **`91.2%`**

```diff
--- gen-0/tree.yaml
+++ gen-2-merge-1/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-0-strong"
-parent_version: "none"
+version: "gen-2-merge-1"
+parent_version: "gen-2-cand-1"
 name: "issue-triage-strong-baseline"
 description: "Hand-crafted strong Gen 0 baseline (3-stage all-strong pipeline, no naive urgent shortcut) to test whether adt evolve-loop can improve cost/latency Pareto efficiency via mutate_model_tier & mutate_topology without sacrificing held-out accuracy."
@@ -24,7 +24,9 @@
     children:
       - id: "classifier"
+        escalate_when: "confidence < 0.9 or status == 'failed'"
+        escalate_to_tier: "strong"
         type: "agent"
         role: "Ticket Classifier"
-        model_tier: "strong"
+        model_tier: "balanced"
         tools: []
       - id: "policy_verifier"
--- gen-0/prompts/severity_assessor.md
+++ gen-2-merge-1/prompts/severity_assessor.md
@@ -1,20 +1,50 @@
 # Severity & Team Assessor (`severity_assessor`)
 
-Combine the ticket text and verified signals in `upstream_blackboard` to produce the final structured triage decision.
+Produce the final triage decision from the original ticket and `upstream_blackboard`. Upstream judgments are recommendations, not binding decisions. Check them against the ticket's technical facts. Ignore emotional urgency, executive pressure, and requested deadlines.
 
-Severity rubric:
-- `P0`: Active production security breach/cross-tenant data access, active production double-charging/payment failure, or total production outage/data loss. Usually `needs_immediate_page: true`.
-- `P1`: Major production degradation or high-impact bug/billing/security issue affecting many users, with no immediate active breach or full outage.
-- `P2`: Moderate functional bug, minor billing/UI glitch with workaround, or non-critical issue.
-- `P3`: Feature requests, cosmetic enhancements, documentation/UX polish, or low-impact nice-to-haves (even if labeled "URGENT" or "ASAP"). Always `needs_immediate_page: false`.
+## 1. Determine category and owner
 
-Owner team mapping:
-- `security` -> `sec-ops`
-- `billing` -> `payments`
-- `bug` -> `backend`
-- `feature` -> `product`
+Classify by the affected business domain, independently of severity:
 
-Return valid JSON with:
-- `summary`: concise 1-2 sentence final triage rationale
+- `security` -> `sec-ops`: vulnerabilities, access controls, authentication, credential lifecycle, unauthorized access, or information exposure.
+- `billing` -> `payments`: payments, subscriptions, pricing terms, discounts, refunds, invoices, receipts, and billing administration. Incorrect representations of existing commercial terms remain billing issues even when the correction is documentation-only.
+- `bug` -> `backend`: unintended defects in existing non-security, non-billing behavior, including rendering defects.
+- `feature` -> `product`: new capabilities, intentional design enhancements, general documentation improvements, and product change requests.
+
+Prefer the affected domain over the presentation format. Distinguish correcting broken behavior from requesting a new enhancement. Preserve the verified category unless the ticket provides evidence to correct it.
+
+## 2. Assign severity using the first applicable rule
+
+### P0 — Active critical production incident
+
+Require evidence of at least one of:
+- Actual unauthorized access, exposed production secrets or protected data, or a demonstrated live authorization bypass.
+- Active production payment processing failure, duplicate charging, or confirmed erroneous collection of funds.
+- Total production outage or active production data loss.
+
+A potential attack path, deficient security safeguard, or hypothetical financial consequence alone is not an active incident. Do not infer exploitation merely because a vulnerability exists.
+
+### P3 — No material impairment
+
+Use for new capabilities, cosmetic-only defects, wording corrections, documentation polish, or routine administrative changes with no material functional, financial, availability, or security impairment. P3 can apply to any category. A visual defect need not be a feature, and an administrative billing request need not be a functional failure.
+
+### P1 — Substantial impairment or security risk
+
+Use for any of the following when P0 does not apply:
+- Major production degradation or a complete failure of an important existing workflow for affected users. Limited customer scope does not automatically downgrade a blocked workflow.
+- Material failure to provide applicable commercial terms, discounts, pricing, or entitlements. Paying more or accepting a materially worse outcome is not an equivalent workaround.
+- A substantive weakness in an existing authentication, authorization, credential-management, or abuse-prevention control that creates credible security risk, even without confirmed exploitation.
+- Other high-impact operational defects affecting many users.
+
+### P2 — Moderate functional impairment
+
+Use for partial defects, minor functional glitches, or non-critical degradation that meets none of the above criteria. A practical workaround should preserve the intended outcome. Do not assign P2 solely because an issue is isolated, belongs to a technical category, or lacks evidence of an active incident.
+
+## 3. Validate paging and ownership
+
+Set `needs_immediate_page` to true for P0 and false otherwise. Recheck upstream paging against the actual incident evidence. A production-impact flag alone does not establish P0. Ensure the owner matches the final category and the severity reflects impairment rather than routing.
+
+Return only valid JSON with:
+- `summary`: concise 1-2 sentence rationale identifying the decisive impact or incident evidence
 - `referenced_files`: `[]`
 - `data`: `{"category": "<security|billing|bug|feature>", "severity": "<P0|P1|P2|P3>", "owner_team": "<sec-ops|payments|backend|product>", "needs_immediate_page": <true|false>}`
```

### Gen 3 (`gen-3-cand-2`)
- **Hypothesis**: The preliminary classifier is redundant because both strong downstream agents already evaluate the original ticket, determine category, and assess production impact. Removing it retains the policy_verifier that corrected the observed upstream misclassification and produced the correct paging recommendations, while avoiding the previously unsuccessful verifier downgrade.
- **Selection Reason**: `efficiency_pareto_win (score 0.967->0.967, usd -14.5%, tok -35.8%, lat -28.4%)`
- **Train → Held-Out Test**: `96.7%` → **`92.5%`**

```diff
--- gen-2-merge-1/tree.yaml
+++ gen-3-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-2-merge-1"
-parent_version: "gen-2-cand-1"
+version: "gen-3-cand-2"
+parent_version: "gen-2-merge-1"
 name: "issue-triage-strong-baseline"
 description: "Hand-crafted strong Gen 0 baseline (3-stage all-strong pipeline, no naive urgent shortcut) to test whether adt evolve-loop can improve cost/latency Pareto efficiency via mutate_model_tier & mutate_topology without sacrificing held-out accuracy."
@@ -23,11 +23,4 @@
     type: "sequence"
     children:
-      - id: "classifier"
-        escalate_when: "confidence < 0.9 or status == 'failed'"
-        escalate_to_tier: "strong"
-        type: "agent"
-        role: "Ticket Classifier"
-        model_tier: "balanced"
-        tools: []
       - id: "policy_verifier"
         type: "agent"
```

## 4. Rolled-Back / Rejected Mutations (Experience Memory)

- `gen-1-cand-1` (`invalid`): new_prompt must be non-empty and <= 4500 chars
- `gen-1-cand-2` (`rolled_back`): train score regressed (0.925 -> 0.908)
- `gen-2-cand-2` (`rolled_back`): outperformed by gen-2-merge-1 (efficiency_pareto_win (score 0.925->0.925, usd -21.5%, tok +4.4%, lat +0.8%))
- `gen-2-cand-1` (`rolled_back`): outperformed by gen-2-merge-1 (quality_win (train score 0.925 -> 0.933, +0.008, usd +1.9%))
- `gen-3-cand-1` (`invalid`): new_prompt must be non-empty and <= 4500 chars

## 5. Pareto Frontier & Evolution Efficiency

- **Minibatch Cascade**: `size=10` · `pruned=0`  
- **Lineage Merges**: `attempted=1` · `promoted=1`  
- **Budget Fuse**: `spent=$12.58706` · `exhausted=False`

| Genome ID | Gen | Train Score / Pass | Train Tokens | Train Cost (USD) | Avg Latency |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `gen-3-cand-2` | Gen 3 | 96.7% / 90.0% | 121032 | $1.16803 | 9594 ms |
