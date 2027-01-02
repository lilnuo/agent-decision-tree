# agent-decision-tree (`adt`)

[![CI](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml/badge.svg)](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)

**English** | [简体中文](README_CN.md)

**A zero-dependency, white-box Self-Evolving Agent Decision Tree Engine (`adt evolve-loop`).**

Define any agent workflow as a transparent YAML decision tree + Markdown node policies (`tree.yaml` + `prompts/*.md`). Give it a training split, a strictly isolated held-out test split, and a 20-line Python evaluator — one command autonomously evolves the tree across generations: reflecting on training errors, rewriting prompts, tuning routing rules, downgrading lightweight nodes to fast models, pruning redundant hops, rolling back regressions, and emitting a **Mermaid evolution lineage + per-generation `git diff`**.

---

## Live Proof: Zero-Human-Intervention Evolution (`Gen 0 → Gen 3`)

On [`examples/issue_triage/`](examples/issue_triage/) (`30 train` + `20 strictly held-out test`; the Mutator **never sees `test.jsonl`**), running one command against live public APIs (`fast=gpt-6-sol`, `balanced=gpt-6.2-sol`, `strong=gpt-6.2-astra`, `mutator=gpt-6.3-astra`) completed 3 generations in **7m 51s**:

| Gen | Genome ID | Train Score | **Held-Out Test / Exact Pass** | Test Avg Latency | Total Tokens (Train+Test) | Heavy-Model Tokens | Autonomous Mutation Discovered | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| **Gen 0** | `gen-0` | `37.5%` | **`35.0%` / `0.0%`** | `8,907 ms` | `34,284` | `23,190` | Naive baseline tree (broken `urgent` shortcut) | OK |
| **Gen 1** | `gen-1-cand-2` | `51.7%` | **`51.2%` / `15.0%`** | `7,837 ms` | `32,689` | `23,391` | `mutate_prompt` (rewrote `fast_urgent` to filter fake urgency) | OK |
| **Gen 2** | `gen-2-cand-2` | `96.7%` | **`95.0%` / `90.0%`** | `6,647 ms` | `45,262` | `31,810` | `mutate_prompt` (learned security/billing/severity rules from rollback log) | OK |
| **Gen 3\*** | `gen-3-cand-2` | `96.7%` | **`95.0%` / `90.0%`** | **`6,152 ms` (`-30.9%`)** | `114,004`\* | **`19,574` (`-38.5%`)** | `mutate_model_tier` (downgraded `classifier` from `strong` → `fast`) | OK |

> **\*Honest Audit Note (Gen 3 Token Anomaly)**: In that pre-guardrail `v0.7.0` run, `gen-3-cand-2` cut heavy-model tokens by `-38.5%` and latency by `-30.9%`, **but total tokens spiked (`45,262 → 114,004`, train `+205.4%`)** because the fast model (`gpt-6-sol`) became verbose (`76,442` tokens on train). The historical raw JSON in `records/runs/evolve-issue-triage-live/` is left untouched per our No-Fabrication Rule. **`v0.8.0` closes this loophole** by wiring `GatewayRouter` + real USD cost (`--providers` / `--tier-prices`) and strict token-explosion caps (`tok_ratio <= 1.50` with pricing, `<= 1.15` without pricing) directly into `pareto_compare`. No new live API numbers are claimed until re-run.

