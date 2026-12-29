"""Immutable benchmark runner that persists 100% real run metrics to records/runs/."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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

    base_root = Path(repo_root).resolve()
    for raw_task in suite.get("tasks", []):
        task = dict(raw_task)
        if task.get("repo_path") == ".":
            task["repo_path"] = str(base_root)

        state = await engine.run(task)
        expected_target = task.get("expected_route_target")
        route_ok = (state.route_target == expected_target) if expected_target else True
        if route_ok:
            route_hits += 1
        if state.gatekeeper_passed:
            gatekeeper_passes += 1
        if state.gatekeeper_passed and state.retries == 0:
            pass_at_1_count += 1

        total_retries += state.retries
        total_llm_calls += state.total_llm_calls
        total_cache_hits += state.cache_hits
        latencies.append(state.total_latency_ms)

        ref_rate = state.blackboard.get("referenced_files_valid_rate")
        if ref_rate is not None:
            valid_rates.append(float(ref_rate))
        if state.total_tokens_used is not None:
            tokens_list.append(state.total_tokens_used)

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
