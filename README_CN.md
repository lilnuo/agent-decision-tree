# agent-decision-tree (`adt`)

[![CI](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml/badge.svg)](https://github.com/lilnuo/agent-decision-tree/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)

[English](README.md) | **简体中文**

**零外部依赖的「自进化 Agent 决策树」引擎（Self-Evolving Decision Tree Engine）。**

把 Agent 工作流声明成一棵透明的 YAML 决策树 + Markdown 节点策略（`tree.yaml` + `prompts/*.md`），只需给它**训练集、严格隔离的盲测集和 20 行评分函数**，一条命令即可让它**零人工干预地多代自动进化**：自己反思错题、改写节点 Prompt、调整路由规则、把轻节点降级为快模型、自动回滚退化变异，并输出完整的 **Mermaid 进化谱系与每代 `git diff`**。

---

## 一眼看懂：零人工干预 `Gen 0 → Gen 3` 真实进化实测

在通用示例 [`examples/issue_triage/`](examples/issue_triage/)（`30 train` + `20 strictly held-out test`，Mutator **永远看不到 `test.jsonl`**）上，使用真实公网 API（`fast=gpt-6-sol` / `balanced=gpt-6.2-sol` / `strong=gpt-6.2-astra` / `mutator=gpt-6.3-astra`）一条命令跑完 3 代（总耗时 **7 分 51 秒**）：

| 代数 | Genome ID | Train 得分 | **Held-Out 盲测得分 / 全对率** | 盲测平均延迟 | 总 Token (Train+Test) | 重模型 Token | 树自主发现的变异 | 过拟合检查 |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| **Gen 0** | `gen-0` | `37.5%` | **`35.0%` / `0.0%`** | `8,907 ms` | `34,284` | `23,190` | 原始粗糙基线树（带错误 `urgent` 快路径） | OK |
| **Gen 1** | `gen-1-cand-2` | `51.7%` | **`51.2%` / `15.0%`** | `7,837 ms` | `32,689` | `23,391` | `mutate_prompt`（重写 `fast_urgent` 识别伪紧急需求） | OK |
| **Gen 2** | `gen-2-cand-2` | `96.7%` | **`95.0%` / `90.0%`** | `6,647 ms` | `45,262` | `31,810` | `mutate_prompt`（从上代回滚经验自学会安全/账单/严重度规则） | OK |
| **Gen 3\*** | `gen-3-cand-2` | `96.7%` | **`95.0%` / `90.0%`** | **`6,152 ms` (`-30.9%`)** | `114,004`\* | **`19,574` (`-38.5%`)** | `mutate_model_tier`（自主把 `classifier` 从 `strong` 降级为 `fast`） | OK |

> **\*诚实审计注记（Gen 3 总 Token 异常）**：在那次尚未加护栏的 `v0.7.0` 实跑中，`gen-3-cand-2` 虽然把重模型 Token 压低了 `-38.5%`、延迟降了 `-30.9%`，**但总 Token 从 `45,262` 暴涨到 `114,004`（Train 侧 `+205.4%`）**——原因是降级后的快模型 `gpt-6-sol` 单节点吐出了 `76,442` Token。依据留底铁律，历史原始 JSON 保持不动；**`v0.8.0` 已堵死该漏洞**：把 `GatewayRouter` 与真实美元成本（`--providers` / `--tier-prices`）及总 Token 防爆上限（带定价 `tok_ratio <= 1.50`、无定价 `<= 1.15`）直接接进 `pareto_compare`。未重跑真 API 前，不虚报任何新实测数据。

完整真实谱系图、逐代 Unified Diff 与原始 JSON 见：[`records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md`](records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Held-Out Test: 35.0% (0% pass)"]
    gen_1_cand_1["ROLLED BACK gen-1-cand-1<br/>mutate_prompt | Token 超预算被拦截"]
    gen_1_cand_2["PROMOTED Gen 1<br/>mutate_prompt (fast_urgent) | Test: 51.2%"]
    gen_2_cand_1["ROLLED BACK gen-2-cand-1<br/>mutate_route | 被更优候选淘汰"]
    gen_2_cand_2["PROMOTED Gen 2<br/>mutate_prompt (severity_assessor) | Test: 95.0% (90% pass)"]
    gen_3_cand_2["PROMOTED Gen 3<br/>mutate_model_tier (classifier: strong→fast) | Test: 95.0%, Heavy -38.5%"]

    gen_0 -.->|"reject"| gen_1_cand_1
    gen_0 -->|"WIN"| gen_1_cand_2
    gen_1_cand_2 -.->|"reject"| gen_2_cand_1
    gen_1_cand_2 -->|"WIN"| gen_2_cand_2
    gen_2_cand_2 -->|"WIN"| gen_3_cand_2
```

### 反稻草人强基线实测：`Gen 0 → Gen 3` 真实美元帕累托（`v0.8.0`）

在 [`examples/issue_triage_strong_baseline/`](examples/issue_triage_strong_baseline/)（同一套 `30 train / 20 held-out`，**手写 3 阶段全 `strong` 强基线**，起点已达 `95.0%` 盲测得分）上，按标准档公开单价（`gpt-6-sol`/`6.2-sol` `\$2/\$10`、`gpt-6.2-astra`/`6.3-astra` `\$8/\$40` 每 1M tokens，未计缓存折扣）零人工跑完 3 代：

| 代数 | Genome ID | Train 得分 / 全对率 | **Held-Out 盲测得分 / 全对率** | 盲测平均延迟 | 总 Token (Train+Test) | **成本 (USD)** | 重模型 Token | 树自主发现的变异 | 过拟合检查 |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| **Gen 0** | `gen-0` | `90.0%` / `70.0%` | **`95.0%` / `85.0%`** | `12,049 ms` | `329,607` | **`$3.05100`** | `329,607` | 手写 3 阶段全 `strong` 强基线 | OK |
| **Gen 1** | `gen-1-cand-1` | `96.7%` / `90.0%` | **`100.0%` / `100.0%`** | `13,322 ms` | `321,389` | `$2.99454` | `321,389` | `mutate_prompt`（细化 `severity_assessor` 影响/告警规则） | OK |
| **Gen 3** | `gen-3-cand-2` | `95.8%` / `90.0%` | **`100.0%` / `100.0%`** | `12,624 ms` (`+4.8%`) | **`317,854` (`-3.6%`)** | **`$2.14844` (`-29.6%`)** | **`201,000` (`-39.0%`)** | `mutate_model_tier`（`policy_verifier`: `strong` → `balanced`） | OK |

> **诚实注记**：Gen 2 两个候选均被诚实拒绝（一个 Prompt 超 4,500 字符被校验器拦下；一个 `mutate_topology` 删节点导致 Train `96.7% → 95.0%`）。Gen 3 的 Mutator 读取了该回滚经验，保留 `policy_verifier` 仅把它降级为 `balanced`，实现 **USD `-29.6%` 且总 Token `-3.6%`**（彻底杜绝 Token 爆炸）。代价与边界：盲测延迟微升 `+4.8%`，Mutator 消耗 `20,848` Token，盲测样本量 `N = 20`。完整报告见 [`records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md`](records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md)。

---

## 为什么选择 `adt`？（与常见框架对比）

| 对比维度 | `agent-decision-tree` (`adt`) | DSPy / TextGrad | LangGraph / CrewAI | Promptfoo |
| :--- | :--- | :--- | :--- | :--- |
| **运行时依赖** | **零依赖**（纯 Python 3.10+ 标准库） | 重型 ML/SDK 栈 | 重型编排 SDK | Node.js + 配置 |
| **进化产物形态** | **白盒 `tree.yaml` + `prompts/*.md` + `git diff`** | 编译后优化器状态 | 静态手工维护 | 仅评测报告 |
| **优化范围** | **跨层联合**：Prompt + 路由规则 + 快慢模型档位 + 拓扑剪枝 | 主要优化 Prompt / Few-shot | 手工连线 | 仅评测矩阵 |
| **防过拟合与回滚** | **严格 Held-out 隔离 + `experience_log.jsonl` + 帕累托自动回滚** | 需手工维护划分 | 无内置机制 | 需手工断言 |

---

## 为什么做这个项目？（核心特性）

1. **领域无关的自进化内核（`adt evolve-loop`）**：
   - 不绑死任何业务场景——工单分流、SQL 生成、缺陷定位、文本抽取、代码审计都能接；
   - **4 类原子变异算子 + 运行时动态升档**：`mutate_prompt`（改节点 SOP）、`mutate_route`（改快筛/分支路由表达式）、`mutate_model_tier`（快/中/强分层 + 可选 `escalate_to_tier` / `escalate_when` 运行时智能升档）、`mutate_topology`（节点条件剪枝/删冗余节点）；
   - **`v0.9.0` 吸收 GEPA + OpenEvolve 核心机制**：逐节点 `node_traces` 精准归因、两阶段 Minibatch 级联快筛（`--minibatch-size`）、硬 USD 预算熔断（`--max-budget-usd`）、非支配帕累托前沿池，以及零 LLM 成本的血统感知模块化交叉合并（`merge_crossover`）；
   - **`v0.10.0` 安全/计费/模块化升级**：拦截 AST 私有属性访问、自动注入升档 JSON 契约并透传首轮草稿、`--tier-prices` 支持缓存命中 3 元组计费、激活帕累托前沿反馈闭环（灵感注入 + 停滞切亲 + 旧 `mutator_override` 签名兼容）；将 `auto_evolve.py` 拆为 5 个职责模块 + 65 行兼容门面，收紧宽泛异常捕获，并新增 `50/50` 多分支基准 `examples/support_router_multibranch/`（已完成 `live_api` 首跑验证）；
   - **严格防过拟合与回滚记忆**：Mutator 只看 `train` 错题、节点耗时热点与 `experience_log.jsonl`，永远看不到 `test.jsonl`；每次进化强制检查 `OVERFIT_WARNING` 并生成标准 `diff` 谱系。
2. **零外部依赖、纯 Python 3.10+ 标准库**：
   - 无需安装 LangChain / Ray / Docker，自带安全 AST 表达式求值（无 `eval`）、零依赖 YAML 加载器、多供应商 `GatewayRouter` 与原子会话落盘；代码仓库审计、MCP Server 与仓库记忆作为可选扩展按需使用。

---

## 3 分钟快速开始

### 1. 安装

```bash
git clone https://github.com/lilnuo/agent-decision-tree.git
cd agent-decision-tree
pip install -e .
```

### 2. 亲眼看决策树自己进化 3 代（`examples/issue_triage`）

`adt` 会自动读取当前目录或 `.adt/.env`（不覆盖已有环境变量），并内置 macOS 系统 CA 证书兜底（保持严格 `CERT_REQUIRED` TLS 校验）。

```bash
export ADT_API_KEY="sk-your-key"
export ADT_BASE_URL="https://api.openai.com/v1"   # 或任意 OpenAI 兼容网关

# 方式 A：接入多供应商 GatewayRouter（providers.yaml）并按真实美元成本做帕累托择优
adt evolve-loop \
  --task-dir examples/issue_triage \
  --out-dir archive/my_evolve_run \
  --generations 3 \
  --candidates-per-gen 2 \
  --providers config/providers.yaml \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o

# 方式 B：单端点模式下通过 --tier-prices 显式传入每百万 Token 美元单价（[input_usd, output_usd]）
adt evolve-loop \
  --task-dir examples/issue_triage \
  --out-dir archive/my_evolve_run \
  --generations 3 \
  --candidates-per-gen 2 \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o \
  --tier-prices '{"fast":[0.15,0.60],"balanced":[0.15,0.60],"strong":[2.50,10.00]}'
```

### 3. 反稻草人强基线实测（`examples/issue_triage_strong_baseline`）

如果工程师已经手写好了高质量 3 阶段强模型基线树，`adt evolve-loop` 还能否通过 `mutate_model_tier` 与 `mutate_topology` 在不掉精度的前提下自动压低真实美元成本与延迟？直接跑：

```bash
adt evolve-loop \
  --task-dir examples/issue_triage_strong_baseline \
  --out-dir records/runs/evolve-issue-triage-strong-live \
  --generations 3 \
  --candidates-per-gen 2 \
  --providers config/providers.yaml \
  --model-fast gpt-4o-mini \
  --model-balanced gpt-4o-mini \
  --model-strong gpt-4o
```

运行结束直接查看 `EVOLUTION_REPORT.md` 与冠军基因组 `champion/`。

### 4. 接入你自己的任务（Bring Your Own Task）

只需要建一个目录放 4 个文件：

```text
my_task/
├── tree.yaml        # 初始 Gen 0 行为决策树
├── prompts/         # 各节点的初始 Markdown 策略
├── train.jsonl      # 供 LLM Mutator 反思的训练集
├── test.jsonl       # 严格隔离的盲测集（绝不喂给 Mutator）
└── evaluator.py     # 实现 evaluate(task, state) -> {"score": 0..1, "passed": bool, "feedback": str}
```

然后执行 `adt evolve-loop --task-dir my_task --generations 5`。

---

## 完整实测账单（严格分账，严禁硬编）

> 遵循 [`records/LEDGER.md`](records/LEDGER.md) 铁律：**CI 确定性回归门禁**、**不可变盲测集**与**真实公网 API 实测**严格分表标注，成功与代价同列公示。

| 验证维度 | 口径 / 模型 | 实测结果 | 溯源记录 |
| :--- | :--- | :--- | :--- |
| **自进化决策树实测 (`examples/issue_triage`)** | `live_api` (`30 train / 20 held-out`, `gpt-6-sol` + `6.2-astra` + `6.3-astra`) | `v0.7.0` 护栏前实测 `Gen 0 → Gen 3`：盲测得分 **`35.0% -> 95.0%`**（全对率 **`0% -> 90%`**），延迟 **`-30.9%`**，重模型 Token **`-38.5%`**，`OVERFIT=False`（注：Gen 3 总 Token 曾暴涨 `45,262 -> 114,004` / Train `+205.4%`，`v0.8.0` 已接入 USD 帕累托与 Token 防爆上限修复） | [EVOLUTION_REPORT.md](records/runs/evolve-issue-triage-live/EVOLUTION_REPORT.md) · [op-0021](records/operations/op-0021-v070-self-evolving-tree-engine.md) · [op-0022](records/operations/op-0022-v080-refocus-cost-pareto-and-cleanup.md) |
| **强基线帕累托降本实测 (`examples/issue_triage_strong_baseline`)** | `live_api`（`30 train / 20 held-out`, `gpt-6-sol`/`6.2-sol` `$2/$10` + `6.2-astra`/`6.3-astra` `$8/$40` per 1M） | **`v0.8.0`**：盲测 **`95.0%/85.0% → 100.0%/100.0%`**，成本 **`$3.05100 → $2.14844` (`-29.6%`)**，tok **`-3.6%`**，延迟 `+4.8%`；**`v0.9.0`**（归因 + Merge + 动态升档）：**`gen-2-merge-1` 零成本双杀双亲**，`gen-3-cand-2` 剪枝 `classifier` 达成成本 **`$3.33006 → $1.89290` (`-43.2%`)**、tok **`-46.7%`**、延迟 **`-25.7%`**、盲测 `91.2%/70% → 92.5%/80%`（诚实短板：2/6 超 4.5k 字符、`pruned=0`、`$12.59` 微超 `$12.0` 上限） | [v0.8.0](records/runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md) · [v0.9.0](records/runs/evolve-issue-triage-strong-v090-live/EVOLUTION_REPORT.md) · [对比](records/comparisons/v080-vs-v090-strong-baseline-ablation.md) |
| **代码仓库工具增强 A/B 实测 (`examples/code_repo_audit`)** | `live_api` (`m2_real_e2e_v1`, `N = 10`) | **All-Strong**（`gpt-6.3-astra`）：F1 **`69.6%`** vs Fair 单轮 `48.9%`（10/10 胜，代价 Token `2.72x`）；**Tiered 混搭**：F1 **`61.6%`**（`+12.7pp`）、P50 **`34.9s`**（快单轮 **`32.9%`**）、重模型 Token **`91.4k`**（比单轮还少 **`13.3%`**） | [四方帕累托](records/comparisons/m2-live-4way-pareto-gpt63-tiered.md) · [fail-005](records/failures/fail-005-live-api-amnesia-and-blind-reads.md) |
| **20 题不可变盲测集 (`e2e_blind_v1`)** | `local`（12 口语/否定对抗 + 8 未见异构仓） | 路由 **`50.0% -> 95.0%`**；整题通过率 **`65.0%`**（诚实暴露 7 题开放边界：局部否定歧义与 Ruby/PHP/C#/Swift/Kotlin/`Makefile`） | [op-0017](records/operations/op-0017-hybrid-router-and-blind-benchmark-v050rc6.md) · [fail-004](records/failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) |
| **多分支客服路由基准 (`examples/support_router_multibranch`)** | `live_api`（`50 train / 50 held-out`, `gpt-6-sol` + `6.2-sol` + `6.2-astra` + `6.3-astra`, 3 元组缓存定价） | **`v0.10.0`**（`14m38s`, `$9.36` vs `$16.0` 上限）：盲测 **`98.4%/94.0% → 98.8%/98.0%`**，重模型 Token **`-51.9%`**，含缓存 USD **`$2.71173 → $1.25017` (`-53.9%`)**，总 Token `-4.2%`，延迟 `+12.6%`，`OVERFIT=False`（`0/6` 失效、`pruned=2`、`merge=1/1`、`切亲=1`；口径提示：含缓存 USD 混入缓存预热波动） | [EVOLUTION_REPORT.md](records/runs/evolve-support-router-multibranch-v010-live/EVOLUTION_REPORT.md) · [op-0028](records/operations/op-0028-v010-multibranch-live-api-run.md) |
| **ADT 自我进化出厂默认树 (`examples/self_evolve_adt`)** | `live_api`（`12 train / 8 held-out`, `tree.yaml v0.1.1 → v0.1.2`, `gpt-6-sol` + `6.2-sol` + `6.2-astra` + `6.3-astra`） | **`v0.11.0`**（`31m08s`, `$13.77` vs `$16.0` 上限）：自主取消 `repo_mapper.md` 硬凑 `3~8` 引用下限；盲测 **`66.0%/25.0% → 75.0%/62.5%`**，延迟 **`-33.1%`**，`failed_calls 1/1→0/0`，`OVERFIT=False`（诚实代价：无缓存目录价 **`+6.5%`**、实付含缓存 `-2.7%`、总 Token `+10.4%`）；已过 4 道门禁回填默认树 | [EVOLUTION_REPORT.md](records/runs/evolve-self-adt-v011-live/EVOLUTION_REPORT.md) · [op-0029](records/operations/op-0029-v011-self-evolve-adt-own-tree.md) |
| **CI 确定性回归门禁** | `local`（111 单测 + 5 套 23 题） | 5 套回归门禁 **100.0%**，`e2e_blind_v1` 路由 **95.0%**，Python 3.10–3.12 CI 全绿 | [LEDGER.md](records/LEDGER.md) · [ci.yml](.github/workflows/ci.yml) |

---

## 可选扩展（代码仓库审计 / MCP Server / 持久化记忆）

`v0.8.0` 起已聚焦主线：**白盒自进化决策树引擎（`adt evolve-loop`）+ 多供应商 `GatewayRouter`**。旧版重复的 `reflect`/`evolve` 壳以及与决策树无关的 PR 审查脚本已在 `v0.8.0` 移除。其余工具保留为可选扩展：

```bash
# 运行全部单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 初始化工作区配置与 MCP 客户端片段
adt init --dir /path/to/your-repo

# 启动零依赖 MCP stdio 服务端（接入 Cursor / Claude Code / Antigravity）
adt serve-mcp --default-repo /path/to/your-repo

# 运行代码仓库分析示例（本地确定性 / 宿主接力 / 多供应商 API 网关）
adt run --goal "分析核心入口与模块边界" --repo . --executor local
adt run --goal "定位登录模块空指针原因" --repo . --executor api --providers config/providers.yaml
```

---

## 仓库结构

```text
agent-decision-tree/
├── src/adt/
│   ├── evolution/             # ★ 核心：模块化自进化引擎 (genome/pareto/mutator/report/runner + auto_evolve 门面)、Benchmark、Comparator、ExperienceLog
│   ├── gateway/               # ★ 多供应商硬门槛路由、缓存有效美元定价、滑动窗口 P90/质量熔断
│   ├── engine/                # 声明式行为树引擎、黑板状态、Gatekeeper、ArtifactManager、原子会话与 RepoMemory
│   ├── executors/             # OpenAI 兼容执行器（接网关 + 按 tier 裁剪与黑板透传）、HostBridge、LocalDeterministic
│   ├── mcp/                   # 可选：零依赖 MCP JSON-RPC 2.0 stdio 服务端 (`adt serve-mcp`)
│   ├── tools/                 # 可选：代码仓库工具（路径越界拦截、密钥脱敏、git diff 与白名单单测）
│   └── utils/                 # 安全 AST 条件求值、零依赖 YAML 加载器与 Prompt 加载
├── examples/
│   ├── issue_triage/                  # 示例 #1：通用工单分流自进化任务（30 train / 20 held-out test）
│   ├── issue_triage_strong_baseline/  # 示例 #2：反稻草人强基线帕累托降本自进化任务
│   ├── support_router_multibranch/    # 示例 #3：多分支路由 + 动态升档基准（50 train / 50 held-out，已完成 live_api 首跑）
│   ├── self_evolve_adt/               # 示例 #4：真吃自家狗粮——进化 ADT 出厂默认树（12 train / 8 held-out）
│   └── code_repo_audit/               # 可选示例：工具增强型代码仓库审计与 MCP 接入
├── benchmarks/                # 5 套确定性回归门禁 + 20 题盲测集 + M2 真实 API 评测集
├── tests/                     # 全量零依赖单元测试
└── records/                   # 操作总台账 LEDGER、失败样例库 failures/、真实进化报告与原始 JSON
```
