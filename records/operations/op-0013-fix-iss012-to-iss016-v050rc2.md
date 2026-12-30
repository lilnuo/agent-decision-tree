# 操作留底：`op-0013` — 8 个真实仓库全量压测修复 `ISS-012`~`ISS-016`（`engine-0.5.0-rc1 -> 0.5.0-rc2`）

- **时间**：2026-12-30 23:16 +08:00
- **操作类型**：真实仓库压测排雷 / 工具层与安全护栏加固 / 候选版迭代 (`v0.5.0-rc2`)
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-012` ~ `ISS-016`）
- **关联对比报告**：
  - 主引擎回归对比：[engine-0.5.0-rc1-vs-rc2-analyze.md](../comparisons/engine-0.5.0-rc1-vs-rc2-analyze.md)

---

## 1. 改变了什么（客观记录）

- **工具层核心修复 (`src/adt/tools/repo_tools.py`)**：
  - 修复 `ISS-012`：`list_dir()` 跳过所有隐藏点目录（`not d.startswith(".")`），杜绝隐藏缓存/浏览器配置目录抢占 `max_files` 截断上限；
  - 修复 `ISS-013`：`run_tests_safe()` 防递归锁升级为按仓库路径隔离的 `ADT_TESTING_REPOS`，阻止同仓库无限递归且不再误杀独立夹具单测；
  - 修复 `ISS-014`：`scan_manifests()` 优先统计非辅助目录代码语言（避免 `tests/fixtures/` 污染技术栈）；`read_entrypoints_bundle()` 降权 `__init__.py`、`_*` 私有模块与非入口 HTML 抓包文件；`CODE_ENTRYPOINT_NAMES` 补齐 `mcp_server.py` / `wsgi.py` / `asgi.py`；
  - 修复 `ISS-015`：`_detect_test_plan()` 补齐 `cargo test`、`pytest` 及 1 层子目录 Monorepo（如 `mac/go.mod`）探测；`MANIFEST_NAMES` 补齐 `plugin.json`、`mcp_config.json`、`hooks.json`、`sidecar.json`、`go.work`；
  - 修复 `ISS-016`：新增 `_is_secret_file()` 安全护栏，在 `read_file_safe()` 与 `search_code()` 中硬拦截 `.env` / `.env.*` / `*.pem` / `*.key` / `id_ed25519` 等密钥文件（保留 `.env.example` 模板可读）。
- **版本与回归单测**：
  - 引擎与 `pyproject.toml` 版本同步升级至 `0.5.0-rc2`；
  - 新增 5 个专项回归单测 `tests/test_v05_rc2_real_repo_fixes.py`（总单测 `33 -> 38`，全部通过）。

---

## 2. 提升了什么（全部来自 8 仓库前后实测与 5 套只读基准）

- **本机 8 仓库全量复测前后对比（`rc1 -> rc2`）**：
  - **`CQUPT-auto-c-train`**：`total_files` `300(截断)` -> **`52(完整)`**，Go 文件识别 `2 -> 30`，核心源码 `["main.go", "page.html", "progap.html"]` -> **`["main.go", "server/main.go", "ai/ai.go"]`**，分析延迟 `202.026 ms -> 134.994 ms`（**-33.2%**）；
  - **`agent-decision-tree` 自测**：技术栈净化为 `["Python", "YAML-Config", "Markdown-Docs"]`，核心源码去掉两个 `__init__.py` 变为 **`["src/adt/__main__.py", "src/adt/engine/gatekeeper.py", "src/adt/engine/session.py"]`**，自测 `run_tests` 由 `FAILED (2)` -> **`PASS (OK)`**，分析延迟 `69.574 ms -> 51.949 ms`（**-25.3%**）；
  - **`CQUPT-auto-cpp-train`**：`run_tests` 由 `no_test_suite_detected` -> **`PASS (go test ./..., 4.51s)`**；
  - **`memory-vault`**：清单识别 `1 -> 5` 份，新增核心入口 **`server/mcp_server.py`**，源码读取去掉 `hooks/_state.py`。
- **5 套只读基准全量回归（`engine-0.5.0-rc2`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部质量与合规指标 **`100.0%`**；
  - `build_fix_v1` 平均耗时 `391.427 ms -> 358.786 ms`（**-8.3%**）。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **练习目录 `go record learning` 单测超时保护触发**：新加的 1 层子目录单测探测命中了练习目录 `go-demo/go.mod`，因该练习模块依赖拉取/耗时超过 10s，触发 `reason: "timeout"` 安全中止（符合超时保护预期）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 保持 `N/A`。
