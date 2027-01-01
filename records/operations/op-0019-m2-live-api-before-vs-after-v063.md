# 操作留底：`op-0019` — M2 真实公网 LLM（`gpt-6.3-astra`）10 题 Before-vs-After 端到端对照实测与 `ISS-031`~`ISS-034` 修复（`v0.6.3`）

- **时间**：2027-01-01 14:15 +08:00
- **操作类型**：M2 真实公网 LLM 端到端排雷 + 同题同模型 Before-vs-After 实测 / `v0.6.3`
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-031` ~ `ISS-034`）
- **关联失败样例库**：[fail-005](../failures/fail-005-live-api-amnesia-and-blind-reads.md)
- **关联对比报告**：
  - 三方汇总报告：[m2-live-before-vs-after-gpt63.md](../comparisons/m2-live-before-vs-after-gpt63.md)
  - Before / After 单轮报告：[Before](../comparisons/m2-live-before-gpt63-single-vs-adt.md) · [After](../comparisons/m2-live-after-gpt63-single-vs-adt.md)

---

## 1. 改变了什么（客观记录）

- **Before 实跑暴露真实故障**：在真实 `gpt-6.3-astra` API 上跑完 10 题 `m2_real_e2e_v1.json`，暴露 `ISS-031`（`OpenAICompatExecutor` 漏传 `upstream_blackboard` 导致跨节点失忆）、`ISS-032`（盲目读入口 + 排重藏掉目标文件）、`ISS-033`（90s 超时与 Fallback 恢复误计失败）、`ISS-034`（多节点并集稀释 Precision）。
- **核心修复**：
  - `src/adt/executors/openai_compat.py`：接入 `_summarize_blackboard()` 向下游节点透传紧凑上游结论，收紧 1–4 核心文件引用提示词；
  - `src/adt/tools/repo_tools.py` & `src/adt/engine/tree_engine.py`：新增基于 `user_goal` 的相关性文件排序（`_extract_goal_keywords` / `_score_goal_relevance`）与分段续读（`__read_line_ranges__`）；
  - `scripts/run_m2_deepseek_ab.py`：修正 `fallback_recovered` 的 `json_valid` 口径、按终节点交付引用评估 Precision/Recall/F1（保留 `union_ground_truth_recall`）、新增逐题进度打印、通用 OpenAI 兼容报告标题与对称 `120s` 超时；
  - 新增专项单测 `tests/test_v063_api_blackboard_and_goal_reads.py`（总单测达 **`75/75`** 全绿）；
  - 版本升级至 `0.6.3`，并将 README 中 `M2 真实 LLM 实测` 从 `N/A` 更新为真实 `gpt-6.3-astra` 数据与诚实代价说明。

---

## 2. 提升了什么（全部来自真实 `gpt-6.3-astra` `live_api` JSON）

- **ADT Before (`v0.6.2`) → ADT After (`v0.6.3`)**：
  - 确定性闸门通过率 / `json_valid`：**`50.0% -> 100.0%`（`+50.0pp`）**；
  - 目标文件 Precision：**`20.5% -> 55.0%`（`+34.5pp`）**；
  - 目标文件综合 F1：**`33.2% -> 69.6%`（`+36.4pp`，相对 `+109.4%`）**；
  - P50 端到端延迟：**`116.4s -> 42.4s`（`-63.5%`）**。
- **ADT After (`v0.6.3`) vs Fair Single-Agent Direct（同 10 题同 `gpt-6.3-astra`）**：
  - 目标文件 F1：**`69.6%` vs `48.9%`（`+20.7pp`，10/10 题全胜）**；
  - 目标文件 Precision：**`55.0%` vs `34.0%`（`+21.0pp`）**，Recall：**`100.0%` vs `95.0%`（`+5.0pp`）**；
  - P50 端到端延迟：**`42.4s` vs `52.0s`（`-18.4%`）**。

---

## 3. 降低了什么 / 工程代价与未测项（严禁硬编）

- **Token 成本上升**：总 Token **`287,208`** vs 单轮 **`105,433`（`2.72x`）**，总调用 `34` vs `10` 次（且中转端 `cached_tokens=0`）。
- **P95 尾延迟上升**：`321.2s` vs `94.2s`（集中在 4 跳串行的 `branch_build_fix` 任务 `m2-08`/`m2-10`；同模型全节点均使用重推理 `gpt-6.3-astra`，尚未接入快慢分层模型）。
- **仍为 `N/A` 的维度**：`估算费用 (USD)`（非 DeepSeek 官方定价模型，严禁编造费率）、`多供应商 GatewayRouter 真实公网多 Key 限流切换实验 B`。
