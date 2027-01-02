# Multi-Branch Customer Support Router Benchmark (`examples/support_router_multibranch`)

## Why This Benchmark Exists

`examples/issue_triage` and `examples/issue_triage_strong_baseline` use a small `N = 20` held-out split (`5%` per task) on a single linear pipeline. This benchmark addresses both limitations for `v0.10.0` / `v1.0.0` readiness:

- **True multi-branch topology**: `1` fast-path shortcut (`fast_faq_responder` on `fast` tier) + `3` heterogeneous sequence branches (`security_incident_pipeline`, `billing_refund_pipeline`, `technical_support_pipeline`) with runtime dynamic escalation (`escalate_to_tier: "strong"`) on `incident_classifier` and `tech_triager`.
- **Larger balanced split**: **`50 train.jsonl` + `50 strictly held-out test.jsonl`** (`N = 100` total, zero goal/ID overlap, `2%` per held-out task). Each split contains `12 faq`, `13 security`, `13 billing`, and `12 technical` tasks, including adversarial routing traps (`reset` with a leaked token, `invoice` with a double charge, fake `"URGENT"` UI tweaks).
- **5-field deterministic evaluation**: `evaluator.py` checks `route_domain`, `priority`, `action`, `owner_team`, and `requires_human_approval` (`0.20` each).

## Run Evolution

```bash
export ADT_API_KEY="sk-your-key"
export ADT_BASE_URL="https://api.openai.com/v1"

adt evolve-loop \
  --task-dir examples/support_router_multibranch \
  --out-dir records/runs/evolve-support-router-multibranch \
  --generations 3 \
  --candidates-per-gen 2 \
  --minibatch-size 16 \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o \
  --tier-prices '{"fast":[0.15,0.60,0.075],"balanced":[0.15,0.60,0.075],"strong":[2.50,10.00,1.25]}'
```

## Benchmark Status (Zero-Fabrication Ledger)

| Mode | Result | Notes |
| :--- | :---: | :--- |
| `local` unit validation & mock loop | Verified via `tests/test_v010_p2_refactor_and_multibranch.py` | Dataset integrity, `input_context` forwarding, zero overlap, all 4 routes reachable, exact rubric checks (`106/106` suite) |
| `live_api` (`v0.10.0`, `gpt-6-sol`/`6.2-sol`/`6.2-astra`/`6.3-astra`) | Held-Out **`98.4%/94.0% → 98.8%/98.0%`**, heavy tokens **`-51.9%`**, cached USD **`$2.71173 → $1.25017` (`-53.9%`)**, latency `+12.6%`, `OVERFIT=False` | `14m38s`, `$9.36024` vs `$16.0` cap; `minibatch_pruned=2`, `merge=1/1`, `frontier_parent_switches=1`, `0/6` invalid proposals. Caveat: cached USD includes prompt-cache warmup variance (`billing_policy_checker` `$0.0093 → $0.0031/1k tok`). [Report](../../records/runs/evolve-support-router-multibranch-v010-live/EVOLUTION_REPORT.md) · [op-0028](../../records/operations/op-0028-v010-multibranch-live-api-run.md) |
