# 操作留底：`op-0011` — 堵死改码单测假闸门 + 网关滑动窗口遥测与质量熔断（`ISS-010`~`ISS-011`，`engine-0.3.0 -> 0.4.0`）

- **时间**：2026-12-30 10:55 +08:00
- **操作类型**：代码工作主干工具与真实闸门落地 / 网关动态遥测与质量熔断 / 修复 `ISS-010`~`ISS-011`
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-010`、`ISS-011`）
- **关联对比报告**：
  - 主引擎回归对比：[engine-0.3.0-vs-0.4.0-analyze.md](../comparisons/engine-0.3.0-vs-0.4.0-analyze.md)

---

## 1. 改变了什么（客观记录）

- **工具层与真实单测闸门 (`src/adt/tools/repo_tools.py`, `src/adt/engine/gatekeeper.py`, `src/adt/engine/tree_engine.py`)**：
  - 实现 `git_diff_summary()`（真实 `git status --porcelain` + `git diff --stat` + 截断摘要，替代此前仅返 `head_sha` 的占位实现）；
  - 实现安全受控 `run_tests_safe()`（禁用 `shell=True`、可执行程序白名单 + 特殊字符拦截 + `ADT_INSIDE_RUN_TESTS=1` 防递归护栏 + 超时保护）；
  - 彻底补齐 `gatekeeper.py` 的 `tests_pass_if_code_changed` 校验：代码改动时强制要求真实单测执行且返回 0，否则明确拦截打回；
  - 修复 `ISS-010`（[state.py](../../src/adt/engine/state.py) + `tree_engine.py`）：`gatekeeper` 失败触发重试时自动调用 `RepoCache.invalidate_agent_nodes()` 淘汰该仓库 commit 的脏节点缓存，避免重试继续复读幻觉缓存；
  - 修复 `ISS-011`（`tree_engine.py`）：修复 `infer_signals()` 漏掉“修复/修改/bug”且被名词“项目”抢占“在项目中实现...”意图的路由缺陷。
- **网关动态遥测与质量联动熔断 (`src/adt/gateway/telemetry.py`, `src/adt/gateway/router.py`, `config/providers.yaml`)**：
  - 新增 `ProviderTelemetryStore`（滑动窗口实测 P50/P90 + 传输错误率 + `gatekeeper` 失败率 + 可选 JSONL 跨进程持久化）；
  - `GatewayRouter` 接入动态遥测：样本达阈值后自动用 `live_telemetry` P90 覆盖静态 `providers.yaml` 延迟，并在轨迹中标明 `p90_source`；
  - `BehaviorTreeEngine` 将每次 `gatekeeper` 质检结果自动回灌给 `GatewayRouter.record_quality_feedback()`，当某供应商幻觉/格式失败率超阈值（默认 `>40%`）自动触发质量熔断并切换备用供应商。
- **新基准与单测**：
  - 新增只读基准 `benchmarks/build_fix_v1.json` 及自包含夹具 `tests/fixtures/mini_py_pass_repo` / `mini_py_fail_repo`；
  - `benchmark.py` / `comparator.py` 新增 `expect_gatekeeper_passed` 反向拦截断言与 `test_gate_accuracy` 指标；
  - 新增 6 个单测 `tests/test_v04_build_fix_and_telemetry.py`（总单测 `23 -> 29`，全部通过）。

---

## 2. 提升了什么（全部来自真实跑分 JSON）

- **`benchmarks/build_fix_v1.json`（首次落地实测，`engine-0.4.0`）**：
  - 修复 `ISS-011` 前初测路由准确率仅 `50.0%`，修复后升至 **`100.0%`**（**+50.0 pp**）；
  - **质量闸门预期命中率**：**`100.0%`**（含负向用例 `bf-02`：存在 Bug 导致单测失败，成功被 `tests_pass_if_code_changed` 硬拦截）；
  - **改码单测闸门拦截准确率 (`test_gate_accuracy`)**：**`100.0%`**。
- **既有 4 套基准全量回归（`engine-0.4.0`）**：
  - `analyze_v1`：质量全 `100.0%`，平均延迟 `30.436 ms -> 28.784 ms`（**-5.4%**）；
  - `polyglot_v1`：质量全 `100.0%`，平均延迟 `41.757 ms -> 39.288 ms`（**-5.9%**）；
  - `web_v1`：质量全 `100.0%`，平均延迟 `32.044 ms -> 29.267 ms`（**-8.7%**）；
  - `gateway_routing_v1`：合规与恢复率保持 **`100.0%`**。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **`build_fix_v1` 真实子进程单测开销**：因真实拉起 Python `unittest` 子进程执行测试，`build_fix_v1` P50 耗时 `187.566 ms`、平均 `387.582 ms`（属真实测试执行成本，非框架卡顿）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 仍为 `N/A`（留待下一轮与用户共同讨论真实 API/宿主端到端验收范围）。
