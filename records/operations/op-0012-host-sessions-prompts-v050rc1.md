# 操作留底：`op-0012` — 宿主一键续跑、只给修改方案护栏与 `prompts/` 岗位说明书落地（`engine-0.4.0 -> 0.5.0-rc1`）

- **时间**：2026-12-30 13:45 +08:00
- **操作类型**：候选版（RC1）收口 / 宿主协作体验升级 / `proposal_only` 写盘安全边界 / `prompts/` SOP 体系落地
- **关联对比报告**：
  - 主引擎回归对比：[engine-0.4.0-vs-0.5.0-rc1-analyze.md](../comparisons/engine-0.4.0-vs-0.5.0-rc1-analyze.md)

---

## 1. 改变了什么（客观记录）

- **宿主优先会话持久化与一键续跑 (`src/adt/engine/session.py`, `src/adt/__main__.py`, `.gitignore`)**：
  - 新增 `HostSessionStore`（默认持久化至 `.adt/sessions/`，已加入 `.gitignore` 防止污染仓库）；
  - `adt run --executor host` 在节点暂停时自动保存会话并输出 `session_id` 与可直接复制的 `resume_hint`；
  - 新增 `adt resume <session_id> --summary "..." --refs "a.py,b.py"`（亦支持 `--response-file` 与 `--node` 纠偏覆盖）和 `adt sessions`，彻底淘汰手工拼接 `--host-responses resp.json` 的繁琐操作。
- **只给修改方案、不自动改盘 (`src/adt/tools/repo_tools.py`, `src/adt/executors/host_bridge.py`)**：
  - `repo_tools.run_tool` 对 `edit_file` / `write_file` 显式返回 `mode: "proposal_only", executed: False`，从工具层杜绝自动写盘；
  - `HostBridgeExecutor` 在交接包中声明 `write_policy: "proposal_only"`，并对 `coder` / `debugger` 自动附加 `data.patch_proposal` 输出结构指引。
- **独立岗位说明书体系 (`prompts/*.md`, `src/adt/utils/prompts.py`)**：
  - 新增 7 份专职节点 SOP（`repo_mapper.md`、`code_reader.md`、`auditor.md`、`architect.md`、`debugger.md`、`coder.md`、`reviewer.md`）与零依赖加载器 `load_node_prompt()`；
  - `HostBridgeExecutor` 与 `OpenAICompatExecutor` 自动按节点加载对应 SOP（支持 `fast_path_debug -> debugger.md` 回退），使 `tree.yaml` 中的 `editable_targets: ["config/tree.yaml", "prompts/"]` 真正落到实处。
- **版本与测试**：
  - 引擎版本号升级至 **`0.5.0-rc1`**（候选版，暂不直接封 `v1.0.0`，待真实项目高频打磨）；
  - 新增 4 个 RC1 单测 `tests/test_v05_rc1_host_sessions_and_prompts.py`（总单测 `29 -> 33`，全部通过）。

---

## 2. 提升了什么（全部来自真实跑分与 CLI 实测）

- **真实 CLI 全链路冒烟验证通过**：
  - `adt run --executor host --repo tests/fixtures/mini_go_repo` 自动生成会话并附带 `repo_mapper.md` 岗位 SOP 与 `write_policy="proposal_only"`；
  - 单条命令 `adt resume <session_id> --summary ... --refs "go.mod,main.go"` 一键推进完成并通过 `gatekeeper` 核验；
  - `adt sessions` 准确列出历史会话状态；
  - 单测同时验证了“填错幻觉路径被闸门拦截 -> `--node auditor` 修正复跑 -> `completed`”的完整自愈链路。
- **5 套只读基准全量回归（`engine-0.5.0-rc1`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部质量、合规与单测拦截指标保持 **`100.0%`**，零回归。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **单机微秒/毫秒级波动**：`analyze_v1` 平均延迟 `28.784 ms -> 31.476 ms`（`+2.692 ms`，P95 反降 `-1.965 ms`），`web_v1` `29.267 ms -> 39.527 ms`（单题本地磁盘抖动），质量全 100%。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 保持 `N/A`（当前定调以宿主优先，暂不强接外部 API）。
