"""CLI entry point for agent-decision-tree (run / bench / compare)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.benchmark import run_benchmark_suite
from adt.evolution.comparator import generate_comparison_markdown
from adt.evolution.gateway_benchmark import (
    generate_gateway_comparison_markdown,
    run_gateway_benchmark_suite,
)
from adt.executors.base import NodeExecutor
from adt.executors.host_bridge import HostBridgeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.executors.openai_compat import OpenAICompatExecutor


def _build_executor(
    mode: str,
    handoff_mode: str = "step",
    host_responses_path: str | None = None,
    providers_path: str | None = None,
    gateway_strategy: str = "gated_effective_cost",
) -> NodeExecutor:
    if mode == "local":
        return LocalDeterministicExecutor()
    if mode == "host":
        responses = {}
        if host_responses_path:
            responses = json.loads(Path(host_responses_path).read_text(encoding="utf-8"))
        return HostBridgeExecutor(host_responses=responses, step_mode=(handoff_mode == "step"))
    if mode == "api":
        return OpenAICompatExecutor(
            providers_path=providers_path,
            gateway_strategy=gateway_strategy,
        )
    raise ValueError(f"Unknown executor mode: {mode}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="adt", description="agent-decision-tree CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run a single task through the behavior decision tree")
    p_run.add_argument("--tree", default="config/tree.yaml", help="Path to tree YAML")
    p_run.add_argument("--goal", required=True, help="User goal / prompt")
    p_run.add_argument("--repo", default=".", help="Target repository path (or 'none')")
    p_run.add_argument("--depth", default="medium", choices=["shallow", "medium", "deep"])
    p_run.add_argument("--executor", default="local", choices=["local", "host", "api"])
    p_run.add_argument("--handoff-mode", default="step", choices=["step", "batch"], help="Host bridge mode")
    p_run.add_argument("--host-responses", default=None, help="JSON file of completed host node responses for resume")
    p_run.add_argument("--providers", default=None, help="Optional providers.yaml to enable multi-provider gateway routing")
    p_run.add_argument(
        "--gateway-strategy",
        default="gated_effective_cost",
        choices=["gated_effective_cost", "naive_cheapest"],
        help="Gateway routing strategy when --providers is set",
    )

    p_bench = sub.add_parser("bench", help="Run immutable benchmark suite and persist raw JSON")
    p_bench.add_argument("--tree", default="config/tree.yaml", help="Path to tree YAML")
    p_bench.add_argument("--suite", default="benchmarks/analyze_v1.json", help="Benchmark JSON")
    p_bench.add_argument("--executor", default="local", choices=["local", "host", "api"])
    p_bench.add_argument("--out", required=True, help="Output path for raw run JSON")

    p_cmp = sub.add_parser("compare", help="Compare two real benchmark runs + tree YAML diff")
    p_cmp.add_argument("--run-a", required=True, help="Base run JSON")
    p_cmp.add_argument("--run-b", required=True, help="Candidate run JSON")
    p_cmp.add_argument("--tree-a", default=None, help="Base tree YAML")
    p_cmp.add_argument("--tree-b", default=None, help="Candidate tree YAML")
    p_cmp.add_argument("--out", required=True, help="Output comparison Markdown path")

    p_gw_bench = sub.add_parser("bench-gateway", help="Run immutable LLM gateway routing benchmark suite")
    p_gw_bench.add_argument("--providers", default="config/providers.yaml", help="Path to providers YAML")
    p_gw_bench.add_argument("--suite", default="benchmarks/gateway_routing_v1.json", help="Gateway benchmark JSON")
    p_gw_bench.add_argument(
        "--strategy",
        default="gated_effective_cost",
        choices=["gated_effective_cost", "naive_cheapest"],
        help="Gateway routing strategy",
    )
    p_gw_bench.add_argument("--out", required=True, help="Output path for raw gateway run JSON")

    p_gw_cmp = sub.add_parser("compare-gateway", help="Compare two gateway routing benchmark runs")
    p_gw_cmp.add_argument("--run-a", required=True, help="Baseline gateway run JSON")
    p_gw_cmp.add_argument("--run-b", required=True, help="Candidate gateway run JSON")
    p_gw_cmp.add_argument("--out", required=True, help="Output comparison Markdown path")

    args = parser.parse_args(argv)

    if args.cmd == "run":
        engine = BehaviorTreeEngine.from_yaml(
            args.tree,
            executor=_build_executor(
                args.executor,
                args.handoff_mode,
                args.host_responses,
                providers_path=args.providers,
                gateway_strategy=args.gateway_strategy,
            ),
        )
        repo_path = None if args.repo.lower() == "none" else args.repo
        state = asyncio.run(engine.run({"user_goal": args.goal, "repo_path": repo_path, "depth": args.depth}))
        print(json.dumps(state.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "bench":
        report = asyncio.run(
            run_benchmark_suite(
                tree_path=args.tree,
                benchmark_path=args.suite,
                executor=_build_executor(args.executor),
                output_path=args.out,
            )
        )
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "compare":
        generate_comparison_markdown(
            run_a_path=args.run_a,
            run_b_path=args.run_b,
            tree_a_path=args.tree_a,
            tree_b_path=args.tree_b,
            output_md_path=args.out,
        )
        print(f"Wrote comparison report to {Path(args.out)}")
        return 0

    if args.cmd == "bench-gateway":
        report = asyncio.run(
            run_gateway_benchmark_suite(
                providers_path=args.providers,
                benchmark_path=args.suite,
                strategy=args.strategy,
                output_path=args.out,
            )
        )
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "compare-gateway":
        generate_gateway_comparison_markdown(
            run_a_path=args.run_a,
            run_b_path=args.run_b,
            output_md_path=args.out,
        )
        print(f"Wrote gateway comparison report to {Path(args.out)}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
