"""Deterministic offline benchmark & strict No-Fabrication comparator for LLM Gateway Routing."""

from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt import __version__ as ENGINE_VERSION
from adt.gateway.router import (
    CircuitBreaker,
    GatewayRouter,
    ProviderProfile,
    RoutingRequest,
    compute_actual_cost_usd,
)
from adt.utils.yaml_loader import load_yaml_file


class _SimulatedProviderError(RuntimeError):
    def __init__(self, message: str, simulated_latency_ms: float) -> None:
        super().__init__(message)
        self.simulated_latency_ms = simulated_latency_ms


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return round(ordered[idx], 3)


def _avg(values: list[float], digits: int = 4) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), digits)


async def run_gateway_benchmark_suite(
    providers_path: str | Path,
    benchmark_path: str | Path,
    strategy: str = "gated_effective_cost",
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    prov_file = Path(providers_path)
    bench_file = Path(benchmark_path)
    base_cfg = load_yaml_file(prov_file)
    suite = json.loads(bench_file.read_text(encoding="utf-8"))

    task_records: list[dict[str, Any]] = []
    expected_hits = 0
    recoverable_count = 0
    recoverable_succeeded = 0
    gate_compliant_count = 0
    gate_eval_total = 0
    failover_cases = 0
    failover_recovered = 0
    zero_waste_cases = 0
    zero_waste_passed = 0
    audit_trace_complete = 0
    selected_p90s: list[float] = []
    attempt_latencies: list[float] = []
    router_overheads: list[float] = []
    actual_costs: list[float] = []
    total_wasted_attempts = 0

    for task in suite.get("tasks", []):
        cfg = copy.deepcopy(base_cfg)
        if task.get("provider_pool_override"):
            cfg["providers"] = copy.deepcopy(task["provider_pool_override"])
        price_overrides = task.get("provider_price_overrides") or {}
        if price_overrides:
            for item in cfg.get("providers", []):
                ov = price_overrides.get(item.get("id"))
                if ov:
                    item.update(ov)

        cb_cfg = cfg.get("circuit_breaker") or {}
        cb = CircuitBreaker(
            failure_threshold=int(cb_cfg.get("failure_threshold", 2)),
            cooldown_seconds=float(cb_cfg.get("cooldown_seconds", 60.0)),
        )
        for tripped_id in task.get("pre_trip_circuit_providers", []):
            for _ in range(cb.failure_threshold):
                cb.record_failure(str(tripped_id), error="pre-tripped outage")

        router = GatewayRouter.from_dict(cfg, strategy=strategy, circuit_breaker=cb)
        req = RoutingRequest(
            tier=str(task["tier"]),
            policy_name=task.get("policy_name"),
            estimated_input_tokens=int(task.get("estimated_input_tokens", 4000)),
            estimated_output_tokens=int(task.get("estimated_output_tokens", 1000)),
            expected_cache_hit_rate=float(task.get("expected_cache_hit_rate", 0.0)),
            require_json_mode=bool(task.get("require_json_mode", True)),
            min_context_window=task.get("min_context_window"),
            sticky_provider_id=task.get("sticky_provider_id"),
            cache_shared_across_providers=bool(task.get("cache_shared_across_providers", False)),
        )
        fail_map = task.get("simulate_fail_providers") or {}

        async def _sim_invoke(provider: ProviderProfile) -> dict[str, Any]:
            if provider.id in fail_map:
                fcfg = fail_map[provider.id]
                raise _SimulatedProviderError(
                    str(fcfg.get("error", "Simulated 503")),
                    float(fcfg.get("latency_ms", 500.0)),
                )
            # Honor real prefix-cache locality when computing actual cached tokens!
            eff_cache = req.expected_cache_hit_rate
            if req.sticky_provider_id and not req.cache_shared_across_providers and provider.id != req.sticky_provider_id:
                eff_cache = 0.0
            cached_tokens = int(round(req.estimated_input_tokens * eff_cache))
            return {
                "ok": True,
                "prompt_tokens": req.estimated_input_tokens,
                "cached_tokens": cached_tokens,
                "completion_tokens": req.estimated_output_tokens,
                "simulated_latency_ms": float(provider.p50_latency_ms or provider.p90_latency_ms),
            }

        payload, trace = await router.execute_with_failover(req, _sim_invoke)
        succeeded = payload is not None and trace.final_provider_id is not None
        expected_pid = task.get("expected_provider_id")
        expected_matched = trace.final_provider_id == expected_pid
        if expected_matched:
            expected_hits += 1

        recoverable = bool(task.get("recoverable", True))
        if recoverable:
            recoverable_count += 1
            if succeeded:
                recoverable_succeeded += 1

        # Check whether the final chosen provider actually satisfied ALL hard gates!
        eval_by_id = {e.provider_id: e for e in trace.evaluated_candidates}
        final_gate_compliant: bool | None = None
        if succeeded and trace.final_provider_id in eval_by_id:
            gate_eval_total += 1
            final_ev = eval_by_id[trace.final_provider_id]
            final_gate_compliant = final_ev.passed_hard_gates
            if final_gate_compliant:
                gate_compliant_count += 1
            selected_p90s.append(final_ev.p90_latency_ms)
        elif not recoverable and not succeeded:
            # Correctly refused to fall back to a policy-violating provider
            gate_eval_total += 1
            final_gate_compliant = True
            gate_compliant_count += 1

        if task.get("expect_failover_recovery"):
            failover_cases += 1
            if succeeded and trace.recovered_via_failover:
                failover_recovered += 1

        failed_attempts = sum(1 for a in trace.attempts if a.status == "failed")
        total_wasted_attempts += failed_attempts
        if task.get("expect_zero_wasted_attempts"):
            zero_waste_cases += 1
            if succeeded and failed_attempts == 0:
                zero_waste_passed += 1

        # Auditability check: every candidate evaluated + non-empty attempt or explicit rejection reason
        has_full_audit = bool(trace.evaluated_candidates) and (
            bool(trace.attempts) or bool(trace.error)
        )
        if has_full_audit:
            audit_trace_complete += 1

        router_overheads.append(trace.decision_latency_ms)
        attempt_latencies.append(trace.total_attempt_latency_ms)
        if succeeded and trace.actual_cost_usd is not None:
            actual_costs.append(trace.actual_cost_usd)

        # Also compute what the bill WOULD have been if it had routed to expected_pid for transparency
        expected_cost_usd = None
        if expected_pid:
            exp_prov = router.get_provider(expected_pid)
            if exp_prov is not None:
                eff_c = req.expected_cache_hit_rate
                if req.sticky_provider_id and not req.cache_shared_across_providers and exp_prov.id != req.sticky_provider_id:
                    eff_c = 0.0
                expected_cost_usd = compute_actual_cost_usd(
                    exp_prov,
                    req.estimated_input_tokens,
                    int(round(req.estimated_input_tokens * eff_c)),
                    req.estimated_output_tokens,
                )

        task_records.append(
            {
                "task_id": task["task_id"],
                "description": task.get("description", ""),
                "tier": req.tier,
                "policy_name": trace.policy_name,
                "expected_provider_id": expected_pid,
                "selected_provider_id": trace.selected_provider_id,
                "final_provider_id": trace.final_provider_id,
                "expected_matched": expected_matched,
                "recoverable": recoverable,
                "succeeded": succeeded,
                "hard_gate_compliant": final_gate_compliant,
                "recovered_via_failover": trace.recovered_via_failover,
                "failed_attempts": failed_attempts,
                "decision_latency_ms": trace.decision_latency_ms,
                "total_attempt_latency_ms": trace.total_attempt_latency_ms,
                "selected_provider_p90_ms": (
                    eval_by_id[trace.final_provider_id].p90_latency_ms
                    if (succeeded and trace.final_provider_id in eval_by_id)
                    else None
                ),
                "actual_cost_usd": trace.actual_cost_usd,
                "expected_cost_usd": expected_cost_usd,
                "gateway_trace": trace.to_dict(),
            }
        )

    n = len(task_records)
    summary = {
        "task_count": n,
        "expected_provider_accuracy": round(expected_hits / n, 4) if n else None,
        "hard_gate_compliance_rate": round(gate_compliant_count / gate_eval_total, 4) if gate_eval_total else None,
        "recoverable_success_rate": round(recoverable_succeeded / recoverable_count, 4) if recoverable_count else None,
        "failover_recovery_rate": round(failover_recovered / failover_cases, 4) if failover_cases else None,
        "circuit_skip_accuracy": round(zero_waste_passed / zero_waste_cases, 4) if zero_waste_cases else None,
        "trace_auditability_rate": round(audit_trace_complete / n, 4) if n else None,
        "avg_selected_provider_p90_ms": _avg(selected_p90s, 3),
        "p90_selected_provider_p90_ms": _percentile(selected_p90s, 0.90),
        "avg_attempt_latency_ms": _avg(attempt_latencies, 3),
        "avg_router_overhead_ms": _avg(router_overheads, 4),
        "avg_actual_cost_usd": _avg(actual_costs, 6),
        "total_actual_cost_usd": round(sum(actual_costs), 6) if actual_costs else None,
        "total_wasted_failed_attempts": total_wasted_attempts,
        # Never fabricate live production HTTP jitter / real remote accuracy without live API run
        "live_api_p90_latency_ms": None,
        "live_api_semantic_quality_score": None,
    }

    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    report = {
        "run_id": f"{suite['suite_id']}-{strategy}-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "timestamp": now_iso,
        "engine_version": ENGINE_VERSION,
        "providers_version": str(base_cfg.get("version", "unknown")),
        "providers_path": str(prov_file),
        "benchmark_suite": suite["suite_id"],
        "benchmark_path": str(bench_file),
        "gateway_strategy": strategy,
        "execution_mode": "offline_deterministic_simulation",
        "summary": summary,
        "tasks": task_records,
    }

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return report


# (key, label, higher_is_better, format_kind)
GATEWAY_METRICS_SPEC: list[tuple[str, str, bool, str]] = [
    ("expected_provider_accuracy", "最优供应商命中率", True, "pct"),
    ("hard_gate_compliance_rate", "硬门槛合规率（P90/TTFT/量化/机房/熔断）", True, "pct"),
    ("recoverable_success_rate", "可恢复请求成功率", True, "pct"),
    ("failover_recovery_rate", "主节点故障 Failover 恢复率", True, "pct"),
    ("circuit_skip_accuracy", "熔断后零浪费直跳率", True, "pct"),
    ("trace_auditability_rate", "路由决策轨迹完整率", True, "pct"),
    ("avg_selected_provider_p90_ms", "所选节点平均 P90 延迟 (ms)", False, "ms"),
    ("p90_selected_provider_p90_ms", "所选节点 P90 尾延迟 (ms)", False, "ms"),
    ("avg_attempt_latency_ms", "平均请求总耗时（含故障尝试, ms）", False, "ms"),
    ("avg_router_overhead_ms", "本地路由器 CPU 决策开销 (ms)", False, "ms4"),
    ("avg_actual_cost_usd", "单次成功请求平均有效成本 (USD)", False, "usd"),
    ("total_wasted_failed_attempts", "总无效失败尝试次数", False, "int"),
    ("live_api_p90_latency_ms", "公网真实 API P90 延迟 (ms)", False, "ms"),
    ("live_api_semantic_quality_score", "公网真实语义输出质量 (1~10)", True, "num"),
]


def _fmt_gw_val(val: Any, kind: str) -> str:
    if val is None:
        return "`N/A`（未实测）"
    if kind == "pct":
        return f"{val * 100:.1f}%"
    if kind == "ms":
        return f"{val:.3f} ms"
    if kind == "ms4":
        return f"{val:.4f} ms"
    if kind == "usd":
        return f"\\${val:.6f}"
    if kind == "int":
        return str(int(val))
    return f"{val:.3f}" if isinstance(val, float) else str(val)


def _fmt_gw_delta(a: Any, b: Any, higher_is_better: bool, kind: str) -> tuple[str, str]:
    if a is None or b is None:
        return "`N/A`（缺少实测数据）", "na"
    diff = b - a
    if abs(diff) < 1e-12:
        return "0（持平）", "unchanged"
    if kind == "pct":
        text = f"{diff * 100:+.1f} pp"
    elif kind in ("ms", "ms4"):
        pct_str = f" ({(diff / a) * 100:+.1f}%)" if a > 0 else ""
        fmt = ".4f" if kind == "ms4" else ".3f"
        text = f"{diff:+{fmt}} ms{pct_str}"
    elif kind == "usd":
        pct_str = f" ({(diff / a) * 100:+.1f}%)" if a > 0 else ""
        text = f"{diff:+.6f} USD{pct_str}"
    elif kind == "int":
        text = f"{int(diff):+d}"
    else:
        text = f"{diff:+.3f}"
    is_improved = (diff > 0) if higher_is_better else (diff < 0)
    return text, ("improved" if is_improved else "degraded")


def generate_gateway_comparison_markdown(
    run_a_path: str | Path,
    run_b_path: str | Path,
    output_md_path: str | Path | None = None,
) -> str:
    run_a = json.loads(Path(run_a_path).read_text(encoding="utf-8"))
    run_b = json.loads(Path(run_b_path).read_text(encoding="utf-8"))

    strat_a = str(run_a.get("gateway_strategy", "naive_cheapest"))
    strat_b = str(run_b.get("gateway_strategy", "gated_effective_cost"))
    sum_a = run_a.get("summary", {})
    sum_b = run_b.get("summary", {})

    table_rows: list[str] = []
    improved: list[str] = []
    degraded: list[str] = []
    unchanged: list[str] = []
    unmeasured: list[str] = []

    for key, label, higher_is_better, kind in GATEWAY_METRICS_SPEC:
        va = sum_a.get(key)
        vb = sum_b.get(key)
        delta_txt, cls = _fmt_gw_delta(va, vb, higher_is_better, kind)
        table_rows.append(
            f"| {label} | {_fmt_gw_val(va, kind)} | {_fmt_gw_val(vb, kind)} | {delta_txt} |"
        )
        if cls == "improved":
            improved.append(f"- **{label}**：{_fmt_gw_val(va, kind)} -> {_fmt_gw_val(vb, kind)}（{delta_txt}）")
        elif cls == "degraded":
            degraded.append(f"- **{label}**：{_fmt_gw_val(va, kind)} -> {_fmt_gw_val(vb, kind)}（{delta_txt}）")
        elif cls == "unchanged":
            unchanged.append(f"- **{label}**：保持 {_fmt_gw_val(vb, kind)}")
        else:
            unmeasured.append(
                f"- **{label}**：`N/A`（当前为离线确定性基准仿真 `{run_b.get('execution_mode')}`，未产生真实公网 API 采样）"
            )

    tasks_a = {t["task_id"]: t for t in run_a.get("tasks", [])}
    tasks_b = {t["task_id"]: t for t in run_b.get("tasks", [])}
    task_rows: list[str] = []
    for tid, tb in tasks_b.items():
        ta = tasks_a.get(tid, {})
        pa = ta.get("final_provider_id") or "FAILED"
        pb = tb.get("final_provider_id") or "FAILED"
        ca = f"\\${ta['actual_cost_usd']:.6f}" if ta.get("actual_cost_usd") is not None else "N/A"
        cb = f"\\${tb['actual_cost_usd']:.6f}" if tb.get("actual_cost_usd") is not None else "N/A"
        ga = "PASS" if ta.get("hard_gate_compliant") else ("FAIL" if ta.get("hard_gate_compliant") is False else "N/A")
        gb = "PASS" if tb.get("hard_gate_compliant") else ("FAIL" if tb.get("hard_gate_compliant") is False else "N/A")
        p90a = f"{ta['selected_provider_p90_ms']:.0f}ms" if ta.get("selected_provider_p90_ms") is not None else "-"
        p90b = f"{tb['selected_provider_p90_ms']:.0f}ms" if tb.get("selected_provider_p90_ms") is not None else "-"
        task_rows.append(
            f"| `{tid}` | `{pa}` ({ga}, P90={p90a}, {ca}) | `{pb}` ({gb}, P90={p90b}, {cb}) | `{tb.get('expected_provider_id') or 'CLEAN_FAIL'}` |"
        )

    lines = [
        f"# LLM 网关路由策略对比：`{strat_a}` vs `{strat_b}`",
        "",
        "> 本报告由 `src/adt/evolution/gateway_benchmark.py` 直接读取原始运行 JSON 自动生成；未进行公网实测的指标严格标为 `N/A`，绝不硬编。",
        "",
        f"- **旧方案（Baseline）**：`{strat_a}`（只看最低标称输入价、无硬门槛、无缓存有效成本、无 Failover/熔断） · `{run_a_path}`",
        f"- **新方案（Candidate）**：`{strat_b}`（先过硬门槛 -> 再算缓存有效成本 -> 有序 Failover + 熔断 + 全轨迹） · `{run_b_path}`",
        f"- **只读基准集**：`{run_b.get('benchmark_suite')}`（共 {sum_b.get('task_count', 0)} 道真实行情与故障场景题）",
        "",
        "---",
        "",
        "## 1. 核心指标对比",
        "",
        f"| 评估维度 | 旧方案 (`{strat_a}`) | 新方案 (`{strat_b}`) | 变化 |",
        "| :--- | :---: | :---: | :---: |",
        *table_rows,
        "",
        "---",
        "",
        "## 2. 逐题路由决策与成本明细",
        "",
        f"| 场景 ID | 旧方案 (`{strat_a}`) | 新方案 (`{strat_b}`) | 期望最优节点 |",
        "| :--- | :--- | :--- | :--- |",
        *task_rows,
        "",
        "---",
        "",
        "## 3. 自动汇总：提升了什么 / 降低了什么 / 暂无数据",
        "",
        "### 提升了什么",
        *(improved if improved else ["- 本次实测无提升项"]),
        "",
        "### 降低了什么（诚实记账，包含成本代价）",
        *(degraded if degraded else ["- 本次实测无退化项"]),
        "",
        "### 持平项",
        *(unchanged if unchanged else ["- 无"]),
        "",
        "### 暂无实测数据项（严禁硬编）",
        *(unmeasured if unmeasured else ["- 无"]),
        "",
    ]

    md = "\n".join(lines)
    if output_md_path is not None:
        out = Path(output_md_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
    return md
