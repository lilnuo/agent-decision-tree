# 操作留底：`op-0007` — 第二轮实战迭代提速与降噪（`ISS-005`~`ISS-007`，`engine-0.2.1 -> 0.2.2`）

- **时间**：2026-12-29 22:36 +08:00
- **操作类型**：调用链性能优化 / 源码入口降噪 / 对比器文案纠偏
- **前置事件**：同步完成真实项目 `lilnuo/CQUPT-auto-cpp-train` 安全与可靠性修复（`master@316f483`，`go vet` + `go test ./...` 全绿），随后用 `engine-0.2.1` 执行第二轮 Step-2 宿主接力复测并审阅对比报告，暴露出 `ISS-005`~`ISS-007`。
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-005`、`ISS-006`、`ISS-007`）
- **关联对比报告**：
  - 多语言基准对比：[engine-0.2.1 vs engine-0.2.2 (polyglot_v1)](../comparisons/engine-0.2.1-vs-0.2.2-polyglot.md)
  - 原有基准对比：[engine-0.2.1 vs engine-0.2.2 (analyze_v1)](../comparisons/engine-0.2.1-vs-0.2.2-analyze.md)

---

## 1. 改变了什么（客观记录）

- **目录索引共享与工具缓存 (`tree_engine.py` / `repo_tools.py` / `host_bridge.py`)**：
  - 按 `(repo_path, git_head_sha)` 缓存 `list_dir` 索引并在整条调用链复用，消除同任务 4~5 次重复 `os.walk`；
  - `tool_only` 节点（如 `dep_scanner`）接入 `RepoCache`；
  - `HostBridgeExecutor` 增加 `has_response(node_id)`，接力恢复时跳过已完成节点的重复磁盘工具调用。
- **辅助目录降权 (`repo_tools.py`)**：
  - 新增 `_is_aux_path()`，将 `tools/`、`scripts/`、`examples/`、`tests/`、`benchmarks/` 排到核心业务源码之后。
- **对比报告精确归因 (`comparator.py`)**：
  - 区分“当前执行模式未调用外部大模型/评判器”与“基准集未声明该项断言”。
- **回归测试**：新增 `test_iss005_006_tool_cache_and_aux_entrypoint_demotion`（总单测 `9 -> 10`，全部通过）。

---

## 2. 提升了什么（全部来自真实跑分 JSON）

- **`benchmarks/polyglot_v1.json`（`0.2.1 -> 0.2.2`）**：
  - **P50 端到端延迟**：`43.532 ms` -> **`29.033 ms`**（**-14.499 ms / -33.3%**）
  - **P95 端到端延迟**：`69.205 ms` -> **`38.561 ms`**（**-30.644 ms / -44.3%**）
  - **平均端到端延迟**：`56.368 ms` -> **`33.797 ms`**（**-22.571 ms / -40.0%**）
  - 路由准确率、Pass@1、技术栈识别率、入口识别率、源码上下文覆盖率全部稳在 **`100.0%`**。
- **`benchmarks/analyze_v1.json`（`0.2.1 -> 0.2.2`）**：
  - **P50 端到端延迟**：`44.586 ms` -> **`30.077 ms`**（**-14.509 ms / -32.5%**）
  - **P95 端到端延迟**：`59.485 ms` -> **`44.965 ms`**（**-14.520 ms / -24.4%**）
  - **平均端到端延迟**：`41.095 ms` -> **`29.241 ms`**（**-11.854 ms / -28.8%**）
  - **缓存命中次数**：`3` -> **`6`**（**+3**）
- **真实仓库 `CQUPT-auto-cpp-train` Step-2 接力复测**：
  - 已完成的 `repo_mapper` 耗时：`14.693 ms` -> **`0.086 ms`**；
  - `parallel_recon` 墙钟耗时：`15.026 ms` -> **`1.065 ms`**；
  - `code_reader` 读取的核心源码：`['main.go', 'server/main.go', 'tools/aitest/main.go']` -> **`['main.go', 'server/main.go', 'ai/ai.go']`**。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **两套只读基准实测退化项**：**0 项**（质量全部持平 100%，延迟全线下降 24%~44%）。
- **客观结构代价**：`RepoCache` 在内存中多缓存了目录索引与 `tool_only` 结果（单仓库仅 KB 级，按 `git_head_sha` 隔离）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`输出软质量评分` 均为 `N/A`（本地无 API 模式未调用外部大模型）。
