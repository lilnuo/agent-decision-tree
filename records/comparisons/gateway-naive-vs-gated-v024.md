# LLM 网关路由策略对比：`naive_cheapest` vs `gated_effective_cost`

> 本报告由 `src/adt/evolution/gateway_benchmark.py` 直接读取原始运行 JSON 自动生成；未进行公网实测的指标严格标为 `N/A`，绝不硬编。

- **旧方案（Baseline）**：`naive_cheapest`（只看最低标称输入价、无硬门槛、无缓存有效成本、无 Failover/熔断） · `records/runs/engine-0.2.4/gateway_v1-naive.json`
- **新方案（Candidate）**：`gated_effective_cost`（先过硬门槛 -> 再算缓存有效成本 -> 有序 Failover + 熔断 + 全轨迹） · `records/runs/engine-0.2.4/gateway_v1-gated.json`
- **只读基准集**：`gateway_routing_v1`（共 10 道真实行情与故障场景题）

---

## 1. 核心指标对比

| 评估维度 | 旧方案 (`naive_cheapest`) | 新方案 (`gated_effective_cost`) | 变化 |
| :--- | :---: | :---: | :---: |
| 最优供应商命中率 | 10.0% | 100.0% | +90.0 pp |
| 硬门槛合规率（P90/TTFT/量化/机房/熔断） | 25.0% | 100.0% | +75.0 pp |
| 可恢复请求成功率 | 77.8% | 100.0% | +22.2 pp |
| 主节点故障 Failover 恢复率 | 0.0% | 100.0% | +100.0 pp |
| 熔断后零浪费直跳率 | 0.0% | 100.0% | +100.0 pp |
| 路由决策轨迹完整率 | 100.0% | 100.0% | 0（持平） |
| 所选节点平均 P90 延迟 (ms) | 850.000 ms | 1371.000 ms | +521.000 ms (+61.3%) |
| 所选节点 P90 尾延迟 (ms) | 900.000 ms | 3629.000 ms | +2729.000 ms (+303.2%) |
| 平均请求总耗时（含故障尝试, ms） | 500.000 ms | 650.800 ms | +150.800 ms (+30.2%) |
| 本地路由器 CPU 决策开销 (ms) | 0.0502 ms | 0.0395 ms | -0.0107 ms (-21.3%) |
| 单次成功请求平均有效成本 (USD) | \$0.001719 | \$0.004660 | +0.002941 USD (+171.1%) |
| 总无效失败尝试次数 | 3 | 3 | 0（持平） |
| 公网真实 API P90 延迟 (ms) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 公网真实语义输出质量 (1~10) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |

---

## 2. 逐题路由决策与成本明细

| 场景 ID | 旧方案 (`naive_cheapest`) | 新方案 (`gated_effective_cost`) | 期望最优节点 |
| :--- | :--- | :--- | :--- |
| `gw-01-baidu-discount-interactive` | `budget_int4_proxy` (FAIL, P90=890ms, \$0.000130) | `ornn_fp8_ds_v41_flash` (PASS, P90=680ms, \$0.000560) | `ornn_fp8_ds_v41_flash` |
| `gw-02-high-cache-hit-repo-analysis` | `cheap_nominal_no_cache` (PASS, P90=900ms, \$0.008600) | `kimi_k32_flash_medium` (PASS, P90=1450ms, \$0.007410) | `kimi_k32_flash_medium` |
| `gw-03-batch-offline-allows-discount` | `budget_int4_proxy` (FAIL, P90=890ms, \$0.001500) | `baidu_openrouter_ds_v41_flash` (PASS, P90=3629ms, \$0.002074) | `baidu_openrouter_ds_v41_flash` |
| `gw-04-kimi-max-ttft-trap` | `budget_int4_proxy` (FAIL, P90=890ms, \$0.000260) | `kimi_k32_flash_medium` (PASS, P90=1450ms, \$0.008400) | `kimi_k32_flash_medium` |
| `gw-05-primary-503-failover-recovery` | `FAILED` (N/A, P90=-, N/A) | `deepseek_official_v41_flash` (PASS, P90=920ms, \$0.002700) | `deepseek_official_v41_flash` |
| `gw-06-circuit-breaker-skips-tripped` | `FAILED` (N/A, P90=-, N/A) | `deepseek_official_v41_flash` (PASS, P90=920ms, \$0.001680) | `deepseek_official_v41_flash` |
| `gw-07-vendor-price-hike-reroute` | `budget_int4_proxy` (FAIL, P90=890ms, \$0.000320) | `deepseek_official_v41_flash` (PASS, P90=920ms, \$0.005400) | `deepseek_official_v41_flash` |
| `gw-08-prefix-cache-sticky-affinity` | `budget_int4_proxy` (FAIL, P90=890ms, \$0.000830) | `deepseek_official_v41_flash` (PASS, P90=920ms, \$0.002880) | `deepseek_official_v41_flash` |
| `gw-09-strict-coding-capability-gate` | `cheap_int4_64k` (FAIL, P90=600ms, \$0.000390) | `kimi_k32_flash_medium` (PASS, P90=1450ms, \$0.010836) | `kimi_k32_flash_medium` |
| `gw-10-all-qualified-down-clean-trace` | `FAILED` (PASS, P90=-, N/A) | `FAILED` (PASS, P90=-, N/A) | `CLEAN_FAIL` |

---

## 3. 自动汇总：提升了什么 / 降低了什么 / 暂无数据

### 提升了什么
- **最优供应商命中率**：10.0% -> 100.0%（+90.0 pp）
- **硬门槛合规率（P90/TTFT/量化/机房/熔断）**：25.0% -> 100.0%（+75.0 pp）
- **可恢复请求成功率**：77.8% -> 100.0%（+22.2 pp）
- **主节点故障 Failover 恢复率**：0.0% -> 100.0%（+100.0 pp）
- **熔断后零浪费直跳率**：0.0% -> 100.0%（+100.0 pp）
- **本地路由器 CPU 决策开销 (ms)**：0.0502 ms -> 0.0395 ms（-0.0107 ms (-21.3%)）

### 降低了什么（诚实记账，包含成本代价）
- **所选节点平均 P90 延迟 (ms)**：850.000 ms -> 1371.000 ms（+521.000 ms (+61.3%)）
- **所选节点 P90 尾延迟 (ms)**：900.000 ms -> 3629.000 ms（+2729.000 ms (+303.2%)）
- **平均请求总耗时（含故障尝试, ms）**：500.000 ms -> 650.800 ms（+150.800 ms (+30.2%)）
- **单次成功请求平均有效成本 (USD)**：\$0.001719 -> \$0.004660（+0.002941 USD (+171.1%)）

### 持平项
- **路由决策轨迹完整率**：保持 100.0%
- **总无效失败尝试次数**：保持 3

### 暂无实测数据项（严禁硬编）
- **公网真实 API P90 延迟 (ms)**：`N/A`（当前为离线确定性基准仿真 `offline_deterministic_simulation`，未产生真实公网 API 采样）
- **公网真实语义输出质量 (1~10)**：`N/A`（当前为离线确定性基准仿真 `offline_deterministic_simulation`，未产生真实公网 API 采样）
