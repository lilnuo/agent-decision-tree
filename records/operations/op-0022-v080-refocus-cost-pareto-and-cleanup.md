# 操作留底 `op-0022`：`v0.8.0` 瘦身聚焦自进化决策树引擎 + 接入 `GatewayRouter` 与真实美元成本帕累托

- **日期时间**：2027-01-02
- **分支**：`feat/v0.8.0-refocus-self-evolving-engine`（基于 `origin/main` `4d4b722`；未合并支线 `feat/v0.7.2-pr-review-pros-cons` 原样保留未推送）
- **版本**：`0.7.0 -> 0.8.0`

## 变更动机

经仓库审计确认：项目此前存在定位发散（死旧版 `reflector.py`/`evolver.py` 共 1,004 行与 `auto_evolve.py` 并存且零复用；`pr_review.py` 未调用决策树或进化引擎）以及 `v0.7.0` `examples/issue_triage` 报告中 `Gen 3` 重模型 Token `-38.5%` 但总 Token 暴涨（`45,262 -> 114,004`, train `+205.4%`）的口径漏洞。按 Option A 决策执行瘦身救核。

## 具体变更

### 1. 移除冗余与跑题模块（7 个文件）
- `src/adt/evolution/reflector.py`（524 行）
- `src/adt/evolution/evolver.py`（480 行）
- `tests/test_evolution_v03.py`（219 行）
- `src/adt/pr_review.py`（516 行）
- `tests/test_v064_pr_review.py`（199 行）
- `.github/workflows/adt-pr-review.yml`（46 行）
- `examples/adt-pr-review.yml`（46 行）

同步清理 `src/adt/evolution/__init__.py` 导出并移除 `src/adt/__main__.py` 的 `reflect` / `evolve` / `review-pr` 子命令。

### 2. 接入 `GatewayRouter` 与真实美元成本帕累托（`src/adt/evolution/auto_evolve.py` + CLI）
- 新增 `parse_tier_prices`、`_extract_node_tiers`、`_compute_trace_cost_usd`：优先读取 `GatewayRouter` 产出的 `trace.estimated_cost_usd`，单端点模式下支持 `--tier-prices` 按 `prompt_tokens`/`completion_tokens`（或均值）换算 USD。
- `evaluate_genome_on_split()` 汇总 `total_cost_usd`、`cost_by_model` 与节点级 `cost_usd` 热点；`LLMMutator.propose()` 在 `train_summary` 中接收真实成本信号。
- `pareto_compare()` 升级为真实 USD 成本优先（有定价时：质量胜出需 `cost_ratio <= 2.6` 或 `1.55` 且 `tok_ratio <= 2.6`；效率胜出需 `cost_ratio <= 1.05` 且 `tok_ratio <= 1.50` 且成本或延迟降 `>= 12%`；无定价时保留 `tok_ratio <= 1.15` 护栏）。
- `render_evolution_report()` 增加 `Cost (USD)` 列。
- `run_evolution_loop()` 与 `adt evolve-loop` 新增 `--providers`、`--gateway-strategy`、`--tier-prices` 参数，支持共享 `GatewayRouter` 实例并发评估；`lineage.json` 新增 `providers_path` 与 `pricing_enabled`。

### 3. 文档诚实修订（严禁硬编）
- 更新 `src/adt/__init__.py`、`pyproject.toml` 至 `0.8.0`。
- 更新 `README.md` 与 `README_CN.md`：明确标注 `v0.7.0` `Gen 3` 总 Token 暴涨审计注记（保留原始 JSON 不改写、不虚构新 `live_api` 数字），将仓库审计 / MCP / `memory` 降为可选扩展说明，单测计数同步为 `83`。

## 实测验证结果

- **代码瘦身（`git diff --stat origin/main`，未计新增单测文件）**：`14 files changed, 350 insertions(+), 2239 deletions(-)`（净减 **1,889 行**）。
- **单元测试（`tests/test_v080_cost_pareto_and_gateway_evolve.py` + 全量）**：`Ran 83 tests in 10.941s — OK`。
- **5 套 CI 确定性回归门禁（`local`）**：
  - `benchmarks/analyze_v1.json`：`route_accuracy = 1.0`, `gatekeeper_pass_rate = 1.0`
  - `benchmarks/polyglot_v1.json`：`route_accuracy = 1.0`, `gatekeeper_pass_rate = 1.0`
  - `benchmarks/web_v1.json`：`route_accuracy = 1.0`, `gatekeeper_pass_rate = 1.0`
  - `benchmarks/build_fix_v1.json`：`route_accuracy = 1.0`, `gatekeeper_pass_rate = 1.0`
  - `benchmarks/gateway_routing_v1.json`：`expected_provider_accuracy = 1.0`, `hard_gate_compliance_rate = 1.0`, `failover_recovery_rate = 1.0`
- **新增真实 `live_api` 实测数据**：`N/A（暂无实测数据，当前环境未配置 ADT_API_KEY）`。
