# Strong-Baseline Pareto Evolution Benchmark (`examples/issue_triage_strong_baseline`)

## Why This Benchmark Exists (Anti-Strawman Test)

`examples/issue_triage` intentionally starts from a naive 4-line Gen 0 (`35.0%` held-out score) to demonstrate end-to-end learning from scratch. A natural engineering critique is:

> *"What if an engineer already spent 20 minutes writing solid, production-grade prompts? Does `adt evolve-loop` still add value?"*

This benchmark answers that question directly:
- **Gen 0 is a strong, hand-crafted 3-stage pipeline** (`classifier` → `policy_verifier` → `severity_assessor`), with thorough SOP rubrics, fake-urgency filtering, and all 3 nodes conservatively provisioned on `model_tier: "strong"` (mirroring real production teams that over-provision strong models to guarantee quality).
- **Strict apples-to-apples split**: uses the exact same `30 train.jsonl` + `20 strictly held-out test.jsonl` + `evaluator.py` as `examples/issue_triage`.
- **Evolution hypothesis**: `adt evolve-loop` should preserve (or further refine edge cases on) the high held-out accuracy while autonomously discovering **`mutate_model_tier`** (downgrading `classifier` / `policy_verifier` to `fast` or `balanced`) and **`mutate_topology`** (pruning redundant verification hops) to significantly reduce heavy-model tokens and end-to-end latency.

## Run Live Strong-Baseline Evolution

```bash
export ADT_API_KEY="sk-your-key"
export ADT_BASE_URL="https://api.openai.com/v1"

adt evolve-loop \
  --task-dir examples/issue_triage_strong_baseline \
  --out-dir records/runs/evolve-issue-triage-strong-live \
  --generations 3 \
  --candidates-per-gen 2 \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o
```

Check `records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md` after completion to inspect the exact Gen 0 → Gen 3 Pareto trajectory, Mermaid lineage, and per-generation `git diff`.
