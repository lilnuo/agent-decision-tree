# 问题记录与复盘表（Issues & Bug Registry）

> 记录在真实项目实战与基准评测中暴露的所有工程问题。每个问题必须包含：**发现来源、真实复现现象、根因、修复方案、回归用例与前后数据验证**。

---

## 总览

| 编号 | 发现时间 | 发现来源 | 级别 | 所属模块 | 状态 | 修复版本 |
| :--- | :--- | :--- | :---: | :--- | :---: | :---: |
| `ISS-001` | 2026-12-29 | `CQUPT-auto-cpp-train` Go 仓库实战 | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.2.1` |
| `ISS-002` | 2026-12-29 | `CQUPT-auto-cpp-train` Go 仓库实战 | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.2.1` |
| `ISS-003` | 2026-12-29 | `CQUPT-auto-cpp-train` Go 仓库实战 | 高 | `repo_tools.py` + `tree_engine.py` | 已修复并验证 | `engine-0.2.1` |
| `ISS-004` | 2026-12-29 | `CQUPT-auto-cpp-train` 宿主协同实战 | 中高 | `host_bridge.py` + `tree_engine.py` | 已修复并验证 | `engine-0.2.1` |

---

## 详细问题记录

### `ISS-001`：Go 项目被误识别为 Python（技术栈与主语言探测缺陷）
- **复现现象**：对 `lilnuo/CQUPT-auto-cpp-train`（27 个 `.go` 文件 + 1 个辅助脚本 `ocr/ocr_captcha.py`）执行 `dep_scanner`，明明扫到了 `go.mod`，但 `detected_stack` 却输出 `["Python", "Markdown-Docs"]`，完全遗漏 `Go`。
- **根因**：`scan_manifests()` 仅硬编码了 Python / Node / YAML / Markdown 规则，既未识别 `go.mod` / `.go` / `Cargo.toml` / `CMakeLists.txt` 等多语言特征，也未统计各语言文件数来区分主语言与辅助脚本。
- **修复方案**：
  - 扩展 `MANIFEST_TO_LANG` 与 `EXT_TO_LANG`（覆盖 Go / Python / TypeScript / JavaScript / Rust / C/C++ / Java / SQL）；
  - 统计真实文件数 `language_file_counts`，按文件数 + 根目录清单文件判定 `primary_language`，并按主导程度排序 `detected_stack`。
- **验证结果**：
  - `polyglot_v1` 基准：`stack_detection_rate` 由 **`0.0%` -> `100.0%`**；
  - `CQUPT-auto-cpp-train` 复测：`primary_language = "Go"`，`language_file_counts = {"Go": 27, "Python": 1, "SQL": 1}`，`detected_stack = ["Go", "Python", "SQL", "Markdown-Docs"]`。
  - 回归单测：`test_iss001_002_003_go_repo_stack_entrypoints_and_auto_context`。

---

### `ISS-002`：代码入口探测漏掉 `main.go` 等多语言真入口
- **复现现象**：对 `CQUPT-auto-cpp-train` 执行 `detect_entrypoints`，仅返回 `["README.md", "server/README.md"]`，把根目录 `main.go` 与 `server/main.go` 全部漏掉。
- **根因**：`ENTRYPOINT_CANDIDATES` 仅含 Python/JS 文件名且把文档 `README.md` 与代码入口混排。
- **修复方案**：
  - 拆分为 `CODE_ENTRYPOINT_NAMES`（新增 `main.go`、`main.rs`、`lib.rs`、`main.cpp`、`main.c`、`server.py`、`manage.py` 等）与 `DOC_OR_CONFIG_ENTRYPOINTS`；
  - 输出 `code_entrypoints`、`doc_entrypoints` 以及按“代码入口优先、浅路径优先”排序的 `entrypoints`。
- **验证结果**：
  - `polyglot_v1` 基准：`entrypoint_detection_rate` 由 **`50.0%` -> `100.0%`**；
  - `CQUPT-auto-cpp-train` 复测：精准识别 `["main.go", "server/main.go", "tools/*/main.go", ...]`。

---

### `ISS-003`：未传 `search_query` 时下游节点空跑，宿主交接包缺少核心源码上下文
- **复现现象**：在 `CQUPT-auto-cpp-train` 实战中未手动传 `--search-query`，`code_reader` 仅耗时 `0.85 ms`，`search_code` 返回空列表、`read_file` 默认去读 `README.md`，导致发给宿主的交接包里几乎没有真实源码片段。
- **根因**：上游 `dep_scanner` 发现的入口文件没有透传给下游节点；`search_code` 遇到空查询直接返回空；`read_file` 未指定文件时写死了回退 `README.md`。
- **修复方案**：
  - `tree_engine.py` 自动从 `blackboard["dep_scanner"]["detect_entrypoints"]` 提取 `code_entrypoints` 透传到下游 `tool_params["candidate_paths"]`；
  - `read_file` 未指定单文件时调用 `read_entrypoints_bundle()`，自动读取前 3 个核心代码入口（每文件限 50 行控制上下文体积）；
  - `search_code` 在 `query` 为空时自动回退至 `extract_key_symbols()`，扫描顶层 `func` / `type` / `def` / `class` / `HandleFunc` 等结构符号并附带真实文件与行号。
- **验证结果**：
  - `polyglot_v1` 基准：`code_context_nonempty_rate` 由 **`0.0%` -> `100.0%`**；
  - 代价记录（诚实留底）：因真实读取源码和提取符号，`polyglot_v1` 平均本地耗时由 `41.513 ms` 增至 `56.368 ms`（+14.855 ms），仍远低于 100 ms。

---

### `ISS-004`：`HostBridgeExecutor` 缺少分步接力机制，下游节点拿不到上游宿主推理结论
- **复现现象**：运行 `--executor host` 时，引擎一口气把 `repo_mapper`、`code_reader`、`auditor` 三个 `handoff_required` 全吐完才结束，`auditor` 无法消费上游 `code_reader` 的宿主推理结果。
- **根因**：`_run_agent_node` 将 `handoff_required` 等同于节点完成继续向下推进，未在宿主待接管节点处暂停。
- **修复方案**：
  - `TaskState` 增加 `paused_at_node` 与 `pending_handoff` 字段；
  - `HostBridgeExecutor` 默认启用 `step_mode=True`（CLI 支持 `--handoff-mode step|batch` 与 `--host-responses <json>` 恢复续跑）；
  - 每次暂停只吐出当前节点交接包（内含 `verified_tool_facts` 与紧凑摘要化的 `upstream_blackboard`），宿主填回当前节点响应后即可无缝推进到下一节点。
- **验证结果**：
  - 新增单测 `test_iss004_host_bridge_step_handoff_and_resume` 通过；
  - `CQUPT-auto-cpp-train` 复测确认引擎干净暂停在 `paused_at_node = "repo_mapper"`，不再空跑下游节点。
