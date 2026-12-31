# `fail-003`：多节点深度审计“瞎接力”——连读 3 遍相同 3 个文件的 60 行 import 头

- **发现日期**：2026-12-31
- **关联 Issue**：`ISS-026`（P1 有效上下文退化）
- **基线版本**：`v0.5.0-rc4`（commit `dca0cee`）
- **触发场景**：真实 Python 仓库 `memory-vault` 上运行 `branch_analyze --depth deep`（`repo_mapper -> code_reader -> auditor`）。

## 1. 故障现象（真实实测数据）
- 尽管上游 `repo_mapper` 已经在 `referenced_files` 明确指出核心存储与治理逻辑在 `lib/store.py` 与 `lib/facets.py`：
  - Step 1 (`repo_mapper`) 读了 `['sidecars/memory-vault/server.py', 'server/mcp_server.py', 'hooks/bg_collect.py']` 各前 ~2000 字符；
  - Step 2 (`code_reader`) **又一模一样重读了这 3 个文件头**；
  - Step 3 (`auditor`) **第三次一模一样重读了这 3 个文件头**；
- 3 个专家节点合计跑完，实际只见过 **3 个不重复文件的 import/文件头**，`lib/store.py` 与 `lib/facets.py` 从未进入上下文，且 `read_file_safe` 未返回 `truncated: true` 截断标记。

## 2. 技术根因
- `read_entrypoints_bundle()` 无状态，既不接收上游 `referenced_files` 优先级队列，也不排除同一会话中上游节点已读过的文件；
- `HostSessionStore` 未跨 `resume` 步骤持久化 `read_files` 轨迹，CLI 也缺少 `--next-files` / `--next-query` 供宿主精准导向下一跳。

## 3. 修复与真仓前后对比（`v0.5.0-rc4 -> v0.5.0-rc5`）
- `read_file_safe()` 补齐 `start_line`、`lines_shown`、`truncated` 明确元信息，单文件默认行预算升至 80 行；
- `read_entrypoints_bundle()` 支持 `explicit_paths`（`--next-files` 最高优先）、`priority_paths`（上游 `referenced_files`）与 `exclude_paths`（跳过已读推进新文件）；`HostSessionStore` 跨步持久化 `read_files`；
- **同仓同链路实测对比（`memory-vault` `branch_analyze --depth deep`）**：
  - 3 个节点累计覆盖不重复核心源码文件：**`3 -> 9` 个（`3.0x`）**，Step 2 自动命中 `lib/store.py`、`lib/facets.py`，Step 3 精准命中 `hooks/pre_invocation.py`、`hooks/stop_collector.py`、`hooks/session_start.py` 及 `archived_at` 12 条搜索命中；
  - 峰值 CLI stdout：**`58,358 B -> 22,612 B`（`-61.3%`）**。
