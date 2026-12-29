# agent-decision-tree

一个面向 **代码工作、项目分析与深度学习** 的 **可自我迭代决策树多智能体框架**。

> 核心理念：用一棵显式、可配置的决策树分管多个单一职责的专职智能体；并引入 **自我迭代（RSI）+ 差异对比（Diff & Compare）** 闭环，让决策树和智能体在每次进化后**清晰说出改了什么、为什么改，并用同题对比验证到底变强了还是变弱了**。

---

## 为什么做这个项目？

1. **解决“全能单 Agent”的混乱**：写代码、分析陌生仓库、学原理是三种完全不同的认知模式。拆成专职智能体，每个边界清晰、Prompt 精简、好调优。
2. **决策树可控、可观测**：每一步为什么走到这个 Agent、带了什么上下文，全部显式记录，不像自由对话式 Multi-Agent 那样容易跑偏或死循环。
3. **可自我迭代，且拒绝“盲目改版”**：系统能基于历史运行轨迹自我提出优化方案（改路由、改节点、改 Prompt），但**必须产出结构化 Diff + 前后同题对比报告**，有效才晋级，退化就回滚。

---

## 核心架构速览（五层设计）

```text
用户输入（代码需求 / 仓库路径 / 报错 / 学习主题）
        │
        ▼
[L1] 根路由节点 (Root Router)
   ├── 主干 A：代码工作 (Build & Fix)     -> Architect / Coder / Debugger / Reviewer
   ├── 主干 B：项目分析 (Project Analysis) -> Repo Mapper / Code Reader / Auditor
   └── 主干 C：深度学习 (Learning)         -> Tutor / Coach / Note-Taker
        │
        ▼
[L3] 汇聚与质量闸门 (Aggregator & Gatekeeper)
   └── 校验不通过则带原因打回重试（设上限防死循环）
        │
        ▼
[L4] 状态、轨迹与记忆层 (TaskState / Trace / Memory)
        │
        ▼
[L5] 自我迭代与版本对比引擎 (Evolution & Diff Engine)  ◄── 核心特色
   1. 复盘轨迹 (Reflector)  -> 找瓶颈（误路由、重试多、质量低）
   2. 生成变异 (Evolver)    -> 提出最小原子改动 + 输出「差异说明」
   3. 同题对比 (Comparator) -> 新旧版本跑同一组基准任务，输出对比表
   4. 晋级/回滚 (Gate)      -> 指标提升则升级版本，否则回滚
```

详细设计见：[docs/architecture.md](docs/architecture.md)

---

## 仓库结构

```text
agent-decision-tree/
├── README.md                        # 项目定位、核心思路与路线图
├── docs/
│   ├── architecture.md              # 五层架构、数据契约与自我迭代对比机制
│   └── evolution/
│       └── v0.1-template.md         # 每次自我迭代的「差异说明 & 前后对比」报告模板
├── config/
│   └── tree.yaml                    # 声明式决策树配置 (v0.1)
└── src/                             # （规划中）调度引擎、专职智能体、工具与对比评测器
```

---

## 演进路线图 (Roadmap)

- [x] **v0.1 立项与蓝图**：确立五层架构、声明式 `tree.yaml`、自我迭代与对比报告规范
- [ ] **v0.2 最小可执行引擎 (MVP)**：实现 `tree.yaml` 解析调度器 + 先跑通「项目分析」主干 + Trace 日志记录
- [ ] **v0.3 自我迭代与对比闭环**：实现 Reflector + Evolver + Comparator，支持自动产出 `vN` vs `vN+1` 差异与实测对比报告
- [ ] **v0.4 三主干贯通与记忆沉淀**：补齐「代码工作」与「深度学习」主干 + 长期项目画像与学习笔记归档
