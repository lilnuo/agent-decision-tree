# 操作留底 `op-0028`：`v0.10.0` 多分支 100 题基准真实 `live_api` 首跑与 Honest Audit

- **日期时间**：2027-01-02 18:58 +08:00
- **分支**：`feat/v0.10.0-p0-p1-and-refactor`（前置修复 commit：`2e427bf`）
- **运行耗时 / 预算**：`14m 38s` · `cumulative_cost_usd=$9.360239`（预算上限 `$16.0`，`budget_exhausted=False`）
- **模型与单价**（3 元组 `[input, output, cached_read]` per 1M）：
  - `fast`: `gpt-6-sol` (`[2.0, 10.0, 0.2]`)
  - `balanced`: `gpt-6.2-sol` (`[2.0, 10.0, 0.2]`)
  - `strong`: `gpt-6.2-astra` (`[8.0, 40.0, 0.4]`)
  - `mutator`: `gpt-6.3-astra`（消耗 `25,353 tok`）
- **原始产物**：[EVOLUTION_REPORT.md](../runs/evolve-support-router-multibranch-v010-live/EVOLUTION_REPORT.md) · [lineage.json](../runs/evolve-support-router-multibranch-v010-live/lineage.json) · [experience_log.jsonl](../runs/evolve-support-router-multibranch-v010-live/experience_log.jsonl)

## 1. 实跑前堵漏（`2e427bf`）
- `src/adt/executors/openai_compat.py`：`_compact_blackboard` 增加 `include_compact_data=False`（默认不变，保护既有仓库裁剪单测），在无 `repo_path` 的多阶段流程中透传 `<= 600` 字符的上游结构化 `data`。
- `examples/support_router_multibranch/train.jsonl` & `test.jsonl`：为全部 100 题补写 `input_context`（`customer_tier`, `order_amount_usd`, `days_since_charge`），避免账单与升级节点在真 API 调用时丢失判定字段。
- 单测回归：`106/106` 全绿（`15.726s`）。

## 2. 真实 `live_api` 进化曲线（`50 train / 50 held-out`，`--minibatch-size 16 --concurrency 6`）

| Gen | Genome ID | Train Score / Pass | Held-Out Score / Pass | Total Tokens (Train+Test) | Heavy Tokens (`gpt-6.2-astra`) | Cost (USD, 含缓存) | Held-Out Latency | Overfit |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Gen 0 | `gen-0` | `96.4% / 92.0%` | **`98.4% / 94.0%`** | `549,042` | `238,900` | `$2.711733` | `7,980.4 ms` | `False` |
| Gen 1 | `gen-1-merge-1` | `100.0% / 100.0%` | **`98.8% / 98.0%`** | `497,441` (`-9.4%`) | `209,792` (`-12.2%`) | `$1.845250` (`-32.0%`) | `9,001.0 ms` (`+12.8%`) | `False` |
| Gen 3 | `gen-3-cand-2` | `100.0% / 100.0%` | **`98.8% / 98.0%`** | `525,968` (`-4.2%`) | **`114,936` (`-51.9%`)** | **`$1.250171` (`-53.9%`)** | `8,984.3 ms` (`+12.6%`) | `False` |

