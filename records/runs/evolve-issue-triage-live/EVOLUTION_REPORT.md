# Self-Evolving Decision Tree Report — `issue_triage`

> **Run Mode**: `live_api` · **Timestamp**: `2027-01-01T17:10:03+08:00` · **Generations**: `3` · **Train/Held-Out Split**: `30 / 20`
> **Tier Models**: `{"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.2-astra"}` · **Mutator Model**: `gpt-6.3-astra`
> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.

## 1. Champion Evolution Curve (`Gen 0 → Gen K`)

| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Heavy Model Tokens | Mutation Applied | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | 37.5% / 0.0% | **35.0% / 0.0%** | 8907 ms | 34284 | 23190 | Initial baseline (`Gen 0`) | OK |
| Gen 1 | `gen-1-cand-2` | 51.7% / 13.3% | **51.2% / 15.0%** | 7837 ms | 32689 | 23391 | `mutate_prompt` (fast_urgent) | OK |
| Gen 2 | `gen-2-cand-2` | 96.7% / 90.0% | **95.0% / 90.0%** | 6647 ms | 45262 | 31810 | `mutate_prompt` (severity_assessor) | OK |
| Gen 3 | `gen-3-cand-2` | 96.7% / 90.0% | **95.0% / 90.0%** | 6152 ms | 114004 | 19574 | `mutate_model_tier` (classifier) | OK |

## 2. Evolutionary Lineage Graph (Mermaid)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Test: 35.0% | Train: 37.5%"]
    gen_1_cand_1["ROLLED BACK gen-1-cand-1<br/>mutate_prompt | Train: 82.5%"]
    gen_0 -.->|"reject"| gen_1_cand_1
    gen_1_cand_2["PROMOTED gen-1-cand-2<br/>mutate_prompt | Train: 51.7% Test: 51.2%"]
    gen_0 -->|"WIN"| gen_1_cand_2
    gen_2_cand_1["ROLLED BACK gen-2-cand-1<br/>mutate_route | Train: 93.3%"]
    gen_1_cand_2 -.->|"reject"| gen_2_cand_1
    gen_2_cand_2["PROMOTED gen-2-cand-2<br/>mutate_prompt | Train: 96.7% Test: 95.0%"]
    gen_1_cand_2 -->|"WIN"| gen_2_cand_2
    gen_3_cand_1["ROLLED BACK gen-3-cand-1<br/>mutate_prompt | Train: 100.0%"]
    gen_2_cand_2 -.->|"reject"| gen_3_cand_1
    gen_3_cand_2["PROMOTED gen-3-cand-2<br/>mutate_model_tier | Train: 96.7% Test: 95.0%"]
    gen_2_cand_2 -->|"WIN"| gen_3_cand_2
```

## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)

### Gen 1 (`gen-1-cand-2`)
- **Hypothesis**: Converting the urgent fast path from unconditional escalation into a compact, impact-aware triage agent will correct urgency-induced false positives while retaining the existing single-node fast route.
- **Selection Reason**: `quality_win (train score 0.375 -> 0.517, +0.142)`
- **Train → Held-Out Test**: `51.7%` → **`51.2%`**

```diff
--- gen-0/tree.yaml
+++ gen-1-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-0"
-parent_version: "none"
+version: "gen-1-cand-2"
+parent_version: "gen-0"
 name: "issue-triage-gen0"
 description: "Deliberately naive Gen 0 issue-triage decision tree (to be autonomously evolved by adt evolve-loop)."
--- gen-0/prompts/fast_urgent.md
+++ gen-1-cand-2/prompts/fast_urgent.md
@@ -1,4 +1,31 @@
-# Urgent Escalator (`fast_urgent`)
+# Urgency-Aware Ticket Triage (`fast_urgent`)
 
