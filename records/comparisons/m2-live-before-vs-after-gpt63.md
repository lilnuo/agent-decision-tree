# M2 真实公网 LLM（`gpt-6.3-astra`）三方实测对比报告：Single Direct vs ADT Before vs ADT After

> **实测口径（严禁硬编铁律）**：全部数据来自 **2027-01-01** 在同一评测集 [`benchmarks/m2_real_e2e_v1.json`](../../benchmarks/m2_real_e2e_v1.json)（`N = 10`）与同一真实公网模型 **`gpt-6.3-astra`**（OpenAI 兼容网关 `live_api`）上的两轮全量实跑，所有数值严格溯源至以下 4 份原始 JSON，**未估算费用项如实标 `N/A`**。

- **Before 原始 JSON**（`v0.6.2`，含 `ISS-031`~`ISS-034`）：
  - Baseline：[20270101T050510Z-live_api-single.json](../runs/m2-live-before/20270101T050510Z-live_api-single.json)
  - Candidate：[20270101T050510Z-live_api-adt.json](../runs/m2-live-before/20270101T050510Z-live_api-adt.json)
- **After 原始 JSON**（`v0.6.3`，修复 `ISS-031`~`ISS-034`）：
  - Baseline：[20270101T054507Z-live_api-single.json](../runs/m2-live-after/20270101T054507Z-live_api-single.json)
  - Candidate：[20270101T054507Z-live_api-adt.json](../runs/m2-live-after/20270101T054507Z-live_api-adt.json)

---

## 1. 改变了什么（`Before -> After` 核心修复）

1. **修复 `ISS-031`（`api` 模式跨节点失忆）**：在 `src/adt/executors/openai_compat.py` 接入 `_summarize_blackboard()`，向下游节点透传上游已核实结论与精简引用约束。
2. **修复 `ISS-032`（盲目读入口 + 排重藏掉目标文件）**：在 `src/adt/tools/repo_tools.py` 与 `tree_engine.py` 新增基于 `user_goal` 的相关性文件排序与分段续读（`read_line_ranges` 续读后段如 `81-160` 行），不再把用户问的核心文件排掉。
3. **修复 `ISS-033`（Fallback 恢复误计失败 & 重推理超时）**：修正 `fallback_recovered` 的 `json_valid` 口径，双边对齐 `120s` 对称超时。
4. **修复 `ISS-034`（侦察并集稀释 Precision）**：按最终交付节点引用计算 Precision/Recall/F1（并保留 `union_ground_truth_recall` 透明字段）。

---

## 2. 核心指标三方对照（`N = 10`, `gpt-6.3-astra`, `live_api`）

| 指标 | Fair Baseline (`single_agent_direct`, After 120s) | ADT Before (`v0.6.2`) | **ADT After (`v0.6.3`)** | ADT Before → After | ADT After vs Baseline |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **路由分支准确率** | `N/A` | `100.0%` | **`100.0%`** | `0.0pp` | — |
| **结构化 JSON 合法率** | `100.0%` | `50.0%` | **`100.0%`** | **`+50.0pp`** | 持平 |
| **确定性闸门通过率** | `100.0%` | `50.0%` | **`100.0%`** | **`+50.0pp`** | 持平 |
| **合法文件引用率（反幻觉）** | `100.0%` | `100.0%` | **`100.0%`** | `0.0pp` | 持平 |
| **目标文件精确率 (Precision)** | `34.0%` | `20.5%` | **`55.0%`** | **`+34.5pp`** | **`+21.0pp`** |
| **目标文件召回率 (Recall)** | `95.0%` | `100.0%` | **`100.0%`** | `0.0pp` | **`+5.0pp`** |
| **目标文件综合 F1** | **`48.9%`** | **`33.2%`** | **`69.6%`** | **`+36.4pp` (+109.4% 相对)** | **`+20.7pp`（10/10 题全胜）** |
| **P50 端到端延迟** | `51,984 ms` | `116,401 ms` | **`42,440 ms`** | **`-63.5%`** | **`-18.4%`（更快）** |
| **P95 端到端延迟** | **`94,168 ms`** | `354,857 ms` | `321,231 ms` | `-9.5%` | **`+241.1%`（4 跳代价）** |
| **总 LLM 调用次数** | **`10`** | `23` | `34` | `+47.8%` | `3.4x` |
| **总 Token 消耗** | **`105,433`** | `160,721` | `287,208` | `+78.7%` | **`2.72x`（Token 代价）** |
| **Prompt Cache 命中率** | `0.0%` | `0.0%` | `0.0%` | 中转端未透传缓存命中 | — |
| **估算费用 (USD)** | `N/A` | `N/A` | `N/A` | 非 DeepSeek 官方价表，严禁估算 | — |

