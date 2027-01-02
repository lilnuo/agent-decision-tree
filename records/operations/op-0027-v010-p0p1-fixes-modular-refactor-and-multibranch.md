# `op-0027` — `v0.10.0`: P0+P1 加固、自进化引擎模块化拆分、异常收紧与 100 题多分支基准

- **日期**：2027-01-02
- **分支**：`feat/v0.10.0-p0-p1-and-refactor`（Phase A commit: `a7d10bf`；Phase B: 本次提交，暂留本地未推送）
- **版本**：`0.9.0 -> 0.10.0`
- **API 花费**：`$0.00`（纯本地工程加固与离线校验，未跑 `live_api`）

## 背景与目标

`v0.9.0` 合入后对代码做了通盘审计，拆出两阶段收口：
1. **Phase A (P0+P1, `a7d10bf`)**：补齐 AST 安全、升档契约/草稿透传、缓存命中 USD 精确计费与帕累托前沿激活闭环；
2. **Phase B (P2)**：拆分 `1,920` 行的单体 `auto_evolve.py`，收紧非隔离边界的宽泛 `except Exception`，并新增 `50 train / 50 held-out` 的真多分支客服路由基准解决 `issue_triage` `N=20` 方差过大的短板。

## 关键变更

### Phase A（P0+P1，`a7d10bf`）
- `src/adt/utils/expr.py`：拦截 `ast.Attribute` 下所有 `_` 开头的私有/双下划线属性访问。
- `src/adt/executors/openai_compat.py` + `src/adt/engine/tree_engine.py`：声明 `escalate_to_tier` 时自动向 system prompt 注入 `"confidence"` / `"needs_escalation"` JSON 契约；升档重试透传 `__escalation_draft__` 并在 `finally:` 清理内部黑板键。
- `src/adt/evolution/auto_evolve.py` + `src/adt/__main__.py`：`parse_tier_prices` / `_compute_trace_cost_usd` 支持 `[input_per_1m, output_per_1m, cached_read_per_1m]` 3 元组计费（向后兼容 2 元组，`cached_tokens` 钳位至 `[0, prompt_tokens]`）。
- 激活 `pareto_frontier` 闭环：向 `LLMMutator.propose()` 传 `pareto_inspirations`、维护 `frontier_genomes`、`stalled_gens >= 1` 时切换备选前沿亲本并记录 `frontier_parent_switches`。
- 新增 `tests/test_v010_p0_p1_fixes.py`（4 项单测）。

### Phase B（P2，本次提交）
1. **模块化拆分 `src/adt/evolution/`（`auto_evolve.py`: `1,920 -> 65` 行兼容门面）**：
   - `genome.py`（481 行）：`TreeGenome`、`validate_genome`、YAML/Prompt 变异算子、`load_jsonl`、`load_evaluator_fn`、`_extract_node_tiers`。
   - `pareto.py`（417 行）：`parse_tier_prices`、`_compute_trace_cost_usd`、`pareto_compare`、Minibatch 快筛、`try_lineage_merge`、`update_pareto_frontier`。
   - `mutator.py`（138 行）：`LLMMutator`。
   - `report.py`（140 行）：`_sanitize_mermaid_id`、`render_evolution_report`（Section 5 新增 `Active Pareto Frontier: entries=... · parent_switches=...`）。
   - `runner.py`（790 行）：`evaluate_genome_on_split`、`run_evolution_loop`。
   - **顺带修掉 Phase A 潜伏兼容 Bug**：`runner.py` 使用 `inspect.signature(mutator.propose)` 检测是否接受 `pareto_inspirations` / `**kwargs`，修复 `test_v070` 等旧签名自定义 `mutator_override` 在 `gen-0` 留存前沿时触发 `TypeError` 的偶发故障。
2. **收紧非必要宽泛 `except Exception`**：
   - `utils/paths.py`：`import certifi` 收紧为 `(ImportError, OSError)`。
   - `engine/tree_engine.py`：`_route_async` 移除冗余 `(asyncio.TimeoutError, Exception)`，收紧为 `(asyncio.TimeoutError, RuntimeError, ValueError, KeyError, TypeError, OSError)`；`_emit_checkpoint` 保留非致命隔离并补 `# noqa: BLE001`。
   - `engine/memory.py`：清理临时文件后原样 `raise`，补 `# noqa: BLE001`。
   - `genome.py`：`validate_genome._check_expr` 收紧为 `(SyntaxError, ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError)`；`load_yaml_text` 处因可选 PyYAML `YAMLError` 非 `ValueError` 子类，保留并显式标注 `# noqa: BLE001`。
   - `pareto.py`（`try_lineage_merge`）与 `runner.py`（`apply_genome_mutation` 调用）：收紧为 `(ValueError, KeyError, TypeError)`。
3. **新增 100 题多分支基准 `examples/support_router_multibranch/`**：
   - `tree.yaml` + 7 份 `prompts/*.md`：`1` 条快路径（`fast_faq_responder`）+ `3` 条异构序列分支（`security_incident_pipeline`、`billing_refund_pipeline`、`technical_support_pipeline`），并在 `incident_classifier` 与 `tech_triager` 上启用 `escalate_to_tier: "strong"`。
   - `train.jsonl`（50 题）+ `test.jsonl`（50 题）：零 ID/目标重合，双切分均均衡分布（`12 faq / 13 security / 13 billing / 12 technical`），包含 `reset`+泄露令牌、`invoice`+重复扣款与假 `URGENT` UI 微调等对抗样本。
   - `evaluator.py`：5 字段（`route_domain` / `priority` / `action` / `owner_team` / `requires_human_approval`）确定性严格布尔评分。
   - **真 API 基准状态**：**`N/A`**（尚未执行，严禁虚构分数）。
4. **新增单测 `tests/test_v010_p2_refactor_and_multibranch.py`**（5 项单测：模块化门面同一性、异常收紧行为、前沿切亲后 Mermaid 渲染、100 题数据集/规则/全路由可达性验证、Mock 进化修复 `fast_rules` 陷阱）。

## 实测验证结果

- **全量单元测试**：`PYTHONPATH=src python3 -m unittest discover -s tests`（`set -o pipefail`）
  - **`Ran 105 tests in 12.394s — OK`**
- **5 套 CI 确定性回归门禁（`local`）**：
  - `analyze_v1`（6 题）：`route_accuracy=1.0`, `gatekeeper_pass_rate=1.0`, `avg_latency_ms=45.664`
  - `polyglot_v1`（2 题）：`route_accuracy=1.0`, `gatekeeper_pass_rate=1.0`, `avg_latency_ms=80.709`
  - `web_v1`（1 题）：`route_accuracy=1.0`, `gatekeeper_pass_rate=1.0`, `avg_latency_ms=50.334`
  - `build_fix_v1`（4 题）：`route_accuracy=1.0`, `gatekeeper_pass_rate=1.0`, `test_gate_accuracy=1.0`, `avg_latency_ms=422.815`
  - `gateway_routing_v1`（10 题）：`expected_provider_accuracy=1.0`, `hard_gate_compliance_rate=1.0`, `failover_recovery_rate=1.0`, `circuit_skip_accuracy=1.0`, `trace_auditability_rate=1.0`
- **密钥检查**：`git ls-files .env` 返回空（未跟踪）。
- **`examples/support_router_multibranch/` `live_api`**：`N/A`（未运行）。
