# 操作留底 `op-0026`：收口 `v0.9.0` 实跑暴露的 3 处短板（Prompt 上限提示 + 严控 Minibatch 门限 + 预算预留缓冲）

- **日期时间**：2027-01-02
- **分支**：`feat/v0.9.0-gepa-cascade-and-escalation`（基于 `ec6eb99`，未推送）

## 针对 `op-0025` 暴露问题的 3 处修复

1. **Mutator 系统提示明示长度硬上限**（`src/adt/evolution/auto_evolve.py`）：明确告知 `new_prompt` 必须简洁且 `<= 4000` 字符（校验器硬拒 `> 4500` 字符），避免再白费 33%（2/6）提案配额。
2. **收紧 Stage-1 `passes_minibatch_gate()`**：
   - 退化拒止线由 `-0.03` 收紧至 `-0.02`；
   - 质量放行（`>= +0.01`）增加 `tok_ratio <= 2.2` 防爆约束；
   - 纯效率放行收紧为 `s_cand >= s_base - 0.005`、`tok_ratio <= 1.25`、`cost_ratio <= 1.05` 且 `usd_drop >= 12%` / `tok_drop >= 12%` / `heavy_drop >= 15%` / `lat_drop >= 15%`。
3. **硬预算熔断增加 Held-Out Test 收尾缓冲**（`run_evolution_loop()`）：新增 `_exceeds_budget(est_next_usd, include_test_reserve=True)`，跟踪 `last_train_cost` 与 `last_test_cost`，在启动新一轮、Stage-1、Stage-2 与 Merge 前均预留最终 Held-Out `test` 费用，避免收尾超支。

## 验证

- 新增 3 项回归单测：`test_mutator_prompt_explicitly_states_4500_char_hard_limit`、`test_minibatch_gate_rejects_slight_regression_and_token_bloat`、`test_budget_fuse_reserves_test_buffer_preventing_overshoot`。
- 全量单测：`96/96 OK`（本轮零 API 花费）。
