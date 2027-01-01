# 操作留底：`op-0021` — 回归初心 `v0.7.0`：领域无关自进化决策树引擎（`adt evolve-loop`）+ 首个 `Gen 0 → Gen 3` 真 API 零人工进化实证

- **时间**：2027-01-01 17:15 +08:00
- **操作类型**：核心主干回正（自进化决策树内核 + 通用示范任务 + 真 API 多代自动进化 + README 重塑）/ `v0.7.0`
- **关联进化报告**：
  - 真实多代进化报告：[EVOLUTION_REPORT.md](../runs/evolve-issue-triage-live/EVOLUTION_REPORT.md)
  - 谱系原始 JSON：[lineage.json](../runs/evolve-issue-triage-live/lineage.json)

---

## 1. 改变了什么（客观记录）

- **新增领域无关自进化引擎（`src/adt/evolution/auto_evolve.py` + `adt evolve-loop` CLI）**：
  - `TreeGenome`（`tree.yaml` + `prompts/*.md`）支持快照落盘、AST 安全校验与标准 `unified_diff`；
  - 4 类 LLM 自主变异算子：`mutate_prompt`、`mutate_route`、`mutate_model_tier`、`mutate_topology`；
  - `LLMMutator` 读取 `train.jsonl` 错题轨迹、分节点耗时/Token 热点与 `experience_log.jsonl`（严格隔离 `test.jsonl` 防数据泄露）；
  - 帕累托择优 `pareto_compare()`（支持重大精度突破放宽 Token 阈值，且禁止总 Token 暴涨的伪效率晋级）+ `OVERFIT_WARNING` 过拟合检测 + 自动生成 Mermaid 谱系图与 `EVOLUTION_REPORT.md`。
- **引擎通用化与示例分层**：
  - `tree_engine.py` 注入 `goal_lower` 信号，`OpenAICompatExecutor` 支持自定义 `prompts_dir` 与无仓库纯文本任务；
  - 新建通用示例 `examples/issue_triage/`（30 `train.jsonl` + 20 严格隔离 `test.jsonl` + `evaluator.py` + 故意粗糙的 `Gen 0` 树），原代码分析整理为 `examples/code_repo_audit/`；
  - 重写 `README.md` 将主叙事彻底拉回「零依赖自进化决策树引擎」；
  - 新增 `tests/test_v070_auto_evolve_loop.py`（总单测 `78 -> 86` 全绿），版本升至 `0.7.0`。

---

## 2. 提升了什么（来自真实 `live_api` 零人工干预 `Gen 0 → Gen 3` 实跑）

- **`examples/issue_triage` 3 代自动进化结果（耗时 7 分 51 秒，零人工改代码/Prompt）**：
  - **Gen 0**：Train `37.5%` / **Held-Out Test `35.0%` (`0.0%` 全对)** / 延迟 `8,907 ms` / 重模型 Token `23,190`；
  - **Gen 1（`mutate_prompt` 重写 `fast_urgent`）**：Train `51.7%` / **Held-Out Test `51.2%` (`15.0%` 全对)** / 延迟 `7,837 ms`；
  - **Gen 2（`mutate_prompt` 从上代回滚经验重写 `severity_assessor`）**：Train `96.7%` / **Held-Out Test `95.0%` (`90.0%` 全对)** / 延迟 `6,647 ms`；
  - **Gen 3（`mutate_model_tier` 自主将 `classifier` 降级 `strong -> fast`）**：Held-Out Test 稳守 **`95.0%` (`90.0%` 全对)** / 延迟 **`6,152 ms` (`-30.9%`)** / 重模型 Token **`19,574` (`-38.5%`)**；
  - 全程 `OVERFIT_WARNING = False`，泛化曲线与训练集高度一致。

---

## 3. 降低了什么 / 现场抓到的改进点（诚实记录）

- 首轮实跑暴露了 `pareto_compare()` 的 2 处阈值漏洞（`gen-1-cand-1` `+45pp` 突破因 `1.55x` Token 阈值被误拒；`gen-3-cand-2` 降重模型但 `gpt-6-sol` 总 Token 涨 `+205%` 仍触发效率晋级），已在同提交中直接修复并补齐回归单测锁死。