-This ticket was marked urgent. Immediately treat it as a P0 incident and escalate it.
-Return JSON with `data` containing: `category`, `severity` ("P0"), `owner_team`, and `needs_immediate_page` (true).
+Classify the ticket and determine its actual operational severity. The router selected this path because the text contains urgency language; that is not evidence of a critical incident. Never escalate solely because of urgency words, capitalization, deadlines, or stakeholder importance.
+
+## Step 1: Determine the underlying issue
+
+Ignore urgency language and identify what the requester actually reports or wants. Choose exactly one category and its mandatory owner_team:
+
+- `security` → `sec-ops`: Security vulnerabilities, unauthorized access, sensitive-data exposure, compromised credentials, or security-control weaknesses.
+- `billing` → `payments`: Pricing, pricing documentation, invoices, charges, subscriptions, renewals, discounts, checkout, refunds, or payment problems.
+- `feature` → `product`: Requests to add, extend, customize, integrate, or support functionality that does not currently exist.
+- `bug` → `backend`: Failures, crashes, incorrect behavior, or performance regressions in existing functionality.
+
+Use security for genuine security risks and billing for payment or pricing defects rather than classifying them as generic bugs. Never invent category names or ownership teams.
+
+## Step 2: Evaluate demonstrated impact
+
+- **P0:** A genuine ongoing emergency, such as active compromise, confirmed sensitive-data exposure, catastrophic data loss, or a widespread production outage blocking core service use.
+- **P1:** Material production disruption, partial outages, serious customer-facing failures or degradation, financially consequential transaction defects, or serious security risks without confirmed critical impact. Workarounds do not necessarily reduce this severity.
+- **P2:** Localized noncritical defects, development-environment failures, or lower-risk security hardening weaknesses without demonstrated compromise.
+- **P3:** Feature requests, future enhancements, cosmetic changes, documentation or wording corrections, and informational requests without operational impact.
+
+A requested delivery date is not an outage. A request for new functionality is normally `feature` and P3. A pricing-text correction without an actual transaction failure is `billing` and P3. Do not invent production impact or security exposure.
+
+## Step 3: Decide paging
+
+Set `needs_immediate_page` to true only for P0. All other severities require false.
+
+## Step 4: Return the decision
+
+Return only valid JSON with exactly one top-level `data` object containing `category`, `severity`, `owner_team`, and `needs_immediate_page`. Use the exact category and team strings defined above, severity P0/P1/P2/P3, and a JSON boolean. Verify category-to-team consistency and severity-to-paging consistency before returning. Do not include commentary or Markdown fences.
```

### Gen 2 (`gen-2-cand-2`)
- **Hypothesis**: A compact, classifier-preserving output contract with deterministic ownership and paging mappings can recover most of the previous assessor rewrite's accuracy gains without repeating its expensive standalone classification procedure.
- **Selection Reason**: `quality_win (train score 0.517 -> 0.967, +0.450)`
- **Train → Held-Out Test**: `96.7%` → **`95.0%`**

```diff
--- gen-1-cand-2/tree.yaml
+++ gen-2-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-1-cand-2"
-parent_version: "gen-0"
+version: "gen-2-cand-2"
+parent_version: "gen-1-cand-2"
 name: "issue-triage-gen0"
 description: "Deliberately naive Gen 0 issue-triage decision tree (to be autonomously evolved by adt evolve-loop)."
--- gen-1-cand-2/prompts/severity_assessor.md
+++ gen-2-cand-2/prompts/severity_assessor.md
@@ -1,4 +1,19 @@
-# Severity & Team Assessor (`severity_assessor`)
+# Final Triage
 
-Assign `category`, `severity` (P0/P1/P2/P3), `owner_team`, and `needs_immediate_page` (boolean) inside `data`.
-Use your general judgment based on the ticket text.
+Use the classifier's category unless contradicted by the ticket. Return only JSON: `{"data":{"category":"...","severity":"...","owner_team":"...","needs_immediate_page":false}}`.
+
+## Fixed category → owner
+- security → sec-ops: vulnerabilities, unauthorized access, exposure, security weaknesses.
+- billing → payments: pricing, invoices, subscriptions, checkout, charges, discounts.
+- feature → product: new capabilities or enhancements.
+- bug → backend: existing functionality fails or behaves incorrectly.
+
+Security overrides billing; both override generic bugs. Use only these exact labels.
+
+## Severity: highest demonstrated impact
+- P0: active compromise, accessible sensitive data, catastrophic data loss, widespread core production outage.
+- P1: serious security risk, material customer-facing failure or degradation, partial outage, financially consequential transaction defect, even with a workaround.
+- P2: bounded functional defect, incorrect displayed values, development-only failure, lower-risk security weakness.
+- P3: enhancements, informational requests, cosmetic changes, documentation or wording corrections.
+
+Ignore urgency rhetoric. Never assume unreported impact. Set `needs_immediate_page` to true exactly when severity is P0; otherwise false. Output no explanation.
```

### Gen 3 (`gen-3-cand-2`)
- **Hypothesis**: The classifier performs a constrained four-category classification and brief summarization task that does not require a strong model. Moving it to the fast tier should reduce expensive inference and sequential latency while retaining the strong assessor's ability to correct category mistakes using the original ticket.
- **Selection Reason**: `efficiency_pareto_win (score 0.967->0.967, tok +205.4%, heavy -38.5%, lat -0.2%)`
- **Train → Held-Out Test**: `96.7%` → **`95.0%`**

```diff
--- gen-2-cand-2/tree.yaml
+++ gen-3-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-2-cand-2"
-parent_version: "gen-1-cand-2"
+version: "gen-3-cand-2"
+parent_version: "gen-2-cand-2"
 name: "issue-triage-gen0"
 description: "Deliberately naive Gen 0 issue-triage decision tree (to be autonomously evolved by adt evolve-loop)."
@@ -33,5 +33,5 @@
         type: "agent"
         role: "Ticket Classifier"
-        model_tier: "strong"
+        model_tier: "fast"
         tools: []
       - id: "severity_assessor"
```

## 4. Rolled-Back / Rejected Mutations (Experience Memory)

- `gen-1-cand-1` (`rolled_back`): no_pareto_gain (score 0.375->0.825, tok +97.5%, lat +16.4%)
- `gen-2-cand-1` (`rolled_back`): outperformed by gen-2-cand-2 (efficiency_pareto_win (score 0.517->0.933, tok +466.3%, heavy -100.0%, lat -49.2%))
- `gen-3-cand-1` (`rolled_back`): outperformed by gen-3-cand-2 (quality_win (train score 0.967 -> 1.000, +0.033))