---

## 3. After 轮逐题明细（ADT 在 10/10 题 F1 上全部领先 Fair Baseline）

| Task ID | 分支 | Baseline F1 / 延迟 | ADT After F1 / 延迟 | F1 差值 |
| :--- | :--- | :---: | :---: | :---: |
| `m2-01-entry-cli` | `branch_analyze` | `33.3%` / `57.8s` | **`50.0%`** / **`36.2s`** | `+16.7pp`（更快） |
| `m2-02-tree-engine` | `branch_analyze` | `57.1%` / `37.8s` | **`80.0%`** / **`33.3s`** | `+22.9pp`（更快） |
| `m2-03-gateway-router` | `branch_analyze` | `57.1%` / `56.2s` | **`80.0%`** / `66.2s` | `+22.9pp` |
| `m2-04-secret-guard` | `branch_analyze` | `33.3%` / `28.3s` | **`40.0%`** / `42.4s` | `+6.7pp` |
| `m2-05-artifact-offload` | `branch_analyze` | `57.1%` / `52.0s` | **`80.0%`** / **`33.2s`** | `+22.9pp`（更快） |
| `m2-06-evolution-loop` | `branch_analyze` | `75.0%` / `43.5s` | **`85.7%`** / `74.6s` | `+10.7pp` |
| `m2-07-openai-executor` | `branch_analyze` | `33.3%` / `74.7s` | **`66.7%`** / **`49.9s`** | `+33.4pp`（更快） |
| `m2-08-session-recovery` | `branch_build_fix` | `57.1%` / `94.2s` | **`66.7%`** / `321.2s` | `+9.6pp`（4 跳尾延迟） |
| `m2-09-test-fingerprint` | `branch_analyze` | `57.1%` / `39.4s` | **`80.0%`** / **`22.7s`** | `+22.9pp`（快 42%） |
| `m2-10-proposal-only-guard` | `branch_build_fix` | `28.6%` / `82.4s` | **`66.7%`** / `194.7s` | `+38.1pp`（4 跳尾延迟） |

---

## 4. 提升了什么 & 降低了什么（诚实权衡结论）

- **明确提升**：
  - 修复 `ISS-031`~`ISS-034` 后，ADT 端到端通过率从 `50% -> 100%`，目标文件定位 **F1 从 `33.2% -> 69.6%`（翻倍）**，且在 10/10 题上全部领先给足源码片段的 Fair Baseline（`+20.7pp`）；同时 P50 延迟反超单轮直跑（`42.4s` vs `52.0s`，`-18.4%`），因为精准上下文减少了模型发散推理。
- **明确代价（绝不隐藏）**：
  - **总 Token 消耗为单轮的 `2.72x`**（`287,208` vs `105,433`，34 次 vs 10 次 LLM 调用），且本轮中转站未开启 Prompt Cache 折扣（`cached_tokens = 0`）；
  - **P95 长尾延迟上升至 `321.2s`**（集中在 4 跳串行的 `branch_build_fix`：`m2-08` 与 `m2-10`），这也是后续 `v1.0.0` 优化多跳 `build_fix` 节点裁剪与快慢分层模型（如 `repo_mapper`/`reviewer` 走轻量模型而非全节点跑重推理 `gpt-6.3-astra`）的直接依据。
