# `fail-002`：单步交接包 7x 重复膨胀至 `107.6 KB` + 真实大 Diff 静默截断 + 单测白跑 3 遍

- **发现日期**：2026-12-31
- **关联 Issue**：`ISS-025`、`ISS-027`、`ISS-028`（P1/P2）
- **基线版本**：`v0.5.0-rc4`（commit `dca0cee`）
- **触发场景**：真实 Python 仓库 `memory-vault`（当前工作区含 5 个文件 `+1158 / -58` 改动 + 真实 `unittest` 套件）上运行完整 5 步 `branch_build_fix`（`architect -> debugger -> coder -> reviewer -> final_gatekeeper`）。

## 1. 故障现象（真实实测数据）
- **Step 2 (`debugger`) 单步 CLI stdout 暴涨至 `107,566 B (107.6 KB)`**：
  - `top[blackboard]`: `38,685 B`
  - `top[agent_outputs]`: `28,765 B`
  - `top[pending_handoff]`: `27,900 B`
- **真实大 Diff 与测试日志被静默截断且无落盘文件**：467 行真实 diff 被截断在 120 行，只展示了 `hooks/bg_collect.py` 开头，其余 4 个核心文件（含 `lib/store.py` `+544` 行）彻底不可见；
- **4 秒 `unittest` 被重复执行 3 遍（总计 `12,147 ms`）**：`debugger` (`4,160 ms`) → `reviewer` (`4,026 ms`，尽管 `coder` 为 `proposal_only` 未改盘) → `final_gatekeeper` (`3,961 ms`，且未记录到 `state.traces`)；
- 暂停态仍误报 `gatekeeper_passed: True`。

## 2. 技术根因
1. `handoff_required` 时将整包 `handoff_packet` 同时写入 `blackboard[node_id]`、`agent_outputs[-1]` 与 `pending_handoff`（3 份拷贝），且 `latest_git_diff`/`latest_run_tests` 写入 `blackboard` 后又被 `_summarize_blackboard()` 再次塞进同一帧 `pending_handoff`；
2. 缺少大输出自动落盘机制（`ArtifactManager`）；
3. `HostSessionStore` 未持久化工作区指纹 keyed 的测试结果，`has_presupplied=True` 跳过 `reviewer` 工具后导致 `final_gatekeeper` 黑板丢失 `latest_run_tests` 而被迫重跑第 3 遍。

## 3. 修复与真仓前后对比（`v0.5.0-rc4 -> v0.5.0-rc5`）
- 新增 [artifacts.py](../../src/adt/engine/artifacts.py)（原子写盘 + 超预算自动落盘至 `.adt/sessions/<sid>/artifacts/`），消除 `handoff_packet` 与 `latest_*` 重复拷贝，剥离序列化中的 `__*` 内部键；
- 新增 `working_tree_fingerprint()` 与按指纹复用已核验测试结果（文件一旦变动自动失效重跑），补齐 `final_gatekeeper` trace 与暂停态 `gatekeeper_passed=None`；
- **同仓同链路实测对比（`memory-vault` `branch_build_fix`）**：
  - Step 2 (`debugger`) CLI stdout：**`107,566 B -> 28,108 B`（`-73.9%`）**；
  - 完整 diff 落盘：`39,127 B / 467 行` 完整落盘至 `debugger-git_diff.patch`，完整测试日志落盘至 `debugger-run_tests.log`；
  - 5 步总真实单测耗时：**`12,147 ms`（3 遍）→ `4,604 ms`（1 遍 + 2 次指纹缓存命中，`-62.1%`）**。
