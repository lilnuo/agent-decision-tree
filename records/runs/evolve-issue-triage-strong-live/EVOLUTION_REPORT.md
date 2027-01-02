# Self-Evolving Decision Tree Report — `issue_triage_strong_baseline`

> **Run Mode**: `live_api` · **Timestamp**: `2027-01-02T13:21:50+08:00` · **Generations**: `3` · **Train/Held-Out Split**: `30 / 20`
> **Tier Models**: `{"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.2-astra"}` · **Mutator Model**: `gpt-6.3-astra`
> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.

## 1. Champion Evolution Curve (`Gen 0 → Gen K`)

| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Model Tokens | Mutation Applied | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | 90.0% / 70.0% | **95.0% / 85.0%** | 12049 ms | 329607 | $3.05100 | 329607 | Initial baseline (`Gen 0`) | OK |
| Gen 1 | `gen-1-cand-1` | 96.7% / 90.0% | **100.0% / 100.0%** | 13322 ms | 321389 | $2.99454 | 321389 | `mutate_prompt` (severity_assessor) | OK |
| Gen 3 | `gen-3-cand-2` | 95.8% / 90.0% | **100.0% / 100.0%** | 12624 ms | 317854 | $2.14844 | 201000 | `mutate_model_tier` (policy_verifier) | OK |

## 2. Evolutionary Lineage Graph (Mermaid)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Test: 95.0% | Train: 90.0%"]
    gen_1_cand_2["ROLLED BACK gen-1-cand-2<br/>mutate_prompt | Train: 90.0%"]
    gen_0 -.->|"reject"| gen_1_cand_2
    gen_1_cand_1["PROMOTED gen-1-cand-1<br/>mutate_prompt | Train: 96.7% Test: 100.0%"]
    gen_0 -->|"WIN"| gen_1_cand_1
    gen_2_cand_1["INVALID gen-2-cand-1<br/>mutate_prompt"]
    gen_1_cand_1 -.->|"invalid"| gen_2_cand_1
    gen_2_cand_2["ROLLED BACK gen-2-cand-2<br/>mutate_topology | Train: 95.0%"]
    gen_1_cand_1 -.->|"reject"| gen_2_cand_2
    gen_3_cand_1["ROLLED BACK gen-3-cand-1<br/>mutate_prompt | Train: 95.0%"]
    gen_1_cand_1 -.->|"reject"| gen_3_cand_1
    gen_3_cand_2["PROMOTED gen-3-cand-2<br/>mutate_model_tier | Train: 95.8% Test: 100.0%"]
    gen_1_cand_1 -->|"WIN"| gen_3_cand_2
```

## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)

### Gen 1 (`gen-1-cand-1`)
- **Hypothesis**: Clarifying impact thresholds and separating severity from immediate-page eligibility will address the repeated P0/P1 misses and avoid paging on persistent but non-active security exposure.
- **Selection Reason**: `quality_win (train score 0.900 -> 0.967, +0.067, usd +4.3%)`
- **Train → Held-Out Test**: `96.7%` → **`100.0%`**

```diff
--- gen-0/tree.yaml
+++ gen-1-cand-1/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-0-strong"
-parent_version: "none"
+version: "gen-1-cand-1"
+parent_version: "gen-0"
 name: "issue-triage-strong-baseline"
 description: "Hand-crafted strong Gen 0 baseline (3-stage all-strong pipeline, no naive urgent shortcut) to test whether adt evolve-loop can improve cost/latency Pareto efficiency via mutate_model_tier & mutate_topology without sacrificing held-out accuracy."
--- gen-0/prompts/severity_assessor.md
+++ gen-1-cand-1/prompts/severity_assessor.md
@@ -1,11 +1,14 @@
 # Severity & Team Assessor (`severity_assessor`)
 
-Combine the ticket text and verified signals in `upstream_blackboard` to produce the final structured triage decision.
+Combine the ticket text and verified signals in `upstream_blackboard` to produce the final structured triage decision. Judge impact from the described scope and current production behavior; do not infer that an issue is small merely because only one example or customer is named.
 
 Severity rubric:
