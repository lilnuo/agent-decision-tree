# agent-decision-tree

一个面向 **代码工作、项目分析与深度学习** 的 **轻量、高速、可自我迭代的行为决策树多智能体框架**。

> 核心理念：吸收 **行为树（Behavior Tree）** 的可控编排与 **自进化智能体（RSI）** 的闭环实证思想——用声明式 YAML 树分管单一职责的专职智能体；每次自我迭代遵循**控制变量法**，在**只读基准集**上实测对比，**清晰说出改了什么、为什么改、快了还是慢了、强了还是弱了**。

---

## 为什么做这个项目？（差异化定位）

市面上已有不少优秀的科研级自进化框架（如 AFlow、Darwin Gödel Machine、EvoAgentX、OpenEvolve），但它们普遍偏重“高成本自动搜索刷学术榜单”。

`agent-decision-tree` 聚焦于 **个人日常研发与学习的务实落地**：
1. **低延迟可用**：硬规则前置 + 快慢模型分层 + 简单任务单跳短路 + `Parallel` 异步并发，不让多智能体拖成“一问等一分钟”。
2. **高可实现性（Config-First）**：核心行为树引擎约 200 行纯 Python（`asyncio` + `YAML`）即可写清；自我迭代优先作用于 `tree.yaml` 与 `prompts/`，安全可控、Diff 清晰、不把引擎改崩。
3. **透明可对比进化**：吸收 DGM 的 **Archive 版本档案树** 与 AFlow 的 **Experience 经验库**，每次只动一个层级变量，强制产出「差异说明 + 同题前后对比报告」。

---

## 五层架构速览

```text
用户输入（需求 / 仓库路径 / 报错 / 学习问题）
        │
        ▼
[L1] 混合路由节点 (Hybrid Router：规则快筛 <10ms + 轻量模型兜底)
   ├── 简单任务 ──► 单跳直达快路径 (Fast Path，跳过深层流水线)
   └── 复杂任务 ──► 进入行为树主干 (Sequence / Fallback / Parallel / Decorator)
         ├── 主干 A：代码工作 (Build & Fix)     -> Architect / Debugger / Coder / Reviewer
         ├── 主干 B：项目分析 (Project Analysis) -> Repo Mapper / Code Reader / Auditor
         └── 主干 C：深度学习 (Learning)         -> Tutor / Coach / Note-Taker
        │
        ▼
[L3] 质量闸门 (Gatekeeper：确定性硬检查优先 + 失败带因重试)
        │
        ▼
[L4] 黑板状态、缓存与轨迹 (Blackboard / Repo Cache / Trace / Experience Log)
        │
        ▼ (离线异步执行，0 阻塞在线响应)
[L5] 自我迭代与版本对比引擎 (Offline Evolution & Diff Engine)
   1. Reflector  (复盘官)  -> 结合 Trace + Experience Log 定位瓶颈
   2. Evolver    (迭代官)  -> 控制变量只改一层(L1节点 / L2路由 / L3拓扑)，输出差异说明
   3. Comparator (对比器)  -> 在「只读基准集」上对比基线 vs 候选（质量 + 速度 + 成本）
   4. Archive    (档案树)  -> 记录父子血缘与指标，保留有潜力的垫脚石版本，决定晋级或回滚
```

详细架构、速度优化策略与工程可行性分析见：[docs/architecture.md](docs/architecture.md)

---

## 仓库结构

```text
agent-decision-tree/
├── README.md                        # 项目定位、架构速览与路线图
├── records/                         # 【留底专区】每次操作留底、问题记录、开发日志与原始实测 JSON
│   ├── LEDGER.md                    # 操作与进化总台账（铁律：有据可查，无数据不硬编）
│   ├── DEVLOG.md                    # 项目开发日志（决策、踩坑与实战复盘）
│   ├── ISSUES.md                    # 问题记录表（ISS-XXX 根因、修复与回归验证）
│   ├── operations/                  # 单次操作留底：改了什么 / 提升了什么 / 降低了什么
│   ├── comparisons/                 # 两版实测数据对比报告
│   └── runs/                        # 原始运行与基准实测 JSON（对比数据唯一溯源）
├── docs/
│   ├── architecture.md              # 五层架构、行为树原语、速度与可行性设计、借鉴说明
│   └── evolution/
│       └── v0.1-template.md         # 自我迭代「差异说明 & 前后对比」标准报告模板
├── config/
│   └── tree.yaml                    # 声明式行为决策树配置 (v0.1，含快慢路径与并发节点)
├── benchmarks/                      # （规划中，对迭代模块只读）基准测试集与硬指标评分器
├── archive/                         # （规划中）历史版本配置、血缘与迭代经验库
└── src/                             # （规划中）轻量 Python 引擎、专职智能体与对比工具
```

> **留底铁律**：每次操作必在 [records/LEDGER.md](records/LEDGER.md) 留底，版本间必出数据对比；任何尚未实测的指标一律标注 `N/A`，严禁硬编数据。

