"""Immutable benchmark runner that persists 100% real run metrics to records/runs/."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt import __version__ as ENGINE_VERSION
from adt.engine.state import RepoCache
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.base import NodeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return round(ordered[idx], 3)


async def run_benchmark_suite(
    tree_path: str | Path,
    benchmark_path: str | Path,
    executor: NodeExecutor | None = None,
    output_path: str | Path | None = None,
    repo_root: str | Path = ".",
) -> dict[str, Any]:
    tree_file = Path(tree_path)
    bench_file = Path(benchmark_path)
    suite = json.loads(bench_file.read_text(encoding="utf-8"))

    # Shared RepoCache across tasks in a suite run so cache reuse is genuinely measured
    cache = RepoCache()
    engine = BehaviorTreeEngine.from_yaml(tree_file, executor=executor or LocalDeterministicExecutor(), repo_cache=cache)
    version = str(engine.config.get("version", "unknown"))

    task_records: list[dict[str, Any]] = []
    latencies: list[float] = []
    valid_rates: list[float] = []
    route_hits = 0
    gatekeeper_passes = 0
    pass_at_1_count = 0
    total_retries = 0
    total_llm_calls = 0
    total_cache_hits = 0
    tokens_list: list[int] = []
    stack_checks: list[bool] = []
    entrypoint_checks: list[bool] = []
    context_checks: list[bool] = []
    handwritten_checks: list[bool] = []
    test_gate_checks: list[bool] = []

    base_root = Path(repo_root).resolve()
    for raw_task in suite.get("tasks", []):
        task = dict(raw_task)
        rp = task.get("repo_path")
        if rp == ".":
            task["repo_path"] = str(base_root)
        elif isinstance(rp, str) and not Path(rp).is_absolute():
            task["repo_path"] = str((base_root / rp).resolve())

        state = await engine.run(task)
        expected_target = task.get("expected_route_target")
        route_ok = (state.route_target == expected_target) if expected_target else True
        if route_ok:
            route_hits += 1
        expect_gk = bool(task.get("expect_gatekeeper_passed", True))
        gk_expected_ok = state.gatekeeper_passed == expect_gk
        if gk_expected_ok:
            gatekeeper_passes += 1
        if gk_expected_ok and (state.retries == 0 or not expect_gk):
            pass_at_1_count += 1

        test_gate_ok: bool | None = None
        if task.get("expect_test_gate"):
            latest_tests = state.blackboard.get("latest_run_tests") or {}
            executed = bool(latest_tests.get("executed"))
            test_passed = latest_tests.get("passed") is True
            test_gate_ok = executed and (state.gatekeeper_passed == expect_gk) and (test_passed == expect_gk)
            test_gate_checks.append(test_gate_ok)

        total_retries += state.retries
        total_llm_calls += state.total_llm_calls
        total_cache_hits += state.cache_hits
        latencies.append(state.total_latency_ms)

        ref_rate = state.blackboard.get("referenced_files_valid_rate")
        if ref_rate is not None:
            valid_rates.append(float(ref_rate))
        if state.total_tokens_used is not None:
            tokens_list.append(state.total_tokens_used)

        # Objective tool-quality checks (only evaluated when explicitly requested by benchmark task)
        dep_bb = state.blackboard.get("dep_scanner") or {}
        manifest_info = dep_bb.get("scan_manifests") or {}
        entry_info = dep_bb.get("detect_entrypoints") or {}

        stack_ok: bool | None = None
        if task.get("expected_stack_contains") or task.get("expected_primary_language"):
            detected_stack = set(manifest_info.get("detected_stack") or [])
            want_tags = set(task.get("expected_stack_contains") or [])
            want_primary = task.get("expected_primary_language")
            got_primary = manifest_info.get("primary_language")
            stack_ok = want_tags.issubset(detected_stack) and (
                want_primary is None or got_primary == want_primary
            )
            stack_checks.append(stack_ok)

        entry_ok: bool | None = None
        if task.get("expected_entrypoint"):
            found_entries = entry_info.get("entrypoints") or []
            entry_ok = task["expected_entrypoint"] in found_entries
            entrypoint_checks.append(entry_ok)

        context_ok: bool | None = None
        if task.get("require_nonempty_code_context"):
            cr = state.blackboard.get("code_reader") or {}
            cr_data = cr.get("data") or {}
            context_ok = bool(cr_data.get("source_files_read")) or int(cr_data.get("symbol_hits", 0)) > 0
            context_checks.append(context_ok)

        handwritten_ok: bool | None = None
        if task.get("forbidden_in_top_sources"):
            cr = state.blackboard.get("code_reader") or {}
            cr_data = cr.get("data") or {}
            top_sources = list(cr_data.get("source_files_read") or [])
            forbidden = set(task["forbidden_in_top_sources"])
            handwritten_ok = bool(top_sources) and not any(s in forbidden for s in top_sources)
            handwritten_checks.append(handwritten_ok)

        task_records.append(
            {
                "task_id": state.task_id,
                "user_goal": state.user_goal,
                "expected_route_target": expected_target,
                "actual_route_target": state.route_target,
                "route_source": state.route_source,
                "route_matched": route_ok,
                "route_path": state.route_path,
                "gatekeeper_passed": state.gatekeeper_passed,
                "gatekeeper_issues": state.gatekeeper_issues,
                "referenced_files_valid_rate": ref_rate,
                "stack_check_passed": stack_ok,
                "entrypoint_check_passed": entry_ok,
                "code_context_nonempty": context_ok,
                "handwritten_context_passed": handwritten_ok,
                "test_gate_passed": test_gate_ok,
                "retries": state.retries,
                "latency_ms": state.total_latency_ms,
                "llm_calls": state.total_llm_calls,
                "tokens_used": state.total_tokens_used,
                "cache_hits": state.cache_hits,
                "traces": [t.__dict__ for t in state.traces],
            }
        )

    n = len(task_records)
    summary = {
        "task_count": n,
        "route_accuracy": round(route_hits / n, 4) if n else None,
        "gatekeeper_pass_rate": round(gatekeeper_passes / n, 4) if n else None,
        "pass_at_1_rate": round(pass_at_1_count / n, 4) if n else None,
        "referenced_files_valid_rate": round(sum(valid_rates) / len(valid_rates), 4) if valid_rates else None,
        "stack_detection_rate": round(sum(stack_checks) / len(stack_checks), 4) if stack_checks else None,
        "entrypoint_detection_rate": round(sum(entrypoint_checks) / len(entrypoint_checks), 4) if entrypoint_checks else None,
        "code_context_nonempty_rate": round(sum(context_checks) / len(context_checks), 4) if context_checks else None,
        "handwritten_context_rate": round(sum(handwritten_checks) / len(handwritten_checks), 4) if handwritten_checks else None,
        "test_gate_accuracy": round(sum(test_gate_checks) / len(test_gate_checks), 4) if test_gate_checks else None,
        "avg_retries": round(total_retries / n, 4) if n else None,
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "avg_latency_ms": round(sum(latencies) / n, 3) if n else None,
        "avg_llm_calls": round(total_llm_calls / n, 4) if n else None,
        "avg_tokens_used": round(sum(tokens_list) / len(tokens_list), 2) if tokens_list else None,
        "total_cache_hits": total_cache_hits,
        # Strictly None unless an explicit soft-quality judge ran (never fabricate)
        "soft_quality_score": None,
    }

    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    run_id = f"{suite['suite_id']}-{engine.executor.mode}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    report = {
        "run_id": run_id,
        "timestamp": now_iso,
        "engine_version": ENGINE_VERSION,
        "tree_version": version,
        "tree_path": str(tree_file),
        "benchmark_suite": suite["suite_id"],
        "benchmark_path": str(bench_file),
        "executor_mode": engine.executor.mode,
        "summary": summary,
        "tasks": task_records,
    }

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return report
