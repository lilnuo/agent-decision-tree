# Self-Evolving ADT's Own Default Decision Tree (`examples/self_evolve_adt`)

True dogfooding: this task feeds **`agent-decision-tree`'s own shipped default genome** (`src/adt/defaults/tree.yaml` + `src/adt/defaults/prompts/*.md`) directly into `adt evolve-loop` as `Gen 0`, targeting the live repository itself (`repo_path: "."`, strictly read-only via `proposal_only`).

## Benchmark Design

- **Gen 0**: exact snapshot of `src/adt/defaults/tree.yaml` (`v0.1.1`) and its 7 prompt SOPs (`architect`, `auditor`, `code_reader`, `coder`, `debugger`, `repo_mapper`, `reviewer`).
- **Split**: `12 train.jsonl` + `8 strictly held-out test.jsonl` (`N = 20`, zero ID/goal overlap).
  - `branch_analyze`: 9 train / 6 test (`understand_repo`, `trace_flow`, `audit_arch`).
  - `branch_build_fix`: 3 train / 2 test (`fix_bug`, `implement`, `proposal_only` patch planning).
- **Objective Evaluator (`evaluator.py`, no LLM judge)**:
  - `score = 0.25 * route_ok + 0.25 * gatekeeper_ok + 0.50 * referenced_files_F1`
  - `passed = route_ok and gatekeeper_ok and recall == 1.0 and f1 >= 0.66`
- **Gated Backport Rule**: Evolved `champion/` is only synced back into `src/adt/defaults/` and `config/tree.yaml` + `prompts/` when it improves over `Gen 0` with `OVERFIT=False`, preserves all CI branches, and keeps `100%` of unit tests and all `5/5` CI deterministic regression gates green.

## Run

```bash
adt evolve-loop \
  --task-dir examples/self_evolve_adt \
  --out-dir records/runs/evolve-self-adt-v011-live \
  --generations 3 \
  --candidates-per-gen 2 \
  --minibatch-size 6 \
  --max-budget-usd 16.0 \
  --concurrency 4 \
  --timeout-s 90 \
  --model-fast gpt-6-sol \
  --model-balanced gpt-6.2-sol \
  --model-strong gpt-6.2-astra \
  --mutator-model gpt-6.3-astra \
  --tier-prices '{"fast":[2.0,10.0,0.2],"balanced":[2.0,10.0,0.2],"strong":[8.0,40.0,0.4]}'
```

## Live Result Status

- **`live_api` (`v0.11.0`, `31m 08s`, `$13.767465` vs `$16.0` cap)**:
  - **Held-Out (`N = 8`)**: `gen-0` **`66.0% / 25.0%` (2/8)** → `gen-2-cand-1` **`75.0% / 62.5%` (5/8)** (`+37.5pp` exact pass), avg latency **`48,101 ms → 32,164 ms` (`-33.1%`)**, `failed_calls` `1/1 → 0/0`, `OVERFIT=False`.
  - **Dual USD & Token Trade-Off**: list-price USD `$2.68974 → $2.86551` (**`+6.5%`**), billed cached USD `$2.62712 → $2.55613` (`-2.7%`), total tokens `+10.4%`, heavy tokens `+7.3%`.
  - **Gated Backport**: **PASSED** — synced `champion/prompts/repo_mapper.md` into `src/adt/defaults/prompts/` and `prompts/`, bumped `tree.yaml` to `0.1.2` (`110/110` tests + `5/5` CI gates `100.0%`).
  - Artifacts: [EVOLUTION_REPORT.md](../../records/runs/evolve-self-adt-v011-live/EVOLUTION_REPORT.md) · [op-0029](../../records/operations/op-0029-v011-self-evolve-adt-own-tree.md)
