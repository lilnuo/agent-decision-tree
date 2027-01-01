# M2 DeepSeek A/B 对照报告：`single_agent_direct` vs `adt_behavior_tree` (LIVE_API)

> **实测口径**：本报告来自真实 DeepSeek API（`live_api`）同题同模型对照运行，所有数据溯源至对应原始 JSON。

- **运行时间 (UTC)**：2027-01-01T05:42:48Z
- **模型 ID**：`gpt-6.3-astra`（计费档位：`off_peak`）
- **评测集**：`m2_real_e2e_v1`（样本数 `N = 10`）

## 核心指标对比

| 指标 | Baseline (`single_agent_direct`) | Candidate (`adt_behavior_tree`) |
| :--- | :--- | :--- |
| 路由分支准确率 | N/A | 100.0% |
| 结构化 JSON 合法率 | 90.0% | 50.0% |
| 确定性闸门通过率 | 90.0% | 50.0% |
| 合法文件引用率（反幻觉/防越界） | 90.0% | 100.0% |
| 目标文件精确率 (Precision) | 30.0% | 20.5% |
| 目标文件召回率 (Recall) | 85.0% | 100.0% |
| 目标文件综合 F1 | 43.2% | 33.2% |
| P50 端到端延迟 | 55106.98 ms | 116400.76 ms |
| P95 端到端延迟 | 90367.44 ms | 354857.38 ms |
| 总 LLM 调用次数 | 10 | 23 |
| 总 Token 消耗 | 86228 | 160721 |
| Prompt Cache 命中率 | 10.9% | 0.0% |
| 估算费用 (USD) | N/A | N/A |

## 逐题明细

| Task ID | Baseline 通过 / F1 | ADT 通过 / 路由 / F1 | Baseline 延迟 | ADT 延迟 |
| :--- | :--- | :--- | :--- | :--- |
| `m2-01-entry-cli` | PASS / 33.3% | PASS / OK / 22.2% | 55794.92 ms | 94348.86 ms |
| `m2-02-tree-engine` | PASS / 57.1% | PASS / OK / 40.0% | 79180.93 ms | 116400.76 ms |
| `m2-03-gateway-router` | PASS / 57.1% | FAIL / OK / 28.6% | 75550.18 ms | 197003.3 ms |
| `m2-04-secret-guard` | PASS / 33.3% | PASS / OK / 22.2% | 29293.59 ms | 82011.96 ms |
| `m2-05-artifact-offload` | PASS / 57.1% | PASS / OK / 40.0% | 42301.42 ms | 87067.79 ms |
| `m2-06-evolution-loop` | PASS / 75.0% | FAIL / OK / 54.5% | 46094.39 ms | 198709.98 ms |
| `m2-07-openai-executor` | PASS / 33.3% | FAIL / OK / 18.2% | 59440.74 ms | 200738.99 ms |
| `m2-08-session-recovery` | FAIL / 0.0% | FAIL / OK / 40.0% | 90367.44 ms | 354857.38 ms |
| `m2-09-test-fingerprint` | PASS / 57.1% | PASS / OK / 40.0% | 35228.87 ms | 66350.71 ms |
| `m2-10-proposal-only-guard` | PASS / 28.6% | FAIL / OK / 26.7% | 55106.98 ms | 290653.25 ms |
