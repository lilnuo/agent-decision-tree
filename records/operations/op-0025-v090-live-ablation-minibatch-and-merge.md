# 操作留底 `op-0025`：修复 Minibatch 零重跑复用 + `v0.9.0` 强基线真实 API 消融对比

- **日期时间**：2027-01-02 18:18 +08:00
- **分支**：`feat/v0.9.0-gepa-cascade-and-escalation`
- **关联报告**：
  - [v0.9.0 进化报告](../runs/evolve-issue-triage-strong-v090-live/EVOLUTION_REPORT.md) · [lineage.json](../runs/evolve-issue-triage-strong-v090-live/lineage.json)
  - [v0.8.0 vs v0.9.0 真实对比报告](../comparisons/v080-vs-v090-strong-baseline-ablation.md)

## 1. 实跑前修掉的浪费 bug
- 在 `evaluate_genome_on_split()` 新增 `precomputed_by_index`，Stage-2 全量评估直接复用 Stage-1 Minibatch 已算好的结果，并仅累加增量 USD 成本避免双计。
- 单测 `test_minibatch_cascade_prunes_bad_candidates_and_saves_eval_calls` 锁定 `GOOD == 14`（4 Stage-1 + 8 Stage-2 + 2 Held-Out，零重跑）。

## 2. 真实 `live_api` 消融结果（`--minibatch-size 10 --max-budget-usd 12.0`，耗时 `14m 42s`）
- **Gen 0**：Train `92.5% / 76.7%` · Held-Out `91.2% / 70.0%` · `366,873 tok` · `$3.33006` · `12,537 ms`
- **Gen 2 `gen-2-merge-1`（零成本 Merge，双亲 `gen-2-cand-1` 改 Prompt + `gen-2-cand-2` 降档+动态升档）**：Train `96.7% / 90.0%` · Held-Out `91.2% / 75.0%` · `322,999 tok` · `$2.36704`（Train USD **`-30.9%`**，**0 额外 Mutator 调用**）
- **Gen 3 `gen-3-cand-2`（基于 `node_traces` 归因删掉冗余 `classifier`）**：Train `96.7% / 90.0%` · Held-Out **`92.5% / 80.0%`** · **`195,401 tok`（`-46.7%`）** · **`$1.89290`（`-43.2%`）** · **`9,318 ms`（`-25.7%`）** · `OVERFIT=False`

## 3. 诚实记账的 3 个短板
1. `gen-1-cand-1` 与 `gen-3-cand-1`（2/6 提案）超 `4,500` 字符限制失效（Mutator 提示词未明示上限）；
2. `minibatch_pruned_count=0`，未缩短墙上耗时（`14m 42s` vs `14m 50s`）；
3. `cumulative_cost_usd=$12.58706` 微超 `$12.0` 预算（最终 Held-Out test 收尾发生在预算检查后）。
4. 盲测绝对分 `92.5%/80.0%` 低于 `v0.8.0` 的 `100.0%/100.0%`（但各自相对 Gen 0 均正提升，`N = 20` 样本存在采样方差）。
