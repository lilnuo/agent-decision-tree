# agent-decision-tree (`adt`)

[![CI](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml/badge.svg)](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)

**面向代码库分析与缺陷修复的可控行为树编排、MCP Server 与多供应商 LLM 路由引擎。**（纯 Python 3.10+，**零外部运行时依赖**）

> 核心理念：把“不可控的多轮 Agent 对话”收束为**声明式 YAML 行为树 + 确定性安全/单测闸门 + 原子会话断点续跑 + 标准 MCP 工具接入**；每次演进遵循 `records/LEDGER.md` **严禁硬编铁律**，在只读基准集上实测前后对比，明确说出改了什么、提升了什么、降低了什么。

---

## 核心能力

1. **原生 MCP Server（`adt serve-mcp`）**：零依赖实现标准 JSON-RPC 2.0 over stdio，直接接入 **Cursor / Claude Code / Antigravity** 等 IDE Agent，无需手动复制粘贴 `adt resume`。
2. **可控编排与上下文治理**：声明式行为树隔离专职节点（`Repo Mapper` / `Code Reader` / `Auditor` / `Architect` / `Debugger` / `Coder` / `Reviewer`），搭配 `ArtifactManager` 大输出落盘卸载（真仓实测单步输出 `107.6KB -> 28.1KB`，`-73.9%`）与上下游靶向读盘。
3. **默认 Fail-Closed 安全与质量闸门**：默认 `proposal_only` 不直接写盘；内置 `is_within_root` 路径越界拒止、`.env`/私钥排除与内联脱敏、`git diff` + 白名单安全单测闸门及工作区指纹单测复用（真仓实测 `12.1s -> 4.6s`，`-62.1%`）。
4. **多供应商 LLM 路由网关（`GatewayRouter`）**：能力/上下文硬门槛过滤、缓存感知有效成本定价、粘性亲和、滑动窗口 P90 延迟/质量熔断与自动 Failover。
5. **仓库级持久记忆与 GitHub Actions 自动审 PR（`adt memory` / `adt review-pr`）**：支持写保护、锚定 `git_head_sha` 双向溯源与幂等去重的 `.adt/memory/` 持久记忆；配合 [`examples/adt-pr-review.yml`](examples/adt-pr-review.yml) 可一键接入 PR 自动审查（密钥泄露硬拦截 + 历史架构红线召回 + 幂等更新单条 PR 评论）。
6. **受控离线迭代与留底体系**：`Reflector` + `Evolver` + `Comparator` 在只读基准集上做单层受控配置迭代，全部实测记录可溯源至 [`records/LEDGER.md`](records/LEDGER.md) 与 [`records/failures/`](records/failures/README.md)。

---

## 3 分钟快速开始

### 1. 安装（零外部依赖，Python 3.10+）

```bash
git clone https://github.com/lilnuo/agent-decision-tree.git
cd agent-decision-tree
pip install -e .
```

### 2. 初始化工作区与模板

```bash
adt init --dir /path/to/your-repo
```

会在目标仓库下生成 `.adt/providers.yaml.example`、`.adt/.env.example`，并直接打印可复制粘贴的 MCP 客户端配置。

### 3. 接入 IDE Agent（MCP Server 模式，推荐）

在 **Cursor / Claude Code / Antigravity** 的 MCP 配置中加入：

```json
{
  "mcpServers": {
    "agent-decision-tree": {
      "command": "adt",
      "args": ["serve-mcp", "--default-repo", "/path/to/your-repo"]
    }
  }
}
```

暴露的 5 个标准 MCP 工具：

| 工具名 | 作用 |
| :--- | :--- |
| `adt_start_session` | 启动受控行为树会话，返回当前节点 SOP、卸载后的上下文与 `session_id` |
| `adt_resume_session` | 提交当前节点结构化结论并推进到下一节点，支持 `next_files` / `next_query` 靶向读盘 |
| `adt_list_sessions` | 查看所有已落盘会话与断点状态 |
| `adt_run_local` | 零 API 确定性快速基线分析与闸门校验 |
| `adt_repo_tool` | 直接调用带路径越界拦截与密钥脱敏护栏的只读/单测仓库工具 |