---

## 快速开始（零外部依赖，Python 3.10+ 直接跑）

```bash
# 1. 运行单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 2. 单次任务执行（日常推荐 --executor host 宿主接力，自动存会话 + 一键 resume）
#    - host : 宿主协作主模式（自动落盘 .adt/sessions/，附带 prompts/<node>.md SOP，写盘默认 proposal_only）
#    - local: 零 API 本地确定性基线
#    - api  : 可选 OpenAI 兼容接口（可附加 --providers config/providers.yaml 启用多供应商硬门槛网关路由与 Failover）
PYTHONPATH=src python3 -m adt run --goal "深度分析项目架构" --repo . --depth deep --executor host
PYTHONPATH=src python3 -m adt resume <session_id> --summary "已完成仓库测绘" --refs "README.md,config/tree.yaml"
PYTHONPATH=src python3 -m adt sessions
PYTHONPATH=src python3 -m adt run --goal "分析这个项目的核心入口" --repo . --executor local
PYTHONPATH=src python3 -m adt run --goal "分析这个项目的核心入口" --repo . --executor api --providers config/providers.yaml

# 3. 跑只读基准集并留底原始 JSON
PYTHONPATH=src python3 -m adt bench \
  --tree config/tree.yaml \
  --suite benchmarks/analyze_v1.json \
  --executor local \
  --out records/runs/v0.1.1/analyze_v1-local.json

# 4. 跑多供应商 LLM 网关路由 A/B 基准并生成对比报告（零 API Key 离线确定性验证）
PYTHONPATH=src python3 -m adt bench-gateway --providers config/providers.yaml --suite benchmarks/gateway_routing_v1.json --strategy naive_cheapest --out records/runs/engine-0.2.4/gateway_v1-naive.json
PYTHONPATH=src python3 -m adt bench-gateway --providers config/providers.yaml --suite benchmarks/gateway_routing_v1.json --strategy gated_effective_cost --out records/runs/engine-0.2.4/gateway_v1-gated.json
PYTHONPATH=src python3 -m adt compare-gateway --run-a records/runs/engine-0.2.4/gateway_v1-naive.json --run-b records/runs/engine-0.2.4/gateway_v1-gated.json --out records/comparisons/gateway-naive-vs-gated-v024.md

# 4. 自动生成两版真实数据对比报告（未实测指标严格标 N/A）
PYTHONPATH=src python3 -m adt compare \
  --run-a records/runs/v0.1.0/analyze_v1-local.json \
  --run-b records/runs/v0.1.1/analyze_v1-local.json \
  --tree-a archive/v0.1.0/tree.yaml \
  --tree-b archive/v0.1.1/tree.yaml \
  --out records/comparisons/v0.1.0-vs-v0.1.1.md
# 5. 离线自我迭代闭环（自审 -> 小偏差自动单层迭代 / 大分歧暂停给出方向选项）
PYTHONPATH=src python3 -m adt reflect --run records/runs/v0.1.0/analyze_v1-local.json --config archive/v0.1.0/tree.yaml
PYTHONPATH=src python3 -m adt evolve --run records/runs/v0.1.0/analyze_v1-local.json --config archive/v0.1.0/tree.yaml --suite benchmarks/analyze_v1.json
PYTHONPATH=src python3 -m adt evolve --run records/runs/engine-0.2.4/gateway_v1-gated.json --baseline records/runs/engine-0.2.4/gateway_v1-naive.json --config config/providers.yaml --suite benchmarks/gateway_routing_v1.json
```

---

## 演进路线图 (Roadmap)

- [x] **v0.1 蓝图定型**：融合行为树原语、Archive 档案树、经验库、速度与可实现性工程方案
- [x] **v0.2 最小可跑闭环 (MVP) + 多供应商网关**：零依赖纯 Python 行为树引擎（`local`/`host`/`api`）+ 多语言/前端工具链 + LLM 硬门槛网关路由 + 4 套只读基准集
- [x] **v0.3 自我迭代自动化**：`Reflector` 自审分流（小偏差直推单层迭代 / 大分歧暂停给方向选项）+ `Experience Log` 经验库 + `Evolver` 退化护栏与 `adt reflect` / `adt evolve` CLI
- [x] **v0.4 代码工作主干与网关动态化**：补齐 `git_diff` / 安全 `run_tests` / `tests_pass_if_code_changed` 真闸门 + `build_fix_v1` 基准 + 网关滑动窗口遥测与质量熔断
- [x] **v0.5.0-rc1 候选版（宿主优先收口）**：`adt resume`/`sessions` 自动会话续跑 + `proposal_only` 仅给修改方案护栏 + 7 份 `prompts/*.md` 岗位说明书自动注入
- [ ] **v1.0.0 正式版**：经真实项目高频实战打磨、消化反馈并消除顽疾后正式封版
