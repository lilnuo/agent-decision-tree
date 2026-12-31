# 操作留底：`op-0016` — 真实仓库端到端排雷与 M1 工程级可靠性收口（`engine-0.5.0-rc4 -> 0.5.0-rc5`）

- **时间**：2026-12-31 11:05 +08:00
- **操作类型**：M1 运行时硬核可靠性、安全边界与真实端到端排雷 / `v0.5.0-rc5`
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-024` ~ `ISS-028`）
- **关联失败样例库**：[failures/README.md](../failures/README.md)（`fail-001` ~ `fail-003`）
- **关联对比报告**：
  - 主引擎离线回归对比：[engine-0.5.0-rc4-vs-rc5-analyze.md](../comparisons/engine-0.5.0-rc4-vs-rc5-analyze.md)

---

## 1. 改变了什么（客观记录）

- **安全与 Fail-Closed 边界加固（`src/adt/tools/repo_tools.py`, `src/adt/engine/gatekeeper.py`）**：
  - 修复 `ISS-024`：`git_diff_summary()` 强制排除 `_is_secret_file()` 命中的路径（`git diff -- :(exclude)...` + hunk 级过滤 + 私钥/`sk-*`/`ghp_*`/`AKIA*` 内联脱敏），彻底封堵 `.env` 泄露通道；
  - 引入严格 `is_within_root()`（基于 `Path.relative_to()`）替换 `read_file_safe()` 与 `gatekeeper.py` 的 `str.startswith` 越界判定，消除 `/repo` vs `/repo_evil` 前缀碰撞漏洞；
  - 收紧 `_is_safe_test_cmd()`：对 `python3` / `node` / `go` / `cargo` / `npm` / `mvn` / `gradle` 强制校验合法测试子命令，阻断 `python3 -c` / `node -e` / `go run` 等任意代码执行。
- **大输出自动落盘 Artifact 与去重瘦身（新增 `src/adt/engine/artifacts.py`, 更新 `src/adt/engine/tree_engine.py`, `src/adt/executors/host_bridge.py`, `src/adt/engine/state.py`）**：
  - 修复 `ISS-025`：落地 `ArtifactManager`，将超预算的完整 sanitized `git diff`、完整 `run_tests` stdout/stderr 日志、大目录树及超长文件内容原子落盘到 `.adt/sessions/<sid>/artifacts/`，上下文仅注入预算内摘要与文件路径指针；
  - 消除 `handoff_packet` 在 `blackboard` / `agent_outputs` / `pending_handoff` 间的 3x 拷贝与 `latest_git_diff`/`latest_run_tests` 在 `upstream_blackboard` 中的重复序列化，并从 `TaskState.to_dict()` 剥离 `__*` 内部键。
- **上下游靶向读盘与宿主导向（`src/adt/tools/repo_tools.py`, `src/adt/engine/tree_engine.py`, `src/adt/engine/session.py`, `src/adt/__main__.py`）**：
  - 修复 `ISS-026`：`read_file_safe()` 明确返回 `lines_shown` / `truncated` 标志；`read_entrypoints_bundle()` 支持 `explicit_paths`、`priority_paths` 与 `exclude_paths`；跨步持久化 `read_files` 并为 `adt resume` 新增 `--next-files` / `--next-query`。
- **工作区指纹单测复用、原子会话落盘与崩溃/超时可恢复（`src/adt/engine/session.py`, `src/adt/engine/tree_engine.py`）**：
  - 修复 `ISS-027` / `ISS-028`：新增 `working_tree_fingerprint()`，同工作区未改盘时跨节点与跨 `final_gatekeeper` 安全复用已核验测试结果（改动任意文件即失效重跑，并支持 `--force-retest`）；
  - 补齐 `final_gatekeeper` 节点 trace；暂停态 `gatekeeper_passed` 修正为 `None`；
  - `HostSessionStore` 全面改用 `atomic_write_text()`（临时文件 + `fsync` + `os.replace`），新增 `HostSessionStore.start()` 与节点级 checkpoint 回调，超时/异常/中断时持久化一致 `interrupted` 状态并支持 `adt resume` 幂等续跑。
- **单测与失败样例库**：
  - 新增 `tests/test_v05_rc5_m1_reliability_and_e2e.py`（8 个 M1 回归/安全/恢复单测，总单测 `45 -> 53` 全绿）；
  - 新建 `records/failures/` 真实失败样例库（首批 3 条脱敏真实端到端样例）。

---

## 2. 提升了什么（全部来自真仓前后实测与 5 套只读基准）

- **真实仓库 `memory-vault` 端到端前后实测对比（`v0.5.0-rc4 -> v0.5.0-rc5`，`host` 模式）**：
  - **Run 1（`branch_analyze --depth deep`）**：
    - 峰值单步 CLI Stdout：**`58,358 B -> 22,612 B`（`-61.3%`）**；
    - 3 个专家节点覆盖不重复核心源码：**`3 -> 9` 份（`3.0x`）**，`code_reader` 自动读入 `lib/store.py` / `lib/facets.py`，`auditor` 精准覆盖 `hooks/` 并返回 12 条靶向检索命中；
    - 暂停态 `gatekeeper_passed`：`True`（误导）→ **`None`**，完结态 `True` 且输出 `final_gatekeeper` trace (`5.135 ms`)。
  - **Run 2（`branch_build_fix --code-changed --enable-test-runner`）**：
    - 峰值单步 CLI Stdout（Step 2 `debugger`）：**`107,566 B -> 28,108 B`（`-73.9%`）**；
    - 完整 467 行 diff（`39,127 B`）与完整 `unittest` 日志均自动原子落盘 `.adt/sessions/<sid>/artifacts/`；
    - 真实 `unittest` 执行次数与总耗时：**`3 遍 / 12,147 ms` → `1 遍 / 4,604 ms`（`-62.1%`）**，Step 4 (`169.7 ms`) 与 Step 5 (`78.2 ms`, `final_gatekeeper` `3.36 ms`) 全部命中指纹缓存。
- **真实脏工作区密钥防护复测（`CQUPT-auto-c-train`，含 `M .env`）**：
  - `redacted_secret_files=['.env']`，`diff_stat` / `diff_excerpt` / `_full_diff` 中 `.env` 泄露为 **`0`**。
- **5 套不可变只读基准全量回归（`engine-0.5.0-rc5`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部 **`100.0%`**。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **离线主引擎延迟微小波动（`analyze_v1`）**：`avg_latency_ms` 由 `30.896 ms -> 36.324 ms`（因 `read_file_safe` 默认单文件行窗由 50/60 行提升至 80 行以减少头文件截断），仍在 `< 40 ms` 区间且换来真实端到端核心代码覆盖率 `3x` 提升与 `build_fix` 端到端总耗时 `-62.1%`。
- **尚未实测项（严禁硬编）**：`真实公网 API 端到端对照实验（实验 A / 实验 B）`、`真实 API Token 消耗与公网 P95 延迟` 当前为 `N/A（待 M2 接入真实 API Key 后实测）`。
