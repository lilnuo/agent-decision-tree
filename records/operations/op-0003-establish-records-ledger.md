# 操作留底：`op-0003` — 建立 `records/` 操作留底与真实数据对比体系

- **时间**：2026-12-29 21:48 +08:00
- **关联 Commit**：*(见本次提交)*
- **操作类型**：工程治理 / 留底与对比规范落地

---

## 1. 改变了什么（客观记录）

- 新增专用留底目录 `records/`：
  - `records/LEDGER.md` — 登记所有操作与对比索引的总台账，明确「严禁硬编数据」铁律
  - `records/operations/op-0001-init-blueprint.md` — 补录 `bfec384` 真实留底
  - `records/operations/op-0002-bt-and-latency-upgrade.md` — 补录 `f7a8734` 真实留底
  - `records/operations/op-0003-establish-records-ledger.md` — 本次操作留底
  - `records/comparisons/op-0001-vs-op-0002.md` — 补录 `op-0001` 与 `op-0002` 的客观对比（静态指标来自真实命令输出，未实测运行时指标统一标注 `N/A`）
  - `records/runs/.gitkeep` — 预留后续基准运行原始 JSON 落盘目录
- 更新 `README.md` 与 `docs/architecture.md`，将 `records/` 留底目录与「无数据不硬编」规则纳入正式项目规范。

---

## 2. 提升了什么（可验证事实）

- **可追溯性**：从 0 条正式操作留底与 0 份历史对比报告，提升至完整覆盖既有全部 3 次操作（`op-0001`~`op-0003`）及首份两版对比报告。
- **数据诚信约束**：将「所有数值须溯源至 `records/runs/` 或可复现命令，无数据一律标 `N/A`」固化进总台账与架构规范。
- **运行时性能 / 质量指标**：`N/A（本次为留底治理建设，尚未有可执行引擎实测数据）`。

---

## 3. 降低了什么 / 付出的代价

- **维护成本微增**：后续每次操作需同步更新 `records/operations/`、`records/LEDGER.md` 及对应 `records/comparisons/`（在 v0.2 实现评测器后将尽可能脚本化自动生成，降低人工维护成本）。
- **运行时性能 / 质量退化**：`N/A（暂无实测数据）`。