### 3.5 一键接入 GitHub Actions 自动审 PR（15 秒复制即用）

将 [`examples/adt-pr-review.yml`](examples/adt-pr-review.yml) 复制到你仓库的 `.github/workflows/adt-pr-review.yml` 即可启用（默认零 API Key 跑确定性密钥拦截 + 历史红线召回；配置 `OPENAI_API_KEY` 后可将 `--executor` 切为 `api`）：

```bash
# 本地直接预览当前分支相对 main 的 PR Review 报告
adt review-pr --base main --head HEAD --fail-on-secrets

# 写入一条受保护的仓库架构红线（PR 审查时自动召回校验）
adt memory add --type system_constraint --title "SQLite 必须开启 WAL" --content "所有写连接必须启用 WAL + BEGIN IMMEDIATE" --protected --source-doc docs/adr/001.md
```

### 4. CLI 常用命令

```bash
# 运行全部单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 1) 零 API 本地确定性基线分析
adt run --goal "分析这个项目的核心入口与模块边界" --repo . --executor local

# 2) 宿主会话接力（自动落盘 .adt/sessions/，支持崩溃/超时断点续跑）
adt run --goal "深度分析项目架构" --repo . --depth deep --executor host
adt resume <session_id> --summary "已完成仓库测绘" --refs "README.md,config/tree.yaml"
adt sessions

# 3) 真实 OpenAI 兼容接口 + 多供应商硬门槛网关路由
adt run --goal "定位登录模块空指针原因" --repo . --executor api --providers config/providers.yaml

# 4) 只读基准集实测与两版前后对比
adt bench --tree config/tree.yaml --suite benchmarks/analyze_v1.json --executor local --out records/runs/latest/analyze.json
adt bench-gateway --providers config/providers.yaml --suite benchmarks/gateway_routing_v1.json --strategy gated_effective_cost --out records/runs/latest/gateway.json
adt compare --run-a records/runs/v0.1.0/analyze_v1-local.json --run-b records/runs/v0.1.1/analyze_v1-local.json --out records/comparisons/diff.md

# 5) 离线受控配置复盘与单层迭代
adt reflect --run records/runs/v0.1.0/analyze_v1-local.json --config archive/v0.1.0/tree.yaml
adt evolve --run records/runs/v0.1.0/analyze_v1-local.json --config archive/v0.1.0/tree.yaml --suite benchmarks/analyze_v1.json
```

---

## 架构速览

```text
IDE Agent (MCP stdio) / CLI / API
        │
        ▼
[L1] 混合路由 (Hybrid Router：规则快筛 <10ms + 轻量模型兜底)
   ├── 简单任务 ──► 单跳快路径 (Fast Path)
   └── 复杂任务 ──► 行为树主干 (Sequence / Fallback / Parallel / Decorator)
         ├── 主干 A：代码工作 (Build & Fix)     -> Architect / Debugger / Coder / Reviewer
         └── 主干 B：项目分析 (Project Analysis) -> Repo Mapper / Code Reader / Auditor
        │
        ▼
[L3] 确定性质量与安全闸门 (Gatekeeper：proposal_only / 密钥脱敏 / 路径越界拦截 / git diff + 单测)
        │
        ▼
[L4] 黑板状态、Artifact 卸载与原子会话账本 (.adt/sessions/ + artifacts/)
        │
        ▼ (离线异步执行，0 阻塞在线响应)
[L5] 受控配置迭代与对比 (Reflector -> Evolver -> Comparator -> Archive)
```

详细架构设计见：[docs/architecture.md](docs/architecture.md) · `v1.0.0` 上线路线图见：[docs/ROADMAP_v1.0.md](docs/ROADMAP_v1.0.md)

---

## 实测状态（严格分账，严禁硬编）

> 遵循 [`records/LEDGER.md`](records/LEDGER.md) 铁律：**CI 确定性回归门禁**、**不可变盲测集（Held-out）**与**真实 LLM 实测**严格分表标注，绝不拿回归门禁的 100% 冒充真实泛化能力，未实测维度一律标 `N/A`。

