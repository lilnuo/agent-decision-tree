# M2 真实模型 A/B 对照报告：`single_agent_direct` vs `adt_behavior_tree` (LIVE_API)

> **实测口径**：本报告来自真实 OpenAI 兼容 API（`live_api`，模型 `gpt-6.3-astra`）同题同模型对照运行，所有数据溯源至对应原始 JSON。

- **运行时间 (UTC)**：2027-01-01T06:09:08Z
- **模型 ID**：`gpt-6.3-astra`（计费档位：`off_peak`）
- **评测集**：`m2_real_e2e_v1`（样本数 `N = 10`）

## 核心指标对比

| 指标 | Baseline (`single_agent_direct`) | Candidate (`adt_behavior_tree`) |
| :--- | :--- | :--- |
| 路由分支准确率 | N/A | 100.0% |
| 结构化 JSON 合法率 | 100.0% | 100.0% |
| 确定性闸门通过率 | 100.0% | 100.0% |
| 合法文件引用率（反幻觉/防越界） | 100.0% | 100.0% |
| 目标文件精确率 (Precision) | 34.0% | 55.0% |
| 目标文件召回率 (Recall) | 95.0% | 100.0% |
| 目标文件综合 F1 | 48.9% | 69.6% |
| P50 端到端延迟 | 51983.8 ms | 42440.2 ms |
| P95 端到端延迟 | 94167.64 ms | 321231.16 ms |
| 总 LLM 调用次数 | 10 | 34 |
| 总 Token 消耗 | 105433 | 287208 |
| Prompt Cache 命中率 | 0.0% | 0.0% |
| 估算费用 (USD) | N/A | N/A |

## 逐题明细

| Task ID | Baseline 通过 / F1 | ADT 通过 / 路由 / F1 | Baseline 延迟 | ADT 延迟 |
| :--- | :--- | :--- | :--- | :--- |
| `m2-01-entry-cli` | PASS / 33.3% | PASS / OK / 50.0% | 57844.57 ms | 36209.32 ms |
| `m2-02-tree-engine` | PASS / 57.1% | PASS / OK / 80.0% | 37756.37 ms | 33347.29 ms |
| `m2-03-gateway-router` | PASS / 57.1% | PASS / OK / 80.0% | 56194.21 ms | 66241.25 ms |
| `m2-04-secret-guard` | PASS / 33.3% | PASS / OK / 40.0% | 28286.67 ms | 42440.2 ms |
| `m2-05-artifact-offload` | PASS / 57.1% | PASS / OK / 80.0% | 51983.8 ms | 33185.9 ms |
| `m2-06-evolution-loop` | PASS / 75.0% | PASS / OK / 85.7% | 43480.16 ms | 74575.79 ms |
| `m2-07-openai-executor` | PASS / 33.3% | PASS / OK / 66.7% | 74722.58 ms | 49890.47 ms |
| `m2-08-session-recovery` | PASS / 57.1% | PASS / OK / 66.7% | 94167.64 ms | 321231.16 ms |
| `m2-09-test-fingerprint` | PASS / 57.1% | PASS / OK / 80.0% | 39361.01 ms | 22667.05 ms |
| `m2-10-proposal-only-guard` | PASS / 28.6% | PASS / OK / 66.7% | 82387.99 ms | 194732.33 ms |
