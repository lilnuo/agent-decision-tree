# 操作留底：`op-0020` — 最小输入裁剪、靶向重试与快慢模型混搭真 API 实测（`v0.6.4`）

- **时间**：2027-01-01 14:45 +08:00
- **操作类型**：成本/输入 Token 优化 + 快慢分层混搭真 API 实测 / `v0.6.4`
- **关联对比报告**：
  - 四方帕累托对比：[m2-live-4way-pareto-gpt63-tiered.md](../comparisons/m2-live-4way-pareto-gpt63-tiered.md)
  - 混搭单轮报告：[m2-live-tiered-single-vs-adt.md](../comparisons/m2-live-tiered-single-vs-adt.md)

---

## 1. 改变了什么（客观记录）

- **先剖析热点再动手**：分析 `v0.6.3` 原始数据发现 `m2-08`/`m2-10` 占了总 Token 的 `55.4%`（Gatekeeper 重试清表重跑整棵 4 节点树）且节点输入携带 180+ 文件目录和冗余黑板 `data`。
- **三项核心优化**：
  1. `src/adt/executors/openai_compat.py`：新增 `_compact_tool_facts()` 与 `_compact_blackboard()` 按 tier 裁剪目录/源码/搜索/上游黑板预算；单端点执行器写入 `provider_id=model` 以统计分模型 Token 账单；
  2. `src/adt/engine/tree_engine.py`：实现靶向 Gatekeeper 重试（`__retry_preserved_nodes__`），`referenced_files_exist` 失败时复用已合法上游节点、仅重跑出错节点，兑现 `tree.yaml` 的 `retry_previous_node_with_feedback`；
  3. `scripts/run_m2_deepseek_ab.py`：支持 `--model-fast` / `--model-balanced` / `--model-strong` 与 `--reuse-single-json`，输出 `tokens_by_model` / `calls_by_model`；
  4. 新增单测 `tests/test_v064_tiered_models_and_pruning.py`（总单测 **`78/78`** 全绿）。

---

## 2. 提升了什么（全部来自真实 `live_api` JSON）

- **Tiered Mixed (`fast=gpt-6-sol`, `balanced=gpt-6.2-sol`, `strong=gpt-6.3-astra`) vs All-Strong (`v0.6.3`)**：
  - 总输入 Token (`prompt`)：**`233,393 -> 139,627`（`-40.2%`）**；
  - 总 Token：**`287,208 -> 169,279`（`-41.1%`）**；
  - 重模型 `gpt-6.3-astra` Token：**`287,208 -> 91,407`（`-68.2%`，比单轮直跑 `105,433` 还少 `13.3%`）**；
  - P50 延迟：**`42.4s -> 34.9s`（`-17.8%`，比单轮 `52.0s` 快 `32.9%`）**；
  - P95 延迟：**`321.2s -> 172.0s`（`-46.5%`）**；`m2-08` / `m2-10` Token 分别直降 **`-70.0%`** / **`-69.1%`**；
  - Prompt Cache 命中率由 `0.0% -> 9.5%`（`13,312` tokens）；闸门/JSON/路由/合法引用全部保持 **`100.0%`**。

---

## 3. 降低了什么（诚实帕累托折损）

- 目标文件综合 F1 由全重模型的 `69.6%` 温和回落至 **`61.6%`**（`-8.0pp`，但仍领先 Fair 单轮 `48.9%` 达 **`+12.7pp`**），主要折损来自 `m2-04-secret-guard` 裁剪后终节点漏引 `repo_tools.py`（Recall `100% -> 80%`）。
