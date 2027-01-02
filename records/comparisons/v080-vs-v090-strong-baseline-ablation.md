# 两版对比报告：`v0.8.0` vs `v0.9.0`（`examples/issue_triage_strong_baseline` 真实 API 消融）

> **实测口径（严禁硬编铁律）**：两轮运行均使用相同 `30 train / 20 strictly held-out test`、相同模型档位（`fast=gpt-6-sol` / `balanced=gpt-6.2-sol` / `strong=gpt-6.2-astra` / `mutator=gpt-6.3-astra`）与相同公开单价（`$2/$10` 与 `$8/$40` per 1M tokens，未计缓存折扣），全部数字严格溯源至各自 `lineage.json`。

- **`v0.8.0` 基线运行**：[EVOLUTION_REPORT.md](../runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md) · [lineage.json](../runs/evolve-issue-triage-strong-live/lineage.json)
- **`v0.9.0` 升级运行**（`--minibatch-size 10 --max-budget-usd 12.0`）：[EVOLUTION_REPORT.md](../runs/evolve-issue-triage-strong-v090-live/EVOLUTION_REPORT.md) · [lineage.json](../runs/evolve-issue-triage-strong-v090-live/lineage.json)

---

## 1. 核心指标并排对比

| 维度 | `v0.8.0`（无归因/无 Merge/无升档） | **`v0.9.0`（GEPA 归因 + Merge + 升档 + Minibatch）** | 变化与解读 |
| :--- | :---: | :---: | :--- |
| **总运行耗时（Wall Time）** | `14m 50s` | **`14m 42s`** | 基本持平（因 `minibatch_pruned=0`，未触发剪枝省时） |
| **Gen 0 起点 Train / Held-Out** | `90.0%/70.0%` · `95.0%/85.0%` | `92.5%/76.7%` · `91.2%/70.0%` | 同配置两次采样存在天然波动 |
| **最终冠军 Genome** | `gen-3-cand-2`（3 节点） | **`gen-3-cand-2`（2 节点，删掉 `classifier`）** | `v0.9.0` 自主完成拓扑剪枝 |
| **最终 Train 得分 / 全对率** | `95.8% / 90.0%` | **`96.7% / 90.0%`** | **`+0.9pp`** |
| **最终 Held-Out 得分 / 全对率** | **`100.0% / 100.0%`**（`+5.0/+15.0pp`） | `92.5% / 80.0%`（`+1.3/+10.0pp`） | `v0.9.0` 起点更低且最终低于 `v0.8.0`（诚实记录方差） |
| **冠军总 Token (`Gen 0 → Final`)** | `329,607 → 317,854`（`-3.6%`） | **`366,873 → 195,401`（`-46.7%`）** | **`-122,453 tok`**（拓扑剪枝立大功） |
| **冠军重模型 Token (`Gen 0 → Final`)** | `329,607 → 201,000`（`-39.0%`） | **`366,873 → 195,401`（`-46.7%`）** | 相对起点降幅更深 |
| **冠军美元成本 (`Gen 0 → Final`)** | `$3.05100 → $2.14844`（`-29.6%`） | **`$3.33006 → $1.89290`（`-43.2%`）** | 绝对成本低 **`$0.25554`**（`-11.9%`） |
| **冠军盲测平均延迟 (`Gen 0 → Final`)** | `12,049 → 12,624 ms`（`+4.8%`） | **`12,537 → 9,318 ms`（`-25.7%`）** | 端到端快 **`3,306 ms`**（`-26.2%`） |
| **冠军链累计评估 USD** | `$8.19398` | **`$7.59000`** | 低 `$0.60398` |
| **全量累计评估 USD（含被拒候选）** | `N/A`（`v0.8.0` 未记录该字段） | **`$12.58706`** | 超出 `--max-budget-usd 12.0` 约 `$0.59`（见第 3 节） |
| **Mutator 消耗 Token** | `20,848` | `22,256` | `+6.8%`（仅因透传 `node_traces` 少量增长） |
| **零成本血统 Merge（`attempted/promoted`）** | `N/A`（无该能力） | **`1 / 1`（`gen-2-merge-1` 胜过双亲！）** | 0 额外 Mutator 调用合成 Train `96.7%` + USD `-30.9%` |
| **运行时动态升档 (`escalate_to_tier`)** | `N/A`（无该能力） | **被 Mutator 自主发现并采纳**（`classifier`: `balanced → strong` when `confidence < 0.9`） | 验证进化空间真实可用 |
| **Minibatch 剪枝 (`pruned_count`)** | `N/A` | `0` | 4 个合法候选全部通过 Stage-1 门限 |
| **OVERFIT_WARNING** | `False` | `False` | 全程无过拟合 |

---

## 2. 得到了什么（`v0.9.0` 实证生效的能力）

1. **零成本血统 Merge（`gen-2-merge-1`）在真实 API 上直接大杀四方**：`gen-2-cand-1`（改 `severity_assessor` Prompt：Train `92.5% → 93.3%`, USD `+1.9%`）与 `gen-2-cand-2`（给 `classifier` 降为 `balanced` + 动态升档 `strong`：Train `92.5%`, USD `-21.5%`）在 **0 额外 Mutator 调用**下合成 `gen-2-merge-1`，直接跃升至 **Train `96.7%`（`+4.2pp`）且 USD `-30.9%`**，同时碾压双亲。
2. **逐节点 `node_traces` 归因驱动了真实拓扑剪枝**：Gen 3 Mutator 在假设中直接点名 `policy_verifier` 修正了上游 `classifier` 的误判，因此果断删掉 `classifier`——单次运行总 Token **`-46.7%`**、USD **`-43.2%`**、Held-Out 延迟 **`-25.7%`**。
3. **Mutator 仅多花 `+6.8%` Token** 就拿到了完整的中间节点因果链。

---

## 3. 诚实暴露的 3 个真短板（下一轮精准修）

1. **Mutator 系统提示漏写 `4,500` 字符硬上限**：`gen-1-cand-1` 和 `gen-3-cand-1`（2/6 提案，占比 33%）都栽在 `INVALID mutation: new_prompt must be non-empty and <= 4500 chars`，白浪费两次 Mutator 推理机会。
2. **Minibatch 剪枝偏宽松（`pruned=0`）**：虽然实现了零重跑复用，但这轮 4 个合法候选全过了 Stage-1 门限，所以墙上时间（`14m 42s` vs `14m 50s`）几乎没省下来。后续需对 `passes_minibatch_gate` 的效率放行阈值做更严格消融。
3. **预算熔断存在收尾微超（`$12.58706` vs `$12.0`）**：因当前仅在候选评估前检查预算，未在晋级后的最终 Held-Out `test` 评估前预留预算缓冲，导致刚过线时最后一次 test 把账单顶超 `$0.587`；后续应在进入 Gen 评估前预留 `estimated_test_cost` 安全余量。
4. **跨轮精度方差**：两次独立跑 `Gen 0` 盲测就差了 `3.8pp`（`95.0%` vs `91.2%`），说明 `N = 20` held-out 样本量偏小，后续比较版本需多次重复或扩大验证集。
