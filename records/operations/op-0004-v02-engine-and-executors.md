# 操作留底：`op-0004` — 落地脑子解耦双模行为树引擎（v0.2）与首轮真实基准跑分

- **时间**：2026-12-29 22:05 +08:00
- **操作类型**：核心引擎开发 / 只读基准集与无硬编对比器落地

---

## 1. 改变了什么（客观记录）

- 实现 **零外部依赖** 纯 Python 3.10+ 行为决策树核心包（`src/adt/`）：
  - `src/adt/utils/yaml_loader.py` — 优先用 PyYAML，未安装时自动回退内置 YAML 子集解析器
  - `src/adt/utils/expr.py` — 基于 Python `ast` 的安全条件表达式求值器（禁用 `eval()`）
  - `src/adt/tools/repo_tools.py` — 零 LLM 确定性本地工具（`list_dir`、`scan_manifests`、`detect_entrypoints`、`search_code`、`read_file_safe`、`git_head_sha`）
  - `src/adt/engine/` — 异步行为树引擎（`router`、`fast_paths`、`sequence`、`parallel`、`fallback`、`tool_only`、`agent`、`RepoCache`、确定性 `Gatekeeper` 与失败重试）
  - `src/adt/executors/` — **脑子解耦三适配**：
    - `LocalDeterministicExecutor`（零 API 本地事实基线）
    - `HostBridgeExecutor`（宿主强模型协同交接包，支持 Antigravity / Cursor / Claude Code）
    - `OpenAICompatExecutor`（标准 OpenAI 兼容 HTTP 适配器，支持 OpenAI / DeepSeek / Gemini / Ollama）
  - `src/adt/evolution/` — 只读基准执行器（`benchmark.py`）与严禁硬编对比生成器（`comparator.py`）
  - `src/adt/__main__.py` — 统一 CLI（`run` / `bench` / `compare`）
- 新增不可篡改只读基准集 `benchmarks/analyze_v1.json`（6 题）与单元测试 `tests/test_engine_and_comparator.py`（7 个用例）。
- 归档基线配置 `archive/v0.1.0/tree.yaml`，并首次产出原始实测 JSON：`records/runs/v0.1.0/analyze_v1-local.json`。

---

## 2. 提升了什么（真实可验证数据）

- **工程可执行性**：从 0 行可执行代码提升至完整可跑通的 CLI + 行为树引擎 + 对比评测闭环；单元测试 `7/7 OK`（耗时 `0.573s`）。
- **首轮 `v0.1.0` 真实基准数据**（来源：`records/runs/v0.1.0/analyze_v1-local.json`，执行模式 `local_deterministic`）：
  - 质量闸门通过率：`100.0%`（6/6），文件引用真实率：`100.0%`，Pass@1：`100.0%`
  - 端到端延迟：P50 `28.088 ms` / P95 `48.117 ms` / 平均 `28.709 ms`
  - 并行实测验证（`bench-03`）：`repo_mapper (12.221 ms)` 与 `dep_scanner (15.758 ms)` 并行块墙钟耗时 `16.269 ms`（对比串行总和 `27.979 ms`）
  - 缓存实测验证（`bench-05`）：`repo_mapper` 冷启动 `12.221 ms` -> 缓存命中 `0.010 ms`（累计命中 2 次）
- **未实测项（严禁硬编）**：`avg_tokens_used = N/A`、`soft_quality_score = N/A`（本地无 API 模式未调用外部大模型）。

---

## 3. 降低了什么 / 暴露的真实问题

- **代码体积增加**：新增 `src/adt/`、`tests/`、`benchmarks/`，项目进入代码维护阶段。
- **首轮实测直接抓出 `v0.1.0` 的真实路由缺陷**：
  - `route_accuracy = 83.3%`（5/6）。`bench-04-repo-analyze-fallback` 文本中包含“失败”二字，触发了 `v0.1.0` 过于宽泛的 `fast_rules`（`has_traceback or has_error_log`），被误劫持进 `fast_path_debug`，未能进入 `branch_analyze` 验证 Fallback。该问题随即在 `op-0005`（`v0.1.1`）中控制变量修复并对比验证。