-- `P0`: Active production security breach/cross-tenant data access, active production double-charging/payment failure, or total production outage/data loss. Usually `needs_immediate_page: true`.
-- `P1`: Major production degradation or high-impact bug/billing/security issue affecting many users, with no immediate active breach or full outage.
-- `P2`: Moderate functional bug, minor billing/UI glitch with workaround, or non-critical issue.
-- `P3`: Feature requests, cosmetic enhancements, documentation/UX polish, or low-impact nice-to-haves (even if labeled "URGENT" or "ASAP"). Always `needs_immediate_page: false`.
+- `P0`: Active production security breach or exposed credential/secret that is publicly accessible; active cross-tenant data access; active production payment failure such as double charging; or a total production outage/data loss. A committed signing secret in a public repository is an active exposure and is P0.
+- `P1`: Major production degradation or high-impact security, billing, or functional issue affecting many users, a meaningful portion of users, or a critical control/path, even when a workaround exists. Examples include widespread endpoint failures, material customer-facing checkout defects, repeated service failures, and security weaknesses that materially increase compromise risk without evidence of an active breach.
+- `P2`: Limited-impact functional or billing defects, isolated customer issues, minor glitches with a practical workaround, or low-risk security hardening requests.
+- `P3`: Questions, how-to requests, documentation or cosmetic corrections, and low-impact feature requests. A request to correct billing terminology or billing information in customer-facing material remains `billing` by category, but informational/documentation-only requests are P3.
+
+Paging rubric:
+Set `needs_immediate_page` to true only for an active production security exposure/breach, active production payment failure, or total production outage/data loss. Do not page solely for a serious vulnerability, weak control, delayed revocation, or a contained degradation unless the ticket establishes active exploitation/exposure or one of the other immediate-page conditions. Severity and paging are separate: P1 does not automatically mean page.
 
 Owner team mapping:
@@ -15,5 +18,5 @@
 - `feature` -> `product`
 
-Return valid JSON with:
+Use the verified category from `upstream_blackboard` unless the ticket's concrete technical substance clearly contradicts it; billing-related customer-facing content can be billing even when the defect is in a FAQ or other documentation. Return valid JSON with:
 - `summary`: concise 1-2 sentence final triage rationale
 - `referenced_files`: `[]`
```

### Gen 3 (`gen-3-cand-2`)
- **Hypothesis**: The policy verifier primarily performs bounded rule application, urgency filtering, and deterministic owner mapping, making it suitable for a balanced model. Retaining the verification stage preserves the independent policy signal whose removal previously reduced accuracy, while the strong classifier and final assessor continue handling ambiguous technical judgments.
- **Selection Reason**: `efficiency_pareto_win (score 0.967->0.958, usd -28.0%, tok -2.0%, lat -0.1%)`
- **Train → Held-Out Test**: `95.8%` → **`100.0%`**

```diff
--- gen-1-cand-1/tree.yaml
+++ gen-3-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-1-cand-1"
-parent_version: "gen-0"
+version: "gen-3-cand-2"
+parent_version: "gen-1-cand-1"
 name: "issue-triage-strong-baseline"
 description: "Hand-crafted strong Gen 0 baseline (3-stage all-strong pipeline, no naive urgent shortcut) to test whether adt evolve-loop can improve cost/latency Pareto efficiency via mutate_model_tier & mutate_topology without sacrificing held-out accuracy."
@@ -31,5 +31,5 @@
         type: "agent"
         role: "Urgency & Policy Verifier"
-        model_tier: "strong"
+        model_tier: "balanced"
         tools: []
       - id: "severity_assessor"
```

## 4. Rolled-Back / Rejected Mutations (Experience Memory)

- `gen-1-cand-2` (`rolled_back`): no_pareto_gain (score 0.900->0.900, usd +25.8%, tok +31.3%, lat -2.8%)
- `gen-2-cand-1` (`invalid`): new_prompt must be non-empty and <= 4500 chars
- `gen-2-cand-2` (`rolled_back`): train score regressed (0.967 -> 0.950)
- `gen-3-cand-1` (`rolled_back`): train score regressed (0.967 -> 0.950)
