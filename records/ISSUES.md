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
| `ISS-005` | 2026-12-29 | 第二轮迭代压测 + `analyze_v1` 对比 | 高 | `repo_tools.py` + `tree_engine.py` + `host_bridge.py` | 已修复并验证 | `engine-0.2.2` |
| `ISS-006` | 2026-12-29 | `CQUPT-auto-cpp-train` Step-2 接力复测 | 中 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.2.2` |
| `ISS-007` | 2026-12-29 | 审阅 `engine-0.2.0-vs-0.2.1-analyze.md` | 低 | `src/adt/evolution/comparator.py` | 已修复并验证 | `engine-0.2.2` |
| `ISS-008` | 2026-12-29 | `baozou-plant` 纯前端/JS 仓库实战 | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.2.3` |
| `ISS-009` | 2026-12-29 | `baozou-plant` 纯前端/JS 仓库实战 | 中高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.2.3` |
| `ISS-010` | 2026-12-30 | `v0.4.0` 质量熔断重试联调 | 高 | `state.py` + `tree_engine.py` | 已修复并验证 | `engine-0.4.0` |
| `ISS-011` | 2026-12-30 | `build_fix_v1` 基准首次实测 | 高 | `src/adt/engine/tree_engine.py` | 已修复并验证 | `engine-0.4.0` |
| `ISS-012` | 2026-12-30 | 8 仓库全量压测（`CQUPT-auto-c-train`） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc2` |
| `ISS-013` | 2026-12-30 | 8 仓库全量压测（`agent-decision-tree` 自测） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc2` |
| `ISS-014` | 2026-12-30 | 8 仓库全量压测（`adt` / `memory-vault` / `c-train`） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc2` |
| `ISS-015` | 2026-12-30 | 8 仓库全量压测（`cpp-train` / `memory-vault`） | 中 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc2` |
| `ISS-016` | 2026-12-30 | 8 仓库全量压测（`CQUPT-auto-c-train` `.env`） | 中高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc2` |
| `ISS-017` | 2026-12-30 | 外部开源压测（`fastapi/typer`、`honojs/hono`） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc3` |
| `ISS-018` | 2026-12-30 | 外部开源压测（`typer` / `hono` / `bubbletea`） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc3` |
| `ISS-019` | 2026-12-30 | 外部开源压测（`honojs/hono` TypeScript） | 中高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc3` |
| `ISS-020` | 2026-12-30 | 外部开源压测（`honojs/hono` `package.json`） | 中 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc3` |
| `ISS-021` | 2026-12-30 | 极端异构压测（`google/gson` Java 深目录） | 高 | `repo_tools.py` + `tree_engine.py` | 已修复并验证 | `engine-0.5.0-rc4` |
| `ISS-022` | 2026-12-30 | 极端异构压测（`colinhacks/zod` `packages/*`） | 高 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc4` |
| `ISS-023` | 2026-12-30 | 极端异构压测（`fmtlib/fmt` C++ CMake） | 中 | `src/adt/tools/repo_tools.py` | 已修复并验证 | `engine-0.5.0-rc4` |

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

---

### `ISS-005`：同任务重复 `os.walk` 扫目录 + 未缓存 `tool_only` 与已完成的宿主节点工具扫描
- **复现现象**：
  - `engine-0.2.1` 跑 `polyglot_v1` 平均延迟升至 `56.368 ms`、`analyze_v1` 升至 `41.095 ms`；
  - `CQUPT-auto-cpp-train` Step-2 接力恢复时，已经填好响应的 `repo_mapper` 仍耗时 `14.693 ms`，`parallel_recon` 耗时 `15.026 ms`。
- **根因**：单次任务里 `scan_manifests`、`detect_entrypoints`、`repo_mapper`、`search_code`、`auditor` 各自独立调用 `os.walk()`；`tool_only` 节点未接入 `RepoCache`；宿主接力恢复时 `_run_agent_node` 在检查 `host_responses` 前仍重复跑了一遍磁盘工具。
- **修复方案**：
  - 按 `(repo_path, git_head_sha)` 缓存一次 `list_dir` 索引并在全链路共享；
  - `tool_only` 节点接入 `RepoCache`；
  - `HostBridgeExecutor.has_response(node_id)` 命中时跳过该节点的重复磁盘工具扫描。
- **验证结果**：
  - `polyglot_v1` 平均延迟 **`56.368 ms -> 33.797 ms`（-40.0%）**，P95 **`-44.3%`**；
  - `analyze_v1` 平均延迟 **`41.095 ms -> 29.241 ms`（-28.8%）**，缓存命中 **`3 -> 6`**；
  - `CQUPT-auto-cpp-train` Step-2 恢复：`repo_mapper` **`14.693 ms -> 0.086 ms`**，`parallel_recon` **`15.026 ms -> 1.065 ms`**。

---

### `ISS-006`：`tools/` 等辅助诊断目录里的 `main.go` 抢占核心业务源码读取名额
- **复现现象**：`CQUPT-auto-cpp-train` Step-2 `code_reader` 默认读取的前 3 个源码文件为 `['main.go', 'server/main.go', 'tools/aitest/main.go']`，辅助工具文件挤掉了 `ai/ai.go` 等核心模块。
- **根因**：`detect_entrypoints` 与 `read_entrypoints_bundle` 仅按路径深度排序，未对 `tools/`、`scripts/`、`examples/`、`tests/` 等辅助目录降权。
- **修复方案**：新增 `_is_aux_path()` 降权规则，入口与自动读取优先选核心业务入口与非测试核心源码，最后才补辅助目录。
- **验证结果**：
  - `CQUPT-auto-cpp-train` Step-2 复测：`source_files_read` 变为 **`['main.go', 'server/main.go', 'ai/ai.go']`**；
  - 新增单测 `test_iss005_006_tool_cache_and_aux_entrypoint_demotion` 通过。

---

### `ISS-007`：`comparator.py` 对未声明断言的 `N/A` 原因文案不精准
- **复现现象**：`analyze_v1` 对比报告把未声明的 `stack_detection_rate` 标注为“当前执行模式未产生该项实测数据”，容易误解为本地模式不支持。
- **修复方案**：区分“当前执行模式未调用外部大模型/评判器”与“基准集未声明该项断言”。
- **验证结果**：`engine-0.2.1-vs-0.2.2-analyze.md` 文案已准确区分。

---

### `ISS-008`：纯前端/Web 项目入口全漏（`index.html` / `app.js` / `main.js`）且未统计 HTML/CSS
- **复现现象**：对 `lilnuo/baozou-plant`（含 `index.html`、`app.js`、`coop.js`、`bundle.js`）运行 `engine-0.2.2`，`detect_entrypoints` 返回空列表 `[]`，且 `detected_stack` 未识别 `HTML`。
- **根因**：`CODE_ENTRYPOINT_NAMES` 漏掉了前端高频入口（`index.html`、`app.js`、`app.ts`、`main.js`、`main.ts`、`server.js`、`server.ts`），`EXT_TO_LANG` 未纳入 `.html`/`.htm`/`.css`/`.scss`。
- **修复方案**：补齐前端代码入口与 HTML/CSS 扩展名，并在 `primary_language` 判定中让真实编程语言优先于标记/样式语言（`HTML`/`CSS`/`SQL`），避免纯前端项目被误判主语言为 HTML。
- **验证结果**：
  - `web_v1` 基准：`stack_detection_rate` **`0.0% -> 100.0%`**、`entrypoint_detection_rate` **`0.0% -> 100.0%`**；
  - `baozou-plant` 复测：`detected_stack = ["JavaScript", "HTML"]`，`primary_language = "JavaScript"`，`code_entrypoints = ["app.js", "index.html"]`。

---

### `ISS-009`：打包/压缩产物（`bundle.js`、`*.min.js`）挤占手写源码读取与符号提取名额
- **复现现象**：`baozou-plant` 里的 `bundle.js`（5,533 行自动打包产物）按字母排在 `coop.js` 前面，在 `web_v1` 修复前基线中直接抢占了 `code_reader` 前 3 个源码读取槽位（`handwritten_context_rate = 0.0%`）。
- **根因**：`read_entrypoints_bundle` 与 `extract_key_symbols` 仅对 `tools/` 等辅助目录降权，未识别构建打包/压缩/代码生成产物。
- **修复方案**：新增 `BUNDLED_OR_GENERATED_PATTERNS` 与 `_is_bundled_or_generated()`，自动降权 `bundle.js`、`*.bundle.*`、`*.min.*`、`*.chunk.js`、`*_pb2.py`、`*.pb.go`、`*.generated.*` 等产物。
- **验证结果**：
  - `web_v1` 基准：`handwritten_context_rate` **`0.0% -> 100.0%`**，且端到端延迟 **`41.368 ms -> 29.756 ms`（-28.1%）**；
  - `baozou-plant` 复测：`code_reader.source_files_read = ["app.js", "index.html", "coop.js"]`（3 个全是手写源码，彻底避开 5,533 行 `bundle.js`）；
  - 新增单测 `test_iss008_009_web_entrypoints_and_bundle_demotion` 通过。

---

### `ISS-010`：`gatekeeper` 失败重试时 `RepoCache` 复读脏缓存，导致重试失效
- **复现现象**：开启 `use_cache: true` 的节点（如 `repo_mapper`）在首次尝试产出幻觉路径时，`tree_engine.py` 先将该输出写入 `RepoCache`，随后 `gatekeeper` 拦下并触发重试时，重试直接命中缓存复读同一份幻觉结果，既不消费 `gatekeeper_feedback` 也不会触发供应商切换。
- **根因**：`tree_engine.py` 在重试分支仅清空 `state.agent_outputs`，未淘汰该仓库 commit 的已缓存 Agent 节点结果。
- **修复方案**：`RepoCache` 新增 `invalidate_agent_nodes(repo_path, head_sha)`（保留只读目录索引与 `tool:` 缓存，仅淘汰 Agent 推理缓存），在 `gatekeeper` 失败重试前调用。
- **验证结果**：`test_gatekeeper_quality_feedback_trips_gateway_breaker` 通过（幻觉供应商两次触发质检失败后自动熔断，第 3 次重试切至备用供应商通过闸门）。

---

### `ISS-011`：`infer_signals()` 漏识别“修复/修改/bug”且名词“项目”抢占“实现”意图
- **复现现象**：首次运行 `benchmarks/build_fix_v1.json` 路由准确率仅 `50.0%`——“修改 calc.py 修复加法计算问题”因未匹配“修bug”而掉入 `branch_learn`；“在项目中实现新的加法逻辑”因“项目”优先级高于“实现”被劫持到 `branch_analyze`。
- **根因**：`infer_signals()` 将被动名词（“项目”）放在动作动词（“实现/重构/修改”）之前，且未包含“修复/修改/bug”等高频动词。
- **修复方案**：调整意图判定优先级为“排错修复（含修复/bug） -> 重构 -> 实现/修改 -> 审计/调用链 -> 仓库理解”，并在 5 套基准集上全量回归验证。
- **验证结果**：`build_fix_v1` 路由准确率 `50.0% -> 100.0%`，`analyze_v1`/`polyglot_v1`/`web_v1` 全部保持 `100.0%` 零回归。

---

### `ISS-012`：未知隐藏点目录吃满 `list_dir` 截断上限，导致核心代码目录全漏扫
- **复现现象**：对 `CQUPT-auto-c-train` 运行 `v0.5.0-rc1`，因隐藏点目录排在 `a-z` 之前且未过滤，直接触发 `total_files=300, truncated=true`，漏掉整个 `ai/`、`server/`、`ocr/` 目录（Go 文件仅扫出 2 个）。
- **修复方案**：`list_dir()` 跳过所有以 `.` 开头的隐藏目录（`not d.startswith(".")`）。
- **验证结果**：`CQUPT-auto-c-train` 复测 `total_files: 300(truncated) -> 52(untruncated)`，Go 文件识别 `2 -> 30`，延迟 `202.0 ms -> 135.0 ms`（-33.2%）；新增单测 `test_iss012_hidden_dot_dirs_do_not_starve_list_dir`。

---

### `ISS-013`：`run_tests_safe()` 全局防递归哨兵错杀子夹具单测
- **复现现象**：对 `agent-decision-tree` 自身执行 `run_tests_safe()` 时，全局环境变量 `ADT_INSIDE_RUN_TESTS=1` 连带阻止了单测内对独立夹具目录 `tests/fixtures/mini_py_*` 的测试调用，导致误报 `FAILED (failures=2)`。
- **修复方案**：改为按解析后的仓库路径集合隔离（`ADT_TESTING_REPOS`），仅阻止同一仓库路径递归，放行不同路径的独立夹具测试。
- **验证结果**：`agent-decision-tree` 自身调用 `run_tests_safe()` 由 `FAILED (2)` 变为 **`PASS (OK, 38/38)`**；新增单测 `test_iss013_per_repo_recursion_guard_allows_isolated_fixture_tests`。

---

### `ISS-014`：`__init__.py`、`_private.py`、抓包 HTML 占满核心源码槽，且 `tests/fixtures/` 污染主技术栈
- **复现现象**：
  - `agent-decision-tree` 自测前 3 个源码槽被两个 `__init__.py` 占去 2 个，且因 `tests/fixtures/` 被误标为 Go+JS+HTML 项目；
  - `CQUPT-auto-c-train` 前 3 个源码槽被 600KB `page.html` / `progap.html` 占去 2 个；
  - `memory-vault` 漏掉 `server/mcp_server.py` 且先读了 `hooks/_state.py`。
- **修复方案**：`scan_manifests()` 优先统计非辅助目录语言；`read_entrypoints_bundle()` 降权非入口标记语言（HTML/CSS/SQL）与 `__init__.py`/`_*` 私有模块；`CODE_ENTRYPOINT_NAMES` 补齐 `mcp_server.py` / `wsgi.py` / `asgi.py`。
- **验证结果**：
  - `agent-decision-tree`：`detected_stack` 净化为 `["Python", "YAML-Config", "Markdown-Docs"]`，`source_files_read = ["src/adt/__main__.py", "src/adt/engine/gatekeeper.py", "src/adt/engine/session.py"]`；
  - `CQUPT-auto-c-train`：`source_files_read = ["main.go", "server/main.go", "ai/ai.go"]`；
  - `memory-vault`：`source_files_read = ["server/mcp_server.py", "sidecars/memory-vault/server.py", "hooks/bg_collect.py"]`。

---

### `ISS-015`：多子目录 Monorepo 单测与插件清单探测盲区（兼补 `pytest` / `cargo test`）
- **复现现象**：`CQUPT-auto-cpp-train` 采用 `mac/go.mod` + `windows/go.mod` 双目录结构，原 `_detect_default_test_cmd()` 仅查根目录导致返回 `no_test_suite_detected`；`memory-vault` 的 `plugin.json`/`mcp_config.json`/`hooks.json`/`sidecar.json` 未识别。
- **修复方案**：实现 `_detect_test_plan()` 支持根目录 `go test` / `cargo test` / `pytest` / `unittest` 及 1 层子目录 Monorepo 自动探测（优先匹配当前 OS 目录），并扩充插件清单名。
- **验证结果**：`CQUPT-auto-cpp-train` 复测 `run_tests` 由 `no_test_suite_detected` 变为 **`PASS (go test ./..., 4.51s)`**；`memory-vault` 识别全部 5 份清单文件。

---

### `ISS-016`：缺少敏感文件（`.env` / `*.key` / `*.pem`）防泄露拦截护栏
- **复现现象**：在 `CQUPT-auto-c-train` 根目录发现真实 `.env`，原 `read_file_safe()` 与 `search_code()` 未阻止读取敏感密钥文件。
- **修复方案**：新增 `_is_secret_file()` 黑名单（拦截 `.env`、`.env.*`、`*.pem`、`*.key`、`id_ed25519`、`credentials.json` 等，放行 `.env.example` 等模板），在 `read_file_safe()` 返回 `blocked: true, reason: "secret_file_redacted"` 并在 `search_code()` 跳过。
- **验证结果**：新增单测 `test_iss016_secret_files_blocked_from_read_and_search` 通过。

---

### `ISS-017`：`list_dir()` 按字母序深度优先遍历导致 `docs/`/`docs_src/` 吃光 300 文件配额、饿死核心源码
- **复现现象**：对 `fastapi/typer` 运行 `v0.5.0-rc2`，`docs/` 与 `docs_src/` 排在字母 `d` 吃满 `max_files=300` 截断上限，导致核心代码目录 `typer/` 完全未被扫到，`source_files_read` 读出 `["docs_src/.../main.py", "docs/js/custom.js", "docs/js/termynal.js"]`。
- **修复方案**：在 `list_dir()` 中引入 `_dir_walk_priority()`，让 `src/`、`lib/`、`pkg/`、`core/` 及与仓库同名的核心目录优先遍历，将 `docs/`、`docs_src/`、`examples/`、`tutorials/`、`tests/` 排到最后。
- **验证结果**：`fastapi/typer` 复测精准读出 **`["typer/__main__.py", "typer/cli.py", "typer/main.py"]`**，技术栈净化为 `["Python", "YAML-Config", "Markdown-Docs"]`，延迟 `108.4 ms -> 63.5 ms`（-41.4%）。

---

### `ISS-018`：辅助目录识别遗漏 `docs/`、`docs_src/`、`tutorials/` 与 `*-tests/`
- **复现现象**：`honojs/hono` 读入了 `runtime-tests/workerd/index.ts`，`charmbracelet/bubbletea` 读入了 `tutorials/basics/main.go`。
- **修复方案**：扩展 `AUX_DIR_NAMES` 覆盖文档/教程/示例/E2E 目录，并对 `-tests` / `_tests` / `-test` / `_test` / `-examples` 后缀目录名统一降权。
- **验证结果**：`honojs/hono` 核心源码变为 **`["src/index.ts", "src/client/index.ts", "src/jsx/index.ts"]`**；`bubbletea` 变为 **`["clipboard.go", "color.go", "commands.go"]`**。

---

### `ISS-019`：现代 TypeScript 符号提取归零（`symbol_hits = 0`）
- **复现现象**：对 `honojs/hono`（131 个 TS 文件）执行符号提取命中 0 条，漏掉 `export type`、`export const` 与 Barrel re-export `export { ... } from ...`。
- **修复方案**：扩展 `SYMBOL_PATTERNS` 支持 `export type/enum`、`export const/let/var` 及 `export { ... } from` 导出声明。
- **验证结果**：`honojs/hono` 符号命中 **`0 -> 12`**，新增单测 `test_iss019_typescript_export_const_type_and_barrel_symbols` 通过。

---

### `ISS-020`：`package.json` 测试脚本未纳入 `_detect_test_plan()`
- **复现现象**：对 `honojs/hono`（含 `package.json` 与 `pnpm-lock.yaml`）探测单测计划返回 `null`。
- **修复方案**：新增 `_detect_js_test_cmd()` 解析 `package.json` 的 `scripts.test`（忽略 `no test specified` 占位符），按 lockfile 与本机工具链选择 `pnpm` / `bun` / `yarn` / `npm test`，并纳入白名单。
- **验证结果**：`honojs/hono` 复测精准识别 **`["pnpm", "test"]`**，新增单测 `test_iss020_package_json_test_script_detection` 通过。

---

### `ISS-021`：Java/JVM 深层包目录被 `max_depth=4` 截瞎，且纯库项目多 `README.md` 占满源码读取槽
- **复现现象**：对 `google/gson`（`gson/src/main/java/com/google/gson/*.java`）运行 `v0.5.0-rc3`，仅扫出 2 个 Java 文件，`source_files_read = []`、`symbol_hits = 0`、`test_plan = null`；放宽深度后，根目录与子模块的多份 `README.md` 又先占满 3 个读取槽，导致仍未读入 `.java` 源码。
- **修复方案**：将默认 `max_depth` 由 `4` 提升至 `8`；`read_entrypoints_bundle()` 严格让代码入口与核心源码优先于文档 `README.md`；补齐 Java 类/接口/record 与 C++ class/struct 符号正则，以及 `pom.xml` (`mvn test`) / `build.gradle` (`gradle test`) 探测。
- **验证结果**：`google/gson` Java 文件识别 `2 -> 79`，`source_files_read` 读出 3 份核心 `.java` 源码，`symbol_hits` `0 -> 7`，单测计划 `["mvn", "test"]`。

---

### `ISS-022`：`packages/*` Monorepo 中 `bench/` 与 `docs-*` 子包抢占核心源码槽
- **复现现象**：对 `colinhacks/zod` 运行 `v0.5.0-rc3`，前 3 源码槽被 `packages/bench/index.ts` 与 `packages/docs-v3/index.html` 抢光，真正的 `packages/zod/src/index.ts` 排到第 7 位。
- **修复方案**：`AUX_DIR_NAMES` 补齐 `bench`/`benches`/`support`/`site`/`blog`，增加 `docs-*` / `bench-*` / `example-*` / `test-*` 前缀降权；`CORE_DIR_NAMES` 补齐 `packages`/`include`；入口与源码排序优先匹配与仓库同名的核心包（`_matches_repo_name`）。
- **验证结果**：`colinhacks/zod` 核心源码逆转为 **`["packages/zod/src/index.ts", "packages/zod/src/locales/index.ts", "packages/zod/src/mini/index.ts"]`**。

---

### `ISS-023`：非根目录辅助清单污染技术栈（如 `support/build.gradle` 注入 0 文件 Java）且缺 CMake `ctest` 探测
- **复现现象**：对 `fmtlib/fmt` 运行 `v0.5.0-rc3`，`support/build.gradle` 把 `Java: 0` 混进 `detected_stack`，且 `CMakeLists.txt` 未探测出 `ctest`。
- **修复方案**：`scan_manifests()` 仅允许根目录清单补 0 文件语言（并在已有 TS/JS 文件时不重复注 `Node/JS: 0`）；`_detect_test_plan_in_dir()` 新增 `CMakeLists.txt -> ["ctest", "--output-on-failure"]`。
- **验证结果**：`fmtlib/fmt` 技术栈净化为 `["C/C++", "YAML-Config", "Markdown-Docs"]`，核心源码读满 3 份（`src/fmt.cc`、`include/fmt/args.h`、`include/fmt/base.h`），单测命中 `ctest`。

---

### `ISS-024`：`git_diff_summary` 绕过 `ISS-016` 密钥护栏裸吐 `.env`，且路径越界与命令白名单存在边界漏洞
- **发现时间 / 场景**：2026-12-31，真实仓库端到端审计（`CQUPT-auto-c-train` 含 `M .env`）
- **现象与风险**：`git_diff_summary()` 直接执行 `git diff --unified=2` 未排除 `.env`/私钥文件；同时 `read_file_safe()` 与 `gatekeeper.py` 的 `str.startswith` 存在 `/repo` vs `/repo_evil` 前缀碰撞，`_is_safe_test_cmd()` 未拦截无分号的 `python3 -c` / `node -e` / `go run`。
- **根因**：安全防线只覆盖了读文件/搜索路径，遗漏了 `git diff` 通道及严格路径/子命令白名单。
- **修复状态**：**已修复 (`v0.5.0-rc5`, `op-0016`)**
- **验证结果**：`CQUPT-auto-c-train` 实测 `redacted_secret_files=['.env']` 且 0 泄露；新增 `test_iss024_*` 与 `test_fail_closed_*` 回归单测全部通过。

---

### `ISS-025`：端到端单步交接包 3x~7x 重复膨胀至 `107.6 KB`，且大 Diff / 单测日志静默截断无落盘
- **发现时间 / 场景**：2026-12-31，`memory-vault` 真实 `branch_build_fix`（`+1158/-58`）端到端实测
- **现象与风险**：Step 2 (`debugger`) CLI 输出高达 `107,566 B`（同一 `handoff_packet` 与 `latest_*` 被重复序列化 3~7 次）；467 行真实 diff 被截断至 120 行且其余 4 个核心文件 diff 静默丢失。
- **根因**：`handoff_packet` 同时写入 `blackboard`/`agent_outputs`/`pending_handoff`，`_summarize_blackboard` 重复回显当前节点已持有的 `git_diff`/`run_tests`，且缺少大输出 artifact 落盘器。
- **修复状态**：**已修复 (`v0.5.0-rc5`, `op-0016`)**
- **验证结果**：新增 `ArtifactManager` 落盘完整 `39.1 KB / 467 行` diff 与完整测试日志；同仓同步 stdout 由 `107,566 B -> 28,108 B`（`-73.9%`）。

---

### `ISS-026`：多节点深度审计下游盲目复读同一批文件前 60 行 import 头，漏读核心业务源码
- **发现时间 / 场景**：2026-12-31，`memory-vault` 真实 `branch_analyze --depth deep` 端到端实测
- **现象与风险**：`repo_mapper -> code_reader -> auditor` 三跳连续重复读取相同 3 个入口文件前 ~2000 字符，完全无视上游 `referenced_files` 指向的 `lib/store.py` / `lib/facets.py`，且未标 `truncated`。
- **根因**：`read_entrypoints_bundle()` 无跨节点已读排重与上游优先队列，`HostSessionStore` 未持久化 `read_files`，CLI 缺少 `--next-files`/`--next-query`。
- **修复状态**：**已修复 (`v0.5.0-rc5`, `op-0016`)**
- **验证结果**：同仓 3 跳覆盖不重复核心源码由 **`3 -> 9` 份（`3.0x`）**，`lib/store.py` / `lib/facets.py` / `hooks/*` 全部读入。

---

### `ISS-027`：`branch_build_fix` 多跳接力中未改盘仍重复跑 3 遍单测（12.1s），且 `final_gatekeeper` 缺失 trace
- **发现时间 / 场景**：2026-12-31，`memory-vault` 真实 `branch_build_fix` 端到端实测
- **现象与风险**：`debugger`、`reviewer`、`final_gatekeeper` 在工作区零改动情况下连续跑了 3 遍 `unittest`（总计 `12,147 ms`），且 Step 5 `traces` 不含 `final_gatekeeper` 耗时。
- **根因**：缺少工作区指纹级测试缓存复用机制，`HostSessionStore` 未持久化 `cached_run_tests`，`tree_engine.py` 未给 `final_gatekeeper` 记 `NodeTrace`。
- **修复状态**：**已修复 (`v0.5.0-rc5`, `op-0016`)**
- **验证结果**：基于 `working_tree_fingerprint()` 实现同指纹安全复用 + 改盘自动失效重跑，同仓实测总耗时由 `12,147 ms -> 4,604 ms`（`-62.1%`），并输出准确 `final_gatekeeper` trace。

---

### `ISS-028`：暂停态误报 `gatekeeper_passed: True`，且会话落盘非原子、缺异常中断断点一致性
- **发现时间 / 场景**：2026-12-31，`memory-vault` 端到端实测与 `session.py` 源码审计
- **现象与风险**：会话暂停在中间节点时即返回 `gatekeeper_passed: True`；`save_from_state` 裸 `write_text` 非原子写入，且节点超时/中途崩溃时无法持久化 `interrupted` 断点供 `adt resume` 幂等续跑。
- **根因**：`TaskState.gatekeeper_passed` 默认 `True` 未区分未运行态，`HostSessionStore` 缺少原子替换写入与 `engine.run` 的 `on_checkpoint` / `BaseException` 兜底。
- **修复状态**：**已修复 (`v0.5.0-rc5`, `op-0016`)**
- **验证结果**：暂停态准确返回 `gatekeeper_passed: None`；新增 `atomic_write_text` + `on_checkpoint` + `interrupted` 幂等续跑，经 `test_m1_atomic_session_and_crash_timeout_idempotent_recovery` 与 `test_m1_node_timeout_fails_cleanly_with_checkpoint` 全部验证通过。

---

### `ISS-029`：口语化/否定词意图路由误判，且 `tree.yaml` 声明的 `fallback_model_tier` 实际未接入执行
- **发现时间 / 场景**：2026-12-31，20 题不可变盲测集 `e2e_blind_v1` 首轮裸跑（`v0.5.0-rc5` 路由仅 `50.0%`，口语 12 题仅 `2/12`）
- **现象与风险**：未命中硬编码关键词的仓库口语需求全被默认扔进 `learn_concept`/`branch_learn`；`"先别改代码"` 被 `"改代码"` 误劫持进 `branch_build_fix`；无仓概念问题含 `"修复"` 被送进 `branch_build_fix`；`root.fallback_model_tier` 为死配置。
- **根因**：`infer_signals()` 缺乏否定护栏、无仓概念护栏与置信度标记，`_route()` 未实现低置信度异步轻量模型兜底。
- **修复状态**：**已修复 (`v0.5.0-rc6`, `op-0017`)**
- **验证结果**：`e2e_blind_v1` 路由准确率由 **`50.0% -> 95.0%`**，`test_v05_rc6_hybrid_router_and_blind.py`（4 项单测）验证 `fallback_model_tier` 正常触发。

---

### `ISS-030`：【已知开放边界】局部否定词句法歧义 & 未见语言生态（Ruby/PHP/C#/Swift/Kotlin）与手写 `Makefile` 单测
- **发现时间 / 场景**：2026-12-31，`e2e_blind_v1` 盲测（`v0.5.0-rc6` 整题通过率 `65.0%`，剩余 7 题未过）
- **现象与风险**：
  1. `blind-02`（`"抽干净点，但别动对外接口签名"`）中 `"别动"` 为局部约束，纯正则误判为全局只读；
  2. Ruby / PHP / C# / Swift / Kotlin 5 个未见生态暂未内置语言规则，手写 `Makefile` 未纳入自动测试白名单。
- **修复状态**：**刻意保留为已知边界（Open · Known Limitation）**——拒绝为刷盲测 100% 做临时特判，后续按需在插件化生态探测与真实 LLM 路由阶段演进。

---

### `ISS-031`：`OpenAICompatExecutor` 漏传 `upstream_blackboard` 导致 `api` 模式跨节点完全失忆
- **发现时间 / 场景**：2027-01-01，`gpt-6.3-astra` 真实公网 API 10 题实测（`m2-01` / `m2-10`）
- **现象与风险**：上游 `repo_mapper`/`architect`/`coder` 消耗数万 Token 产出的结构化结论完全未传给下游 `code_reader`/`reviewer`，导致 `m2-10` 的 `reviewer` 原话报错“上游未产出有效节点输出”。
- **根因**：`HostBridgeExecutor` 调用了 `_summarize_blackboard()`，但 `OpenAICompatExecutor.execute()` 构造 `user_payload` 时遗漏了 `upstream_blackboard`。
- **修复状态**：**已修复 (`v0.6.3`, `op-0019`)**
- **验证结果**：接入 `_summarize_blackboard()` 并新增 `test_iss031_openai_compat_forwards_upstream_blackboard`，同 10 题真 API 复测通过率由 `50% -> 100%`。

---

### `ISS-032`：多跳分析盲目读通用入口且 `exclude_paths` 排掉目标文件，导致专家节点拿不到目标源码
- **发现时间 / 场景**：2027-01-01，`gpt-6.3-astra` 真实 API 10 题实测（`m2-01` / `m2-03` / `m2-07`）
- **现象与风险**：审计网关（`m2-03`）未读 `gateway/router.py`，评估执行器（`m2-07`）未读 `openai_compat.py`，追踪 CLI（`m2-01`）因 `repo_mapper` 读过前 80 行被 `exclude_paths` 隐藏。
- **根因**：`read_entrypoints_bundle()` 未结合 `user_goal` 做相关性文件排序，也未对已读前段的目标文件做分段续读。
- **修复状态**：**已修复 (`v0.6.3`, `op-0019`)**
- **验证结果**：新增目标相关性排序 + `__read_line_ranges__` 续读（`81-160`）与单测 `test_iss032_*`，真 API 复测 F1 从 `33.2% -> 69.6%`（10/10 胜单轮）。

---

### `ISS-033` & `ISS-034`：Fallback 恢复误计 `json_valid=False` + 侦察并集稀释 Precision
- **发现时间 / 场景**：2027-01-01，`gpt-6.3-astra` 真实 API 10 题 Before 实测
- **现象与风险**：`code_reader` 90s 超时后由 `code_reader_lite` 成功恢复且闸门零报错，评测脚本仍记 `json_valid=False`；多节点 8–13 个引用并集将 Precision 稀释至 `20.5%`。
- **修复状态**：**已修复 (`v0.6.3`, `op-0019`)**
- **验证结果**：修正 `fallback_recovered` 判定、按终节点交付引用评估 Precision/F1（保留 `union_ground_truth_recall`）、对称 `120s` 超时，After 实测 Precision `20.5% -> 55.0%`、P50 延迟 `116.4s -> 42.4s`。