| 验证维度 | 模式 / 口径 | 实测结果 | 溯源记录 |
| :--- | :--- | :--- | :--- |
| **CI 确定性回归门禁**（78 单测 + 5 套 23 题） | `local`（零 API，防退化门禁） | `analyze_v1` / `polyglot_v1` / `web_v1` / `build_fix_v1` / `gateway_routing_v1` **100.0%**，单测 **78/78** | [LEDGER.md](records/LEDGER.md) |
| **20 题不可变盲测集**（`e2e_blind_v1`） | `local`（12 口语/否定对抗 + 8 未见异构仓，零过拟合） | 路由 **`50.0% -> 95.0%`**（19/20）；整题通过率 **`20.0% -> 65.0%`**（13/20；剩余 7 题为局部否定歧义与 Ruby/PHP/C#/Swift/Kotlin/`Makefile` 已知边界） | [op-0017](records/operations/op-0017-hybrid-router-and-blind-benchmark-v050rc6.md) · [fail-004](records/failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) · [rc5-vs-rc6](records/comparisons/engine-0.5.0-rc5-vs-rc6-blind.md) |
| **真实仓库端到端排雷** | `host` + 16 跨语言真实仓库 | 单步 stdout `107.6KB -> 28.1KB`（`-73.9%`）；单测 `12.1s -> 4.6s`（`-62.1%`）；核心覆盖 `3 -> 9` 份；`.env` **0 泄露** | [op-0016](records/operations/op-0016-m1-e2e-reliability-security-artifacts-v050rc5.md) · [failures/](records/failures/README.md) |
| **真实公网 LLM A/B 对照（M2）** | `live_api`（`m2_real_e2e_v1`, `N = 10`） | **All-Strong**（`gpt-6.3-astra`）：F1 **`69.6%`** vs 单轮 `48.9%`（10/10 全胜，代价 Token `2.72x`）；**Tiered 混搭**（`gpt-6-sol`+`6.2-sol`+`6.3-astra`）：F1 **`61.6%`**（`+12.7pp`）、P50 **`34.9s`**（快单轮 **`32.9%`**）、重模型 Token **`91.4k`**（比单轮 `105.4k` 还低 **`13.3%`**） | [四方帕累托](records/comparisons/m2-live-4way-pareto-gpt63-tiered.md) · [op-0020](records/operations/op-0020-tiered-models-and-prompt-pruning-v064.md) · [fail-005](records/failures/fail-005-live-api-amnesia-and-blind-reads.md) |

---

## 仓库结构

```text
agent-decision-tree/
├── .github/workflows/ci.yml   # Python 3.10–3.12 单测 + 打包安装 + MCP stdio 冒烟 CI
├── pyproject.toml             # 标准 PEP 621 打包配置（注册 `adt` 入口与包内默认模板）
├── LICENSE                    # MIT License
├── src/adt/
│   ├── engine/                # 行为树引擎、黑板状态、Gatekeeper、ArtifactManager、原子会话
│   ├── mcp/                   # 零依赖 MCP JSON-RPC 2.0 stdio 服务端 (`adt serve-mcp`)
│   ├── gateway/               # 多供应商硬门槛路由、缓存有效价、滑动窗口 P90/质量熔断
│   ├── executors/             # local / host / OpenAI 兼容 API 执行器
│   ├── tools/                 # 路径越界拦截、密钥脱敏、git diff 与白名单安全单测工具
│   ├── evolution/             # 只读基准集、对比报告器、Reflector 与 Evolver 护栏
│   ├── defaults/              # 随 wheel 打包的默认 tree.yaml、providers 模板与 prompts SOP
│   └── utils/                 # YAML 加载器、表达式求值、Prompt 与路径解析
├── config/                    # 声明式 tree.yaml 与多供应商 providers.yaml
├── prompts/                   # 7 份专职节点 Markdown SOP
├── benchmarks/                # 5 套确定性回归门禁 + 1 套 20 题不可变盲测集 (`e2e_blind_v1.json`)
├── tests/                     # 全量单元测试（覆盖引擎、网关、进化、真实仓库排雷与 MCP）
└── records/                   # 操作总台账、开发日志、ISS-XXX 问题表、失败样例库与原始 JSON
```