Full lineage, unified diffs, and raw JSON: [`records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md`](records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Held-Out Test: 35.0% (0% pass)"]
    gen_1_cand_1["ROLLED BACK gen-1-cand-1<br/>mutate_prompt | Token budget guard"]
    gen_1_cand_2["PROMOTED Gen 1<br/>mutate_prompt (fast_urgent) | Test: 51.2%"]
    gen_2_cand_1["ROLLED BACK gen-2-cand-1<br/>mutate_route | Outperformed by sibling"]
    gen_2_cand_2["PROMOTED Gen 2<br/>mutate_prompt (severity_assessor) | Test: 95.0% (90% pass)"]
    gen_3_cand_2["PROMOTED Gen 3<br/>mutate_model_tier (classifier: strong→fast) | Test: 95.0%, Heavy -38.5%"]

    gen_0 -.->|"reject"| gen_1_cand_1
    gen_0 -->|"WIN"| gen_1_cand_2
    gen_1_cand_2 -.->|"reject"| gen_2_cand_1
    gen_1_cand_2 -->|"WIN"| gen_2_cand_2
    gen_2_cand_2 -->|"WIN"| gen_3_cand_2
```

### 2. Anti-Strawman Live Proof: Evolving a Strong Hand-Crafted Baseline (Real USD Pareto)

On [`examples/issue_triage_strong_baseline/`](examples/issue_triage_strong_baseline/) (exact same `30 train / 20 held-out` split, **hand-crafted 3-stage all-`strong` Gen 0** already hitting `95.0%` held-out), `v0.8.0` ran 3 generations with real USD pricing (`--tier-prices`, Standard-tier rates: `gpt-6-sol`/`6.2-sol` `\$2/\$10`, `gpt-6.2-astra`/`6.3-astra` `\$8/\$40` per 1M, excluding cache discounts):

| Gen | Genome ID | Train Score / Pass | **Held-Out Test / Exact Pass** | Test Avg Latency | Total Tokens (Train+Test) | **Cost (USD)** | Heavy-Model Tokens | Autonomous Mutation Discovered | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| **Gen 0** | `gen-0` | `90.0%` / `70.0%` | **`95.0%` / `85.0%`** | `12,049 ms` | `329,607` | **`$3.05100`** | `329,607` | Hand-crafted 3-stage all-`strong` baseline | OK |
| **Gen 1** | `gen-1-cand-1` | `96.7%` / `90.0%` | **`100.0%` / `100.0%`** | `13,322 ms` | `321,389` | `$2.99454` | `321,389` | `mutate_prompt` (`severity_assessor`: impact/paging rubric) | OK |
| **Gen 3** | `gen-3-cand-2` | `95.8%` / `90.0%` | **`100.0%` / `100.0%`** | `12,624 ms` (`+4.8%`) | **`317,854` (`-3.6%`)** | **`$2.14844` (`-29.6%`)** | **`201,000` (`-39.0%`)** | `mutate_model_tier` (`policy_verifier`: `strong` → `balanced`) | OK |

> **Honest Note**: Gen 2 rolled back both candidates (one prompt > 4,500 chars rejected by validator; one `mutate_topology` removal dropped train `96.7% → 95.0%`). In Gen 3, the Mutator read that rollback history and kept `policy_verifier` while downgrading it to `balanced`, cutting USD cost **`-29.6%`** and total tokens **`-3.6%`** (no token explosion). Held-out latency ticked up slightly (`+4.8%`), mutator overhead was `20,848` tokens, and `N = 20` is a small held-out split. Full report: [`records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md`](records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md).

---

## Why `adt`? (Comparison vs. Alternatives)

| Dimension | `agent-decision-tree` (`adt`) | DSPy / TextGrad | LangGraph / CrewAI | Promptfoo |
| :--- | :--- | :--- | :--- | :--- |
| **Runtime Dependencies** | **Zero** (pure Python 3.10+ stdlib) | Heavy ML/SDK stack | Heavy graph/SDK stack | Node.js + config |
| **Evolution Output** | **White-box `tree.yaml` + `prompts/*.md` + `git diff`** | Compiled optimizer state | Static (manual edits) | Eval reports only |
| **Optimization Scope** | **Joint**: prompts + routing rules + fast/strong model tiers + topology pruning | Primarily prompts / few-shot | Manual wiring | Eval matrix only |
| **Overfit & Rollback Guard** | **Strict held-out test isolation + `experience_log.jsonl` + Pareto rollback** | Manual split discipline | None built-in | Manual assertions |

---

## 3-Minute Quick Start

### 1. Install (Zero External Dependencies)

```bash
git clone https://github.com/lilnuo/agent-decision-tree.git
cd agent-decision-tree
pip install -e .
```

### 2. Watch a Decision Tree Evolve Across 3 Generations

`adt` auto-loads `.env` from the current directory (or `.adt/.env`) without overwriting existing environment variables and resolves macOS system CA certificates out of the box (strict `CERT_REQUIRED` TLS).

```bash
export ADT_API_KEY="sk-your-key"
export ADT_BASE_URL="https://api.openai.com/v1"   # or any OpenAI-compatible gateway

# Task #1: Naive Gen 0 -> self-evolve accuracy + real USD cost Pareto
# Option A: Route through multi-provider GatewayRouter (`providers.yaml`)
adt evolve-loop \
  --task-dir examples/issue_triage \
  --out-dir archive/my_evolve_run \
  --generations 3 \
  --candidates-per-gen 2 \
  --providers config/providers.yaml \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o

# Option B: Single endpoint with explicit USD per-1M pricing map (`[input_usd, output_usd]`)
adt evolve-loop \
  --task-dir examples/issue_triage \
  --out-dir archive/my_evolve_run \
  --generations 3 \
  --candidates-per-gen 2 \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o \
  --tier-prices '{"fast":[0.15,0.60],"balanced":[0.15,0.60],"strong":[2.50,10.00]}'
```

### 3. Anti-Strawman Test: Evolving a Strong Hand-Crafted Baseline

Want to test whether `adt evolve-loop` still improves real USD cost / latency Pareto efficiency when an engineer has **already written a strong 3-stage Gen 0** (all nodes conservatively on `strong` tier, no broken shortcuts)? Run [`examples/issue_triage_strong_baseline/`](examples/issue_triage_strong_baseline/):

```bash
adt evolve-loop \
  --task-dir examples/issue_triage_strong_baseline \
  --out-dir records/runs/evolve-issue-triage-strong-live \
  --generations 3 \
  --candidates-per-gen 2 \
  --providers config/providers.yaml \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o
```

Inspect `EVOLUTION_REPORT.md` and `champion/` after completion for the exact Pareto trajectory, Mermaid lineage, and unified diffs.

### 4. Bring Your Own Task

Drop 4 files into any directory:

```text
my_task/
├── tree.yaml        # Initial Gen 0 decision tree
├── prompts/         # Initial Markdown SOP per node
├── train.jsonl      # Training split visible to the LLM Mutator
├── test.jsonl       # Strictly held-out test split (never shown to Mutator)
└── evaluator.py     # evaluate(task, state) -> {"score": 0..1, "passed": bool, "feedback": str}
```

Then run `adt evolve-loop --task-dir my_task --generations 5`.

---

## Complete Honest Benchmark Ledger

> Following [`records/LEDGER.md`](records/LEDGER.md): deterministic CI regression gates, held-out blind suites, and live public-API runs are **strictly separated**. Every gain and every engineering trade-off is reported verbatim from raw JSON artifacts.

| Benchmark | Mode / Models | Verified Result & Honest Trade-Offs | Artifacts |
| :--- | :--- | :--- | :--- |
| **Self-Evolving Tree (`examples/issue_triage`)** | `live_api` (`30 train / 20 held-out`, `gpt-6-sol` + `6.2-astra` + `6.3-astra`) | Pre-guardrail `v0.7.0` run `Gen 0 → Gen 3`: held-out score **`35.0% → 95.0%`** (`0% → 90%` exact pass), latency **`-30.9%`**, heavy-model tokens **`-38.5%`**, `OVERFIT=False` (caveat: Gen 3 total tokens spiked `45,262 → 114,004`, train `+205.4%`; fixed in `v0.8.0` USD Pareto + token caps) | [EVOLUTION_REPORT.md](records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md) · [op-0021](records/operations/op-0021-v070-self-evolving-tree-engine.md) · [op-0022](records/operations/op-0022-v080-refocus-cost-pareto-and-cleanup.md) |
| **Strong-Baseline Pareto (`examples/issue_triage_strong_baseline`)** | `live_api` (`30 train / 20 held-out`, `gpt-6-sol` + `6.2-sol` + `6.2-astra` + `6.3-astra`, `$2/$10` & `$8/$40` per 1M) | **`v0.8.0`**: held-out **`95.0%/85.0% → 100.0%/100.0%`**, cost **`$3.05100 → $2.14844` (`-29.6%`)**, tok **`-3.6%`**, lat `+4.8%`. **`v0.9.0`** (merge + traces + escalation): **`gen-2-merge-1` beat both parents** (0 extra Mutator calls), `gen-3-cand-2` pruned `classifier` for cost **`$3.33006 → $1.89290` (`-43.2%`)**, tok **`-46.7%`**, lat **`-25.7%`**, held-out `91.2%/70.0% → 92.5%/80.0%` (honest caveats: 2/6 prompts >4.5k chars, `pruned=0`, `$12.59` vs `$12.0` cap) | [v0.8.0](records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md) · [v0.9.0](records/runs/evolve-issue-triage-strong-v090-live/EVOLUTION_REPORT.md) · [A/B](records/comparisons/v080-vs-v090-strong-baseline-ablation.md) |
| **Code Repo Audit A/B (`examples/code_repo_audit`)** | `live_api` (`m2_real_e2e_v1`, `N = 10`) | **All-Strong** (`gpt-6.3-astra`): F1 **`69.6%`** vs Fair Single-Turn `48.9%` (10/10 wins; trade-off: `2.72x` tokens). **Tiered Mixed**: F1 **`61.6%`** (`+12.7pp`), P50 **`34.9s`** (**`32.9%` faster** than single-turn), heavy-model tokens **`91.4k`** (**`-13.3%`** vs single-turn) | [4-Way Pareto](records/comparisons/m2-live-4way-pareto-gpt63-tiered.md) · [fail-005](records/failures/fail-005-live-api-amnesia-and-blind-reads.md) |
| **20-Task Immutable Blind Suite (`e2e_blind_v1`)** | `local` (12 adversarial negation + 8 unseen repos) | Routing **`50.0% → 95.0%`**; end-to-end pass **`65.0%`** (7 remaining misses transparently documented in `fail-004`) | [op-0017](records/operations/op-0017-hybrid-router-and-blind-benchmark-v050rc6.md) · [fail-004](records/failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) |
| **Multi-Branch Support Router (`examples/support_router_multibranch`)** | `live_api` (`50 train / 50 held-out`, `gpt-6-sol` + `6.2-sol` + `6.2-astra` + `6.3-astra`, 3-tuple cached pricing) | **`v0.10.0`** (`14m38s`, `$9.36` vs `$16.0` cap): held-out **`98.4%/94.0% → 98.8%/98.0%`**, heavy tokens **`-51.9%`**, cached USD **`$2.71173 → $1.25017` (`-53.9%`)**, total tok `-4.2%`, lat `+12.6%`, `OVERFIT=False` (`0/6` invalid, `minibatch_pruned=2`, `merge=1/1`, `frontier_parent_switches=1`; caveat: cached USD reflects both tier downgrade and cache warmup variance) | [EVOLUTION_REPORT.md](records/runs/evolve-support-router-multibranch-v010-live/EVOLUTION_REPORT.md) · [op-0028](records/operations/op-0028-v010-multibranch-live-api-run.md) |
| **Self-Evolving ADT's Own Tree (`examples/self_evolve_adt`)** | `live_api` (`12 train / 8 held-out`, `tree.yaml v0.1.1 → v0.1.2`, `gpt-6-sol` + `6.2-sol` + `6.2-astra` + `6.3-astra`) | **`v0.11.0`** (`31m08s`, `$13.77` vs `$16.0` cap): autonomously removed bogus `3~8` minimum-ref rule in `repo_mapper.md`; held-out **`66.0%/25.0% → 75.0%/62.5%`**, latency **`-33.1%`**, `failed_calls 1/1→0/0`, `OVERFIT=False` (honest trade-off: list-price USD **`+6.5%`**, billed `-2.7%`, tokens `+10.4%`); gated backport passed | [EVOLUTION_REPORT.md](records/runs/evolve-self-adt-v011-live/EVOLUTION_REPORT.md) · [op-0029](records/operations/op-0029-v011-self-evolve-adt-own-tree.md) |
| **CI Deterministic Regression Gates** | `local` (111 unit tests + 5 suites / 23 tasks) | All 5 regression gates **100.0%**, `e2e_blind_v1` route **95.0%**, Python 3.10–3.12 CI green | [LEDGER.md](records/LEDGER.md) · [ci.yml](.github/workflows/ci.yml) |

---

## Optional Extensions (Repo Audit, MCP Server, Durable Memory)

The primary focus of `agent-decision-tree` (`v0.11.0`) is the white-box **self-evolving decision-tree engine** (`adt evolve-loop`) plus its **multi-provider `GatewayRouter`**. In `v0.9.0`, the engine incorporated ideas from GEPA, OpenEvolve/ShinkaEvolve, and cascade routing: per-node `node_traces` credit assignment, two-stage minibatch cascade screening (`--minibatch-size`), a hard USD budget fuse (`--max-budget-usd`), a non-dominated Pareto frontier archive with zero-LLM-cost lineage-aware modular crossover (`merge_crossover`), and runtime dynamic model escalation (`escalate_to_tier` / `escalate_when`). In `v0.10.0`, we added an AST private-attribute guard (`_`), auto-injected escalation contracts + draft handoff, 3-tuple cache-aware USD pricing (`[in, out, cached_read]`), an active Pareto frontier feedback loop (`pareto_inspirations` + stall-triggered frontier parent switching with backward-compatible mutator signature checks), split `auto_evolve.py` into 5 focused modules (`genome.py`, `pareto.py`, `mutator.py`, `report.py`, `runner.py` + thin 65-line facade), narrowed broad exception handlers, and added the 100-task `examples/support_router_multibranch/` benchmark (`50 train / 50 held-out`). Legacy single-layer `reflect`/`evolve` wrappers and the unrelated PR-review script were removed in `v0.8.0` to keep the core focused.

The same zero-dependency runtime also includes optional utilities:

- **Tool-Augmented Code Repo Audit (`examples/code_repo_audit/`, `adt run`)**: Deterministic repo tools with path confinement, secret redaction, and safe test runner.
- **Native MCP stdio Server (`adt serve-mcp`)**: Connect directly to Cursor, Claude Code, or Antigravity (`adt init` scaffolds templates and prints copy-paste MCP config).
- **Durable Repo Memory (`adt memory`)**: Namespace-isolated `.adt/memory/` store with write-protection, `git_head_sha` bidirectional provenance, `stale` detection, and idempotency-key deduplication.

```bash
# Run full unit test suite (zero external dependencies)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Start zero-dependency MCP stdio server
adt serve-mcp --default-repo /path/to/your-repo

# Add a protected architectural constraint to .adt/memory/
adt memory add --type system_constraint --title "Require SQLite WAL" --content "All write connections must enable WAL + BEGIN IMMEDIATE" --protected --source-doc docs/adr/001.md
```

---

## Repository Structure

```text
agent-decision-tree/
├── src/adt/
│   ├── evolution/             # ★ Core: modular engine (genome, pareto, mutator, report, runner + auto_evolve facade), Benchmark, Comparator, ExperienceLog
│   ├── gateway/               # ★ Multi-provider hard-gate router, cache-aware USD pricing, P90 circuit-breaker & failover
│   ├── engine/                # Declarative behavior-tree engine, Blackboard, Gatekeeper, ArtifactManager, Session & RepoMemory
│   ├── executors/             # OpenAI-compatible executor (gateway + tier-aware pruning), HostBridge, LocalDeterministic
│   ├── mcp/                   # Optional: zero-dependency MCP JSON-RPC 2.0 stdio server (`adt serve-mcp`)
│   ├── tools/                 # Optional: repo tools (path confinement, secret redaction, git diff, safe test runner)
│   └── utils/                 # Safe AST expression evaluator, zero-dep YAML loader, prompt loader
├── examples/
│   ├── issue_triage/                  # Example #1: Naive Gen 0 -> self-evolving issue triage (30 train / 20 held-out)
│   ├── issue_triage_strong_baseline/  # Example #2: Anti-strawman strong 3-stage Gen 0 Pareto optimization benchmark
│   ├── support_router_multibranch/    # Example #3: Multi-branch routing + escalation benchmark (50 train / 50 held-out, live_api verified)
│   ├── self_evolve_adt/               # Example #4: ADT dogfooding self-evolution on its own default tree (12 train / 8 held-out)
│   └── code_repo_audit/               # Optional example: tool-augmented code repo audit & MCP integration
├── benchmarks/                # 5 deterministic regression gates + 20-task blind suite + M2 live API suite
├── tests/                     # Full zero-dependency unit test suite
└── records/                   # LEDGER, failure postmortems (`failures/`), live evolution reports & raw JSON
```
