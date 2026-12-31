# 操作留底：`op-0017` — 建立 20 题不可变盲测集 + 落地真实 Hybrid Router 兜底（`engine-0.5.0-rc5 -> 0.5.0-rc6`）

- **时间**：2026-12-31 11:12 +08:00
- **操作类型**：真实盲测基准建设 & 混合路由 `fallback_model_tier` 补全 / `v0.5.0-rc6`
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-029` 已修、`ISS-030` 已知边界留档）
- **关联失败样例库**：[fail-004](../failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md)
- **关联对比报告**：
  - 盲测前后实测对比：[engine-0.5.0-rc5-vs-rc6-blind.md](../comparisons/engine-0.5.0-rc5-vs-rc6-blind.md)

---

## 1. 改变了什么（客观记录）

- **新增 20 题不可变盲测集（`benchmarks/e2e_blind_v1.json` + `tests/fixtures/blind_repos/`）**：
  - 12 道口语化/否定词/无仓概念对抗路由题 + 8 个未见异构生态仓库（Ruby / PHP / C# / Swift / Kotlin / Makefile-only C / Bazel Go / 非标准生成文件 TS）；
  - 严格先拿未改动的 `v0.5.0-rc5` 裸跑落盘 `records/runs/engine-0.5.0-rc5/e2e_blind_v1-local.json`，杜绝“先改代码再出题”。
- **补全 `tree.yaml` 承诺已久的 Hybrid Router 能力（`src/adt/engine/tree_engine.py`）**：
  - `infer_signals()` 新增否定词只读护栏（`_READONLY_NEGATION_RE`）、无仓概念提问护栏（`_CONCEPT_EXPLAIN_RE`）、通用开发动词扩展及显式 `route_confidence`（`"high" | "low"`）；
  - 新增 `_route_async()`：低置信度时在 API 执行器下真实调用 `root.fallback_model_tier`（`"fast"`）进行轻量分类（`route_source="fallback_llm_router"`）；离线无模型且带 `repo_path` 时安全降级至 `branch_analyze`（`route_source="fallback_low_confidence"`），不再把仓库任务误劫持进 `branch_learn`；
  - **刻意未对 5 个未见语言生态和 `Makefile` 做过拟合补丁**，保留真实盲测边界透明度。
- **单测**：新增 `tests/test_v05_rc6_hybrid_router_and_blind.py`（4 个路由护栏与 `fallback_model_tier` 实测单测，总单测 `53 -> 57` 全绿）。

---

## 2. 提升了什么（全部来自真实运行 JSON）

- **`e2e_blind_v1`（20 题盲测前后实测，`rc5 -> rc6`）**：
  - 路由准确率 (`route_accuracy`)：**`50.0%` (10/20) → `95.0%` (19/20)（`+45.0pp`）**；
  - 口语/对抗 12 题子集路由：**`16.7%` (2/12) → `91.7%` (11/12)**；
  - 整题全维度通过率：**`20.0%` (4/20) → `65.0%` (13/20)（`+45.0pp`）**。
- **5 套确定性回归门禁（`engine-0.5.0-rc6`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部维持 **`100.0%`**（零回归）。

---

## 3. 降低了什么 / 已知真实失败项与暂无数据项（严禁硬编）

- **盲测 7 道真实未通过项（诚实公示，不刷虚假 100%）**：
  - `blind-02`：`"把这段逻辑抽干净点，但别动对外接口签名"` 中的局部否定词 `"别动"` 触发了全局只读护栏（需真实 LLM 语义路由消歧）；
  - `blind-13/14/15/16/19`：Ruby / PHP / C# / Swift / Kotlin 5 个未见生态尚不在当前 8 大生态支持列表中（`stack/entry/ctx = 28.6%`）；
  - `blind-17`：手写 `Makefile` 纯 C 项目未被自动识别为安全测试命令（`test_gate_accuracy = 0.0%`，安全 fail-closed 拦截）。
- **尚未实测项**：`真实公网 API 端到端路由与任务达成率`、`真实 API Token/成本对照` 保持 `N/A`。
