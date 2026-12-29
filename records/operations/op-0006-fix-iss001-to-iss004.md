# 操作留底：`op-0006` — 修复实战暴露的 4 个问题（`ISS-001`~`ISS-004`，`engine-0.2.0 -> 0.2.1`）

- **时间**：2026-12-29 22:22 +08:00
- **操作类型**：工具链多语言增强 / 宿主分步接力修复 / 新增多语言基准与问题开发日志
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-001`、`ISS-002`、`ISS-003`、`ISS-004`）
- **关联对比报告**：
  - 多语言基准对比：[engine-0.2.0 vs engine-0.2.1 (polyglot_v1)](../comparisons/engine-0.2.0-vs-0.2.1-polyglot.md)
  - 原有基准回归对比：[engine-0.2.0 vs engine-0.2.1 (analyze_v1)](../comparisons/engine-0.2.0-vs-0.2.1-analyze.md)

---

## 1. 改变了什么（客观记录）

- **工具层 (`src/adt/tools/repo_tools.py`)**：
  - 修复 `ISS-001`：支持 Go / Python / TS / JS / Rust / C/C++ / Java / SQL 多语言识别，新增 `language_file_counts` 与主语言 `primary_language` 判定；
  - 修复 `ISS-002`：拆分 `code_entrypoints`（新增 `main.go`、`main.rs`、`main.cpp` 等）与 `doc_entrypoints`，优先排序真实代码入口；
  - 修复 `ISS-003`：新增 `read_entrypoints_bundle()` 与 `extract_key_symbols()`，无显式 `search_query` / `target_files` 时自动读取前 3 个核心代码入口并提取顶层符号（含真实文件路径与行号）。
- **引擎与宿主协同层 (`tree_engine.py` / `state.py` / `host_bridge.py` / `__main__.py`)**：
  - 上游 `dep_scanner` 发现的代码入口自动透传到下游节点工具参数；
  - 修复 `ISS-004`：`TaskState` 新增 `paused_at_node` / `pending_handoff`，`HostBridgeExecutor` 默认启用 `step_mode=True`，CLI 新增 `--handoff-mode step|batch` 与 `--host-responses <json>` 支持分步接力与恢复，并在交接包中附带紧凑 `upstream_blackboard`。
- **评测与日志治理**：
  - 新增自包含 Go 仓库测试夹具 `tests/fixtures/mini_go_repo` 与只读基准集 `benchmarks/polyglot_v1.json`；
  - 新增 2 个回归单测（总单测 `7 -> 9`，全部通过）；
  - 建立 `records/ISSUES.md` 与 `records/DEVLOG.md`。

---

## 2. 提升了什么（全部来自真实跑分 JSON）

- **`benchmarks/polyglot_v1.json`（`records/runs/engine-0.2.0/` vs `records/runs/engine-0.2.1/`）**：
  - **技术栈与主语言识别率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **代码入口识别率**：`50.0%` -> **`100.0%`**（**+50.0 pp**）
  - **无查询词源码上下文覆盖率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
- **真实 Go 仓库 `CQUPT-auto-cpp-train` 复测**：
  - `primary_language`: 未输出（误判 Python） -> **`"Go"`**（实测 `{"Go": 27, "Python": 1, "SQL": 1}`）
  - `code_entrypoints`: 0 个（仅扫出 2 篇 README） -> **7 个真实 `.go` 入口**（`main.go`, `server/main.go`, `tools/*/main.go`）
  - `host` 分步模式：正确暂停在 `paused_at_node = "repo_mapper"`，不再空跑下游节点。
- **`benchmarks/analyze_v1.json` 回归验证**：
  - 路由准确率、Pass@1、质量闸门通过率、文件引用真实率全部保持 **`100.0%`**，缓存命中保持 **`3`** 次。

---

## 3. 降低了什么 / 付出的客观代价（严禁隐瞒）

- **本地端到端延迟上升（磁盘读取真实源码与符号扫描的必然代价）**：
  - `polyglot_v1`：P50 `38.062 ms` -> `43.532 ms`（`+5.470 ms / +14.4%`）；P95 `44.963 ms` -> `69.205 ms`（`+24.242 ms / +53.9%`）；平均 `41.513 ms` -> `56.368 ms`（`+14.855 ms / +35.8%`）。
  - `analyze_v1`：P50 `35.860 ms` -> `44.586 ms`（`+8.726 ms / +24.3%`）；平均 `31.313 ms` -> `41.095 ms`（`+9.782 ms / +31.2%`）。
  - **权衡评估**：旧版耗时低是因为无查询词时直接返回空列表没干活；新版多花 ~10~15 ms 换取真实源码与符号上下文（绝对延迟仍仅 ~41~56 ms，完全可接受）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`输出软质量评分` 均为 `N/A`（本地无 API 模式未调用外部大模型）。
