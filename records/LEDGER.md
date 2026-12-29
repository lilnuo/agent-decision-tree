# 操作留底与版本对比总台账（Operation & Evolution Ledger）

> **项目留底铁律（No-Fabrication Rule）**：
> 1. **逢改必留底**：每一次架构调整、配置迭代、代码改动或基准实测，必须在 `records/operations/` 新增一条操作记录，并登记到本总台账。
> 2. **两版必对比**：任意两个版本（或相邻关键迭代）之间，必须在 `records/comparisons/` 产出结构化对比文档，明确写清：**改变了什么 / 提升了什么 / 降低了什么**。
> 3. **数据必溯源，严禁硬编**：所有性能与质量数值必须来自 `records/runs/` 下的真实运行 JSON 或可复现命令（如 `git diff --stat`、单测输出）。**尚未实测或暂无数据的维度一律如实标注 `N/A（暂无实测数据）`，严禁估算、虚构或编造数字。**

---

## 目录规范

```text
records/
├── LEDGER.md                 # 本总台账（按操作编号递增）
├── operations/               # 单次操作留底：op-XXXX-<slug>.md
├── comparisons/              # 两版对比报告：<verA>-vs-<verB>.md
└── runs/                     # 原始实测数据（JSON，后续每次基准运行自动落盘）
```

---

## 操作总台账

| 操作编号 | 日期时间 | 关联 Commit | 改动范围 / 层级 | 核心变更摘要 | 实测运行数据状态 | 详细留底 / 对比 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `op-0001` | 2026-12-29 09:09 | `bfec384` | 文档 & 配置 (`v0.1.0-draft1`) | 初始化五层架构蓝图、初版 `tree.yaml` 与对比模板 | `N/A`（纯蓝图阶段） | [op-0001](operations/op-0001-init-blueprint.md) |
| `op-0002` | 2026-12-29 21:39 | `f7a8734` | 文档 & 配置 (`v0.1.0-draft2`) | 融入行为树原语、Archive/经验库、快慢路径与可行性设计 | `N/A`（纯蓝图阶段） | [op-0002](operations/op-0002-bt-and-latency-upgrade.md) · [对比 op-0001 vs op-0002](comparisons/op-0001-vs-op-0002.md) |
| `op-0003` | 2026-12-29 21:48 | *(本次提交)* | 治理与留底体系 | 建立 `records/` 留底台账、补录历史留底与对比、写入“严禁硬编”铁律 | `N/A`（治理规范建设） | [op-0003](operations/op-0003-establish-records-ledger.md) |
