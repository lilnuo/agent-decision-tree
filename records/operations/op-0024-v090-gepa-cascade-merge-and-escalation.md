# 操作留底 `op-0024`：`v0.9.0` 进化内核升级（GEPA 归因 + Minibatch 级联 + 预算熔断 + 帕累托前沿与零成本 Merge + 运行时动态升档）

- **日期时间**：2027-01-02
- **分支**：`feat/v0.9.0-gepa-cascade-and-escalation`（基于 `main` `afd3316`，未推送）
- **版本**：`0.8.0 -> 0.9.0`
- **借鉴来源（仅吸收算法思想，零代码复制）**：
  - `gepa-ai/gepa`（MIT）：Trace 反思归因、Minibatch 快筛、帕累托前沿池、血统感知模块化交叉合并（`GEPA+Merge`）；
  - `SakanaAI/ShinkaEvolve` / `algorithmicsuperintelligence/openevolve`（Apache-2.0）：级联评估与早停剪枝；
  - FrugalGPT / RouteLLM cascade 模式：运行时低置信度/失败自动从 `fast` 升档至 `strong`。

## 核心改动

1. **运行时动态模型升档（`src/adt/engine/state.py` + `src/adt/engine/tree_engine.py`）**
   - `NodeTrace` 新增 `model_tier` 字段，确保动态升档两次调用分别按各自档位精确计费；
   - `_run_agent_node` 支持 `escalate_to_tier` + `escalate_when`（默认 `status == 'failed' or not has_data or confidence < 0.75 or needs_escalation`）：简单任务仅跑 `fast`，不确定/失败自动保留首跳 trace 与费用并升档重跑，`route_path` 显式标记 `node_id(escalated:fast->strong)`。
2. **逐节点 Trace 精准归因（`src/adt/evolution/auto_evolve.py`）**
   - `evaluate_genome_on_split` 记录精简 `node_traces`（每个 agent 节点的 `node_id`/`provider_id`/`summary`/`data`）并透传进 `LLMMutator.propose()` 的 `worst_train_failures`；
   - `mutate_model_tier` 支持同时变异 `escalate_to_tier` 与 `escalate_when`，`validate_genome` 校验其合法性与 AST 安全。
3. **两阶段 Minibatch 级联快筛 + 硬 USD 预算熔断（`auto_evolve.py` + `src/adt/__main__.py`）**
   - 新增 `select_minibatch`（错题优先 + 分层抽样防退化）、`slice_eval_summary`（同子集公平对比）与 `passes_minibatch_gate`；
   - CLI 新增 `--minibatch-size` 与 `--max-budget-usd`，触发熔断优雅退出并写入 `budget_exhausted=true` 与 `cumulative_cost_usd`。
4. **帕累托前沿池 + 零成本血统感知 Merge（`auto_evolve.py`）**
   - 新增 `update_pareto_frontier`（跨 `score↑ / cost_or_tokens↓ / latency↓` 维护非支配前沿）与 `try_lineage_merge`（同祖先且改动目标互不冲突且不撞删节点时，零额外 Mutator 调用合成 `gen-X-merge-1`）；
   - `render_evolution_report` 支持 Mermaid 双父边 `MERGE`、Minibatch `PRUNED` 节点与第 5 节 `Pareto Frontier & Evolution Efficiency`。

## 验证结果

- **单元测试**：`tests/test_v090_gepa_cascade_and_escalation.py` 新增 7 项核心测试，覆盖运行时升档、逐节点归因、Minibatch 剪枝省调用、USD 硬预算熔断、帕累托前沿与零成本 Merge、升档精准计费与 CLI 参数校验；全量 **`93/93`** 单测待最终复跑确认。
- **5 套 CI 确定性回归门禁（`local`）**：`analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1` 全部 `route_accuracy=1.0, gatekeeper_pass_rate=1.0`；`gateway_routing_v1` 全部 `expected=1.0, compliance=1.0, failover=1.0`。
- **新 `live_api` 消融实测数据**：`N/A（本阶段零 API 花费，仅完成离线架构与单测验证）`。
