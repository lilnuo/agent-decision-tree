# 操作留底：`op-0002` — 融入行为树原语、Archive 档案与速度/可行性设计

- **时间**：2026-12-29 21:39:53 +08:00
- **关联 Commit**：`f7a8734`
- **操作类型**：架构蓝图与配置协议升级（调研开源项目后吸收改进）
- **版本标记**：`v0.1.0-draft2`（对比基线：`op-0001` / `v0.1.0-draft1`）

---

## 1. 改变了什么（客观记录）

修改 4 个文件（`git show --stat f7a8734`：4 files changed, 300 insertions(+), 175 deletions(-)）：
- `README.md`（68 行 → 74 行）：补充差异化定位、快慢路径架构图与 v0.2 MVP 收敛目标
- `docs/architecture.md`（111 行 → 131 行）：
  - 新增开源借鉴对照表（Agentic-Behavior-Trees / ReAcTree、DGM、AFlow / ADAS、EvoAgentX、OpenEvolve）
  - 引入行为树控制原语（`sequence` / `parallel` / `fallback` / `decorator` + `Blackboard`）
  - 新增第 4 节「调用链速度设计」与第 5 节「可实现性评估与 MVP 策略」
- `config/tree.yaml`（86 行 → 169 行）：
  - 新增 `fast_rules`（2 条规则快筛）与 `fast_paths`（2 条单跳快路径）
  - 新增 `model_tiers`（`fast` / `balanced` / `strong`）、`enable_repo_cache`、`max_latency_regression_pct`
  - 引入 `parallel`（2 处）、`fallback`（1 处）、`tool_only`（1 个零 LLM 节点 `dep_scanner`）与精简降级节点 `code_reader_lite`
  - 显式声明 `single_layer_per_iteration: true`、`editable_targets` 与 `readonly_paths`
- `docs/evolution/v0.1-template.md`（56 行 → 72 行）：增加控制变量确认栏、速度与成本门禁对比表、Archive/经验库结论项

---

## 2. 提升了什么（仅列客观可核查项）

- **配置表达能力（结构可核查）**：
  - 支持的节点控制类型从 2 种（`router` + `agent`）扩展至 6 种（`router` / `sequence` / `parallel` / `fallback` / `tool_only` / `agent`）；
  - 显式内置了 2 条单跳快路径与 2 处并行扇出定义，以及 1 个零 LLM 依赖的纯工具节点。
- **进化护栏完整度（结构可核查）**：补充了控制变量层级约束、只读评测路径隔离、延迟退化红线（20%）三项硬配置。
- **实际运行速度 / 准确率 / Token 提升**：`N/A（尚未实现可执行引擎与基准集，暂无实测运行数据，不可预估或编造）`。

---

## 3. 降低了什么 / 付出的代价（客观记录）

- **配置复杂度增加**：`config/tree.yaml` 从 86 行增至 169 行（+83 行，+96.5%），后续调度引擎需要额外实现 `parallel`、`fallback`、`tool_only` 与 `fast_rules` 解析逻辑。
- **实际运行性能 / 质量退化**：`N/A（暂无实测运行数据）`。

---

## 4. 关联两版对比

详见：[op-0001 vs op-0002 数据对比报告](../comparisons/op-0001-vs-op-0002.md)
