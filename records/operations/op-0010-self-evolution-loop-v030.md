# 操作留底：`op-0010` — 落地 `v0.3.0` 离线自我迭代闭环（Reflector + Experience Log + Evolver + 双轨分流）

- **时间**：2026-12-30 10:45 +08:00
- **操作类型**：进化层（L5）核心闭环落地 / CLI 扩展（`reflect` & `evolve`） / 端到端实证演练
- **关联对比与实验产物**：
  - 全自动单层迭代实验（重现 `v0.1.0` 路由修复）：[archive/experiments/exp-0001/comparison.md](../../archive/experiments/exp-0001/comparison.md)
  - 经验库持久化日志：[archive/experience_log.jsonl](../../archive/experience_log.jsonl)
  - 主引擎回归对比：[engine-0.2.4-vs-0.3.0-analyze.md](../comparisons/engine-0.2.4-vs-0.3.0-analyze.md)

---

## 1. 改变了什么（客观记录）

- **经验库 (`src/adt/evolution/experience.py`)**：
  - 实现只追加（append-only）JSONL 经验库 `ExperienceLog`（默认落盘 `archive/experience_log.jsonl`），持久化每次进化尝试的 `mutation_layer`、`mutation_key`、`decision`、`metrics_delta` 与 `lesson`，并通过 `has_rolled_back()` 防止重复踩已回滚的失败变异。
- **自审诊断官 (`src/adt/evolution/reflector.py`)**：
  - 实现 `reflect_on_run()`，自动识别行为树运行与 LLM 网关运行两类 JSON 轨迹，按严重度与分歧程度给出三态路由：
    1. `no_change_needed`：全部已声明硬指标 100% 且无退化；
    2. `auto_iterate`：定位到单一、明确、低风险的配置层缺陷且未曾回滚，直接推进单层控制变量实验；
    3. `need_user_direction`：存在显著多目标权衡（如成本 vs 合规/延迟）、跨层问题或触及 `engine_code` 代码边界（严守 Config-First，不瞎改 YAML 掩盖引擎 Bug），暂停自动修改并输出结构化方向选项单。
- **受控进化器 (`src/adt/evolution/evolver.py`)**：
  - 实现保留注释的单层 YAML 精准变异（`apply_single_layer_mutation`）+ 零依赖语法校验 + 隔离实验目录（`archive/experiments/exp-XXXX/`）+ 只读基准跑分 + 无硬编对比报告 + 退化门禁（质量退化或无收益且延迟退化超阈值自动 `auto_rollback`；默认不覆盖线上配置，需显式 `--apply`）。
- **CLI 与单测**：
  - `src/adt/__main__.py` 新增 `adt reflect` 与 `adt evolve`（含 `--choose <option_id>` 与 `--apply`）；
  - 新增 6 个进化闭环单测 `tests/test_evolution_v03.py`（总单测 `17 -> 23`，全部通过）；
  - 引擎版本号升至 `0.3.0`。

---

## 2. 提升了什么（全部来自真实运行结果）

- **真实端到端全自动迭代验证（`exp-0001`，历史 `v0.1.0` 缺陷自动复现与修复）**：
  - `adt evolve` 自动审查 `records/runs/v0.1.0/analyze_v1-local.json`，精准定位 `BT-ROUTE-01`（`bench-04` 被 `fast_path_debug` 误劫持），自动走 `auto_iterate` 生成仅改 1 行的候选配置 `0.1.0-exp-0001` 并完成对比：
    - **路由准确率**：`83.3%` -> **`100.0%`**（**+16.7 pp**）
    - **P95 延迟**：`48.117 ms` -> **`44.577 ms`**（**-7.4%**）
    - **缓存命中次数**：`2` -> **`6`**（**+4**）
    - **门禁判定**：**`promote_candidate`**，经验自动入账 `archive/experience_log.jsonl`。
- **真实大分歧暂停与方向选择验证（`gateway_v1-gated` vs `gateway_v1-naive`）**：
  - `adt evolve` 自动识别 `GW-PARETO-01` 成本/合规多目标大分歧，干净暂停在 `status = "paused_for_direction"`，零擅自改动，输出 3 条带收益/代价/风险与推荐标记的选项（`opt_keep_balanced_policy` / `opt_cost_first_tiebreak` / `opt_latency_first_interactive`）。
- **四套基准全量回归（`engine-0.3.0`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`gateway_routing_v1` 全部质量与合规指标保持 **`100.0%`**，零回归。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **`exp-0001` 纠偏延迟代价**：`bench-04` 纠偏后不再误走 1 跳短路，平均延迟 `28.709 ms -> 30.601 ms`（`+6.6%`，在 `20%` 延迟护栏内）。
- **既有 `polyglot_v1` 单机毫秒波动**：平均延迟 `35.493 ms -> 41.757 ms`（仅 2 道题的本地磁盘抖动，质量全 100%）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 仍为 `N/A`（尚未接入真实付费 API Key 跑公网基准）。
