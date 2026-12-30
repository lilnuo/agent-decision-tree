# 操作留底：`op-0009` — 落地多供应商 LLM 网关路由层与 A/B 对比（`engine-0.2.3 -> 0.2.4`）

- **时间**：2026-12-30 10:15 +08:00
- **操作类型**：执行层扩展（LLM Gateway Routing 子层） / 轨迹与成本账本升级 / 只读路由基准与 A/B 对比
- **触发来源**：2026-12-30 AI 日报工程观察（OpenRouter 百度 DeepSeek V4.1 Flash 限时 1 折高 P90/无量化标识、Kimi K3.2 Flash 低缓存读单价与 max 档 38s TTFT、PrimaLabs/Tenstorrent 突发涨价）
- **关联对比报告**：
  - 网关策略 A/B 对比：[gateway-naive-vs-gated-v024.md](../comparisons/gateway-naive-vs-gated-v024.md)
  - 主引擎回归对比：[engine-0.2.3-vs-0.2.4-analyze.md](../comparisons/engine-0.2.3-vs-0.2.4-analyze.md)

---

## 1. 改变了什么（客观记录）

- **配置层 (`config/providers.yaml`)**：
  - 新增多供应商画像配置（含输入价、缓存读单价、输出价、P50/P90 延迟、TTFT、量化精度标识、区域、上下文窗口、JSON 模式支持）与 4 套分场景策略（`interactive_fast` / `interactive_balanced` / `interactive_strong` / `batch_offline`）及熔断器参数。
- **网关路由模块 (`src/adt/gateway/router.py`, `src/adt/gateway/__init__.py`)**：
  - 实现纯确定性、零外部依赖的 `GatewayRouter` 与 `CircuitBreaker`：
    1. **硬门槛闸门（Hard Gates）**：按熔断状态、P90 延迟、TTFT、量化透明度与白名单、区域透明度、JSON 支持、最小上下文窗口过滤，记录每个淘汰候选的具体理由；
    2. **缓存敏感有效成本排序（Effective Cost）**：按 $C_{\text{eff}} = (T_{\text{in}}(1-r)P_{\text{in}} + T_{\text{in}}rP_{\text{cache}} + T_{\text{out}}P_{\text{out}})/10^6$ 排序，支持多轮会话前缀缓存粘性（`sticky_provider_id`，跨供应商切流自动按冷缓存计价）与同价区 P90 延迟破平局；
    3. **有序 Failover 与熔断**：节点内顺延尝试合格回退链，连续故障自动触发熔断冷却，每步落盘 `GatewayDecisionTrace`；
    4. 同时保留 `naive_cheapest` 策略用于公平 A/B 基线对照。
- **引擎与执行器集成 (`src/adt/executors/base.py`, `openai_compat.py`, `state.py`, `tree_engine.py`, `__main__.py`)**：
  - `ExecutorResult` / `NodeTrace` / `TaskState` 新增可选 `provider_id`、`prompt_tokens`、`cached_tokens`、`completion_tokens`、`estimated_cost_usd`、`gateway_trace` 与 `total_estimated_cost_usd`（未产生实测数据时保持 `None`，绝不硬编）；
  - `OpenAICompatExecutor` 支持 `--providers config/providers.yaml` 启用网关路由与节点内 Failover，兼容 OpenAI (`prompt_tokens_details.cached_tokens`) 与 DeepSeek/Moonshot (`prompt_cache_hit_tokens`) 缓存字段，并保留无配置时的旧单点兼容模式；
  - CLI 新增 `bench-gateway` 与 `compare-gateway` 子命令。
- **基准与测试**：
  - 新增只读基准 `benchmarks/gateway_routing_v1.json`（10 道基于 2026-12-30 日报行情与故障场景的确定性考题）、评测与对比器 `src/adt/evolution/gateway_benchmark.py`；
  - 新增 6 个网关单测 `tests/test_gateway_router.py`（总单测 `11 -> 17`，全部通过）。

---

## 2. 提升了什么（全部来自真实跑分 JSON）

- **`benchmarks/gateway_routing_v1.json`（`naive_cheapest` vs `gated_effective_cost`）**：
  - **最优供应商命中率**：`10.0%` -> **`100.0%`**（**+90.0 pp**）
  - **硬门槛合规率（P90/TTFT/量化/机房/熔断）**：`25.0%` -> **`100.0%`**（**+75.0 pp**）
  - **可恢复请求成功率**：`77.8%` -> **`100.0%`**（**+22.2 pp**）
  - **主节点故障 Failover 恢复率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **熔断后零浪费直跳率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **本地路由器 CPU 决策开销**：`0.0395 ms`（<0.05 ms，对在线链路几乎零负担）
  - **同合规条件下高缓存命中省钱验证（`gw-02`，85% 缓存命中）**：旧方案选标称输入价低 3.75 倍的平价节点花费 `\$0.008600`，新方案识别低缓存读单价后选 `kimi_k32_flash_medium` 仅花 **`\$0.007410`（实省 13.8%）**。
- **既有行为树基准回归（`engine-0.2.4`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1` 全部质量指标保持 **`100.0%`**，零回归。

---

## 3. 降低了什么 / 成本代价与暂无数据项（严禁硬编）

- **单次成功请求平均有效成本（全 10 题均值）**：`\$0.001719` -> `\$0.004660`（`+171.1%`）
  - **真实原因**：旧方案把 6 道题全塞进了违背量化/上下文硬门槛的 `int4` 廉价陷阱节点（硬门槛合规率仅 `25.0%`），并在 2 道故障题直接失败（不计入成功成本）；新方案拒绝违规低比特节点并兜底救活故障请求，多付的是**合规精度与高可用性成本**。
- **全集所选节点平均 P90 / 尾延迟**：`850.000 ms` -> `1371.000 ms`（P90 `900.000 ms` -> `3629.000 ms`）
  - **真实原因**：`gw-03` 为 `batch_offline` 离线批处理场景，策略明确放宽 P90 门槛以吃下百度 OpenRouter 90% 折扣（`3629 ms` 拉高了全集统计）；所有 `interactive_*` 交互场景的所选节点 P90 均严格控制在 **`<= 1450 ms`**。
- **未实测项（严禁硬编）**：`公网真实 API P90 延迟`、`公网真实语义输出质量` 均为 `N/A`（本次为离线确定性基准仿真，尚未接入真实付费 API Key 跑公网压测）。
