# `fail-005`：首个 10 题真公网 LLM（`gpt-6.3-astra`）端到端实测暴露的 4 项真故障

- **发现日期**：2027-01-01
- **关联 Issue**：`ISS-031`、`ISS-032`、`ISS-033`、`ISS-034`
- **模型与评测集**：`gpt-6.3-astra` · `benchmarks/m2_real_e2e_v1.json`（`N = 10`，`live_api`）
- **原始留底**：
  - Baseline JSON：[20270101T050510Z-live_api-single.json](../runs/m2-live-before/20270101T050510Z-live_api-single.json)
  - Candidate JSON：[20270101T050510Z-live_api-adt.json](../runs/m2-live-before/20270101T050510Z-live_api-adt.json)
  - Before 对比报告：[m2-live-before-gpt63-single-vs-adt.md](../comparisons/m2-live-before-gpt63-single-vs-adt.md)

## 1. Before 实测数据（为什么 ADT 在真模型下反而输给单轮直跑）

| 指标（`N = 10`, `gpt-6.3-astra`） | Baseline (`single_agent_direct`) | Candidate (`adt_behavior_tree` Before) |
| :--- | :---: | :---: |
| 路由分支准确率 | `N/A` | **`100.0%`** (10/10) |
| 确定性闸门通过率 | **`90.0%`** (9/10) | **`50.0%`** (5/10) |
| 合法文件引用率（反幻觉） | `90.0%` | **`100.0%`** |
| 目标文件召回率 (Recall) | `85.0%` | **`100.0%`** (10/10) |
| 目标文件精确率 (Precision) | **`30.0%`** | **`20.5%`** |
| 目标文件综合 F1 | **`43.2%`** | **`33.2%`** |
| P50 / P95 端到端延迟 | `55.1s / 90.4s` | `116.4s / 354.9s` |
| 总 Token（LLM 调用） | `86,228` (10 次) | `160,721` (23 次) |

## 2. 逐项根因解剖（全部来自真实 LLM 输出原文）

1. **`ISS-031`（P0 · `api` 模式跨节点失忆）**：
   - `OpenAICompatExecutor` 的 `user_payload` 漏传了 `upstream_blackboard`；
   - 在 `m2-10-proposal-only-guard` 中，下游 `reviewer` 原话输出：*“审查不通过……上游未产出有效节点输出”*。
2. **`ISS-032`（P1 · 盲目读入口 + 排重误伤目标文件）**：
   - `read_entrypoints_bundle()` 未根据 `user_goal` 检索目标模块，且 `exclude_paths` 把上游 `repo_mapper` 读过前 80 行的 `src/adt/__main__.py` 直接排除，导致 `code_reader`/`auditor` 在 `m2-01`、`m2-03`、`m2-07` 中反复抱怨 *“未取得目标执行器/网关/CLI 源码”*。
3. **`ISS-033`（P1 · 90s 超时打断重推理节点 + Fallback 恢复误计失败）**：
   - `gpt-6.3-astra` 单次深度推理可达 55–95s（连 Baseline 在 `m2-08` 也于 90.37s 超时）；ADT 在 `m2-03`/`m2-06`/`m2-07` 中主节点超时后由 `code_reader_lite` 降级恢复并通过闸门（`issues=[]`），但评测脚本把已恢复的失败 trace 错算为 `json_valid=False`。
4. **`ISS-034`（P1 · 多节点引用并集稀释 Precision）**：
   - Baseline 限定输出 1–5 个文件（均 5 个）；ADT 把侦察节点 `repo_mapper` 与最终节点的所有引用并集（8–13 个），导致 Recall 100% 但 Precision 被稀释至 20.5%。

## 3. 修复与同题真 API After 复测（`v0.6.3`, `op-0019`）
- 修复 `OpenAICompatExecutor` 透传紧凑 `upstream_blackboard`、实现目标相关文件排序 + 分段续读（`start_line = last_end + 1`）、修正 `fallback_recovered` 统计口径与终节点交付引用评估、补充对称 120s 超时与实时进度输出；
- **同 10 题、同模型 `gpt-6.3-astra` 实测复盘**（详见 [m2-live-before-vs-after-gpt63.md](../comparisons/m2-live-before-vs-after-gpt63.md)）：
  - ADT 通过率：**`50.0% -> 100.0%`**；
  - 目标文件 Precision：**`20.5% -> 55.0%`**，综合 F1：**`33.2% -> 69.6%`（`+36.4pp`）**，10/10 题全部反超 Fair Baseline（`48.9%`）；
  - P50 延迟：**`116.4s -> 42.4s`（`-63.5%`）**；诚实代价为总 Token `2.72x`（`287,208` vs `105,433`）与 4 跳 `build_fix` P95 尾延迟 `321.2s`。