## 3. 全链路机制真实触发记录
- **0/6 失效提案**：`v0.9.0` 提示词明示 4,000/4,500 字符上限后，全部 6 个提案均通过严格校验（对比 `v0.9.0` 的 `2/6` 失效）。
- **零成本 `merge_crossover`（`attempted=1 / promoted=1`）**：`gen-1-merge-1` 合并 `mutate_route`（消歧 `unauthorized` 账单争议，Train `98.4%`, USD `-26.2%`）+ `mutate_prompt`（精炼 `fast_faq_responder` 决策表，Train `98.4%`, USD `-11.9%`），**0 额外 Mutator 调用**实现 Train `100.0%` / Held-Out `98.8% (98.0% pass)` / Train USD `-40.2%`。
- **Stage-1 Minibatch 剪枝（`minibatch_pruned_count=2`）**：`gen-2-cand-1`（`mutate_topology` 删 `tech_triager`, `16/50` 得分 `1.000 -> 0.988`）与 `gen-3-cand-1`（`mutate_prompt`, `16/50` 得分 `1.000 -> 0.938`）均在 Stage-1 提前剪枝，共省下 68 次全量训练评估调用。
- **激活帕累托前沿切亲（`frontier_parent_switches=1`）**：Gen 2 无晋升（`stalled=1`），Gen 3 自动切换至非支配前沿节点 `gen-2-cand-2`（此前已将 `incident_commander` 降为 `balanced`），再把 `refund_resolver` 降为 `balanced` + `escalate_to_tier: "strong"`，达成 `gen-3-cand-2`（重模型 Token `-51.9%`）。
- **运行时动态升档真实触发**：`incident_classifier`（Gen 0 train `21/13`、test `20/12`；Gen 3 train `21/12`、test `20/12`）、`tech_triager`（各切分稳定 `18/12`）、`gen-3-cand-2` test 的 `incident_commander`（`13/12`）均真实触发了 `strong` 升档。

## 4. 诚实披露的 4 项审计发现 / 局限
1. **USD 降幅混入了网关缓存预热效应（关键口径提示）**：`heavy_model_tokens` 降 **`-51.9%`**（`238,900 -> 114,936`）是完全不受缓存影响的结构性降本；但 **`$2.71173 -> $1.25017`（`-53.9%`）** 不能全记在模型降档头上——同为 `strong` 档的 `billing_policy_checker` 在 Train 上 Token 几乎没变（`30,556 -> 31,191`），每千 Token 含缓存均价却从 `$0.0093` 降到 `$0.0031`（约 3× 缓存预热差）。后续若要做严格 apples-to-apples 美元 A/B，应在报告中并列展示 **无缓存理论 USD** 与 **含缓存实付 USD**。
2. **Held-Out 延迟不降反升 `+12.6%`**（`7,980.4 ms -> 8,984.3 ms`）：`gen-1-merge-1` 改长了 `fast_faq_responder` 决策表（`4,032 ms -> 4,752 ms`）且部分节点响应波动，且总 Token 相比 `gen-1-merge-1` 反增 `+5.7%`（`497,441 -> 525,968`）。
3. **Gen 0 起点偏高（`96.4% / 98.4%`）**：`support_router_multibranch` 首版 SOP 已较完备，留给精度攀升的空间有限（盲测全对率 `94.0% -> 98.0%`，即 47/50 → 49/50）；其核心收益体现为重模型降本。
4. **`EVOLUTION_REPORT.md` 表格标签略显简化**：`gen-3-cand-2` 继承自被拒前沿亲本 `gen-2-cand-2`，Section 1 表格仅显示最后一步算子 `mutate_model_tier (refund_resolver)`，但 Section 3 的 `diff` 准确显示了 `incident_commander` 与 `refund_resolver` 两处改动。

## 5. 审计后补丁（双口径 USD + 切亲血统标注）
- `pareto.py` / `runner.py` / `mutator.py`：`_compute_trace_cost_usd(..., ignore_cache=True)` 计算纯无缓存目录价 `total_uncached_cost_usd`；`pareto_compare`、`passes_minibatch_gate` 与 `update_pareto_frontier` 优先使用 `total_uncached_cost_usd`（彻底免疫网关缓存预热波动），而 `cumulative_cost_usd` 与预算熔断仍严格按实付 `total_cost_usd` 累计。
- `report.py`：Section 1 与 Section 5 表格同时展示 `$<list> (billed $<cached>)` 双口径美元；当冠军来自帕累托前沿切亲（`parent_id != prev_champ_id` 且非 merge）时，在表格标注 `; via \`<parent_id>\`` 并在 Section 3 输出 `- **Lineage Parent**: \`<parent_id>\` (frontier switch from \`<prev_champ_id>\`)`。
- 新增 2 项单测覆盖无缓存计价、缓存预热反作弊与双口径报告渲染；全量回归 **`108/108`**（`14.738s`）全绿。未改动任何既有 `records/runs/` 原始产物。
