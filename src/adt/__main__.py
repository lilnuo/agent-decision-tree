"""CLI entry point for agent-decision-tree (init / serve-mcp / run / resume / bench / compare)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from adt.engine.memory import MemoryProtectionError, RepoMemoryStore, VALID_MEMORY_TYPES
from adt.engine.session import HostSessionStore, build_resume_hint
from adt.tools.repo_tools import git_head_sha
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.auto_evolve import run_evolution_loop
from adt.evolution.benchmark import run_benchmark_suite
from adt.evolution.comparator import generate_comparison_markdown
from adt.evolution.evolver import run_evolution_cycle
from adt.evolution.gateway_benchmark import (
    generate_gateway_comparison_markdown,
    run_gateway_benchmark_suite,
)
from adt.evolution.reflector import reflect_on_run
from adt.executors.base import NodeExecutor
from adt.executors.host_bridge import HostBridgeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.executors.openai_compat import OpenAICompatExecutor
from adt.mcp.server import run_stdio_server
from adt.pr_review import post_github_pr_comment, resolve_github_pr_number, review_pr
from adt.utils.paths import init_workspace, resolve_default_tree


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

    p_init = sub.add_parser(
        "init",
        help="Scaffold .adt/ config templates and print MCP client configuration",
    )
    p_init.add_argument("--dir", default=".", help="Target workspace directory")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing template files")

    p_mcp = sub.add_parser(
        "serve-mcp",
        help="Run zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio",
    )
    p_mcp.add_argument("--tree", default="config/tree.yaml", help="Path to tree YAML (falls back to bundled default)")
    p_mcp.add_argument("--sessions-dir", default=".adt/sessions", help="Directory to persist host handoff sessions")
    p_mcp.add_argument("--default-repo", default=".", help="Default target repository path for MCP tool calls")

    p_run = sub.add_parser("run", help="Run a single task through the behavior decision tree")
    p_run.add_argument("--tree", default="config/tree.yaml", help="Path to tree YAML")
    p_run.add_argument("--goal", required=True, help="User goal / prompt")
    p_run.add_argument("--repo", default=".", help="Target repository path (or 'none')")
    p_run.add_argument("--depth", default="medium", choices=["shallow", "medium", "deep"])
    p_run.add_argument("--executor", default="local", choices=["local", "host", "api"])
    p_run.add_argument("--handoff-mode", default="step", choices=["step", "batch"], help="Host bridge mode")
    p_run.add_argument("--host-responses", default=None, help="JSON file of completed host node responses for resume")
    p_run.add_argument("--sessions-dir", default=".adt/sessions", help="Directory to persist host handoff sessions")
    p_run.add_argument("--no-save-session", action="store_true", help="Disable auto-saving host session on pause")
    p_run.add_argument("--code-changed", action="store_true", help="Mark code changed to enforce test gatekeeper")
    p_run.add_argument("--enable-test-runner", action="store_true", help="Allow controlled run_tests execution")
    p_run.add_argument("--force-retest", action="store_true", help="Bypass working-tree fingerprint test reuse")
    p_run.add_argument("--providers", default=None, help="Optional providers.yaml to enable multi-provider gateway routing")
    p_run.add_argument(
        "--gateway-strategy",
        default="gated_effective_cost",
        choices=["gated_effective_cost", "naive_cheapest"],
        help="Gateway routing strategy when --providers is set",
    )

    p_resume = sub.add_parser("resume", help="Resume a paused or interrupted host handoff session with one command")
    p_resume.add_argument("session_id", help="Session ID returned by `adt run --executor host`")
    p_resume.add_argument("--node", default=None, help="Optional explicit node_id (defaults to paused_at_node)")
    p_resume.add_argument("--summary", default=None, help="Inline host summary for the paused node")
    p_resume.add_argument("--refs", default="", help="Comma-separated referenced relative file paths")
    p_resume.add_argument("--data-json", default=None, help="Optional JSON object string for node `data`")
    p_resume.add_argument("--response-file", default=None, help="Optional JSON file containing node response")
    p_resume.add_argument("--next-files", default="", help="Comma-separated repo-relative files for the next node to read")
    p_resume.add_argument("--next-query", default=None, help="Explicit code search query for the next node")
    p_resume.add_argument("--force-retest", action="store_true", help="Force re-running tests even if working tree is unchanged")
    p_resume.add_argument("--sessions-dir", default=".adt/sessions", help="Directory of persisted host sessions")

    p_sessions = sub.add_parser("sessions", help="List persisted host handoff sessions")
    p_sessions.add_argument("--sessions-dir", default=".adt/sessions", help="Directory of persisted host sessions")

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

    p_reflect = sub.add_parser(
        "reflect",
        help="Self-review a real benchmark run JSON and decide auto_iterate vs need_user_direction",
    )
    p_reflect.add_argument("--run", required=True, help="Run JSON to self-review")
    p_reflect.add_argument("--baseline", default=None, help="Optional baseline run JSON for divergence check")
    p_reflect.add_argument("--config", default=None, help="Target YAML config (tree.yaml or providers.yaml)")
    p_reflect.add_argument("--experience", default="archive/experience_log.jsonl", help="Experience log JSONL path")

    p_evolve = sub.add_parser(
        "evolve",
        help="Run self-review -> auto-iterate clear fixes or pause with direction options -> guardrail & Experience Log",
    )
    p_evolve.add_argument("--run", required=True, help="Base run JSON to evolve from")
    p_evolve.add_argument("--config", required=True, help="Target YAML config (tree.yaml or providers.yaml)")
    p_evolve.add_argument("--suite", required=True, help="Immutable benchmark suite JSON")
    p_evolve.add_argument("--baseline", default=None, help="Optional prior baseline run JSON for divergence check")
    p_evolve.add_argument("--choose", default=None, help="Explicit option_id chosen by user after direction pause")
    p_evolve.add_argument("--out-dir", default="archive/experiments", help="Directory for candidate config & comparison")
    p_evolve.add_argument("--experience", default="archive/experience_log.jsonl", help="Experience log JSONL path")
    p_evolve.add_argument("--executor", default="local", choices=["local", "host", "api"])
    p_evolve.add_argument("--apply", action="store_true", help="Apply promoted candidate back to live config")

    p_eloop = sub.add_parser(
        "evolve-loop",
        help="Run autonomous multi-generation LLM-driven decision-tree evolution with Train/Held-Out Pareto selection",
    )
    p_eloop.add_argument("--task-dir", required=True, help="Task directory containing tree.yaml, prompts/, train.jsonl, test.jsonl, evaluator.py")
    p_eloop.add_argument("--out-dir", default="archive/auto_evolve_latest", help="Output directory for lineage.json, genomes/, champion/, EVOLUTION_REPORT.md")
    p_eloop.add_argument("--generations", type=int, default=3, help="Number of evolutionary generations")
    p_eloop.add_argument("--candidates-per-gen", type=int, default=2, help="Candidate mutations proposed per generation")
    p_eloop.add_argument("--model", default=os.environ.get("ADT_MODEL_STRONG") or os.environ.get("DEEPSEEK_MODEL", "gpt-4o-mini"), help="Default model ID")
    p_eloop.add_argument("--model-fast", default=None, help="Fast-tier model ID")
    p_eloop.add_argument("--model-balanced", default=None, help="Balanced-tier model ID")
    p_eloop.add_argument("--model-strong", default=None, help="Strong-tier model ID")
    p_eloop.add_argument("--mutator-model", default=None, help="Model ID for the LLM Reflector/Mutator (defaults to strong)")
    p_eloop.add_argument("--base-url", default=os.environ.get("ADT_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL", "https://api.openai.com/v1"), help="OpenAI-compatible base URL")
    p_eloop.add_argument("--concurrency", type=int, default=4, help="Max concurrent LLM calls during split evaluation")
    p_eloop.add_argument("--timeout-s", type=float, default=90.0, help="Per-call timeout in seconds")

    p_mem = sub.add_parser(
        "memory",
        help="Manage durable repo memories (architectural decisions, constraints, rejected approaches)",
    )
    mem_sub = p_mem.add_subparsers(dest="mem_cmd", required=True)

    p_mem_add = mem_sub.add_parser("add", help="Add or revision-update a durable repo memory")
    p_mem_add.add_argument("--repo", default=".", help="Target repository path (for namespace & git HEAD)")
    p_mem_add.add_argument("--namespace", default=None, help="Explicit memory namespace (defaults to repo name)")
    p_mem_add.add_argument("--memory-dir", default=".adt/memory", help="Directory for persisted memory files")
    p_mem_add.add_argument("--type", dest="memory_type", required=True, choices=list(VALID_MEMORY_TYPES))
    p_mem_add.add_argument("--title", required=True, help="Short memory title")
    p_mem_add.add_argument("--content", required=True, help="Durable memory content")
    p_mem_add.add_argument("--key", default=None, help="Optional semantic slug for stable upsert")
    p_mem_add.add_argument("--tags", default="", help="Comma-separated tags")
    p_mem_add.add_argument("--source-doc", default="", help="Provenance source document path or URI")
    p_mem_add.add_argument("--revision", default="", help="Provenance revision (defaults to git HEAD SHA)")
    p_mem_add.add_argument("--protected", action="store_true", help="Protect record from ordinary overwrites")
    p_mem_add.add_argument("--idempotency-key", default="", help="Idempotency key for safe retries")
    p_mem_add.add_argument("--force", action="store_true", help="Force overwrite of a protected record")

    p_mem_list = mem_sub.add_parser("list", help="List durable memories in a namespace")
    p_mem_list.add_argument("--repo", default=".", help="Target repository path")
    p_mem_list.add_argument("--namespace", default=None, help="Explicit memory namespace")
    p_mem_list.add_argument("--memory-dir", default=".adt/memory", help="Directory for persisted memory files")
    p_mem_list.add_argument("--type", dest="memory_type", default=None, choices=list(VALID_MEMORY_TYPES))
    p_mem_list.add_argument("--protected-only", action="store_true", help="Show only protected memories")

    p_mem_recall = mem_sub.add_parser("recall", help="Recall relevant memories with git-revision staleness check")
    p_mem_recall.add_argument("--repo", default=".", help="Target repository path")
    p_mem_recall.add_argument("--namespace", default=None, help="Explicit memory namespace")
    p_mem_recall.add_argument("--memory-dir", default=".adt/memory", help="Directory for persisted memory files")
    p_mem_recall.add_argument("--query", required=True, help="Task goal or query text")
    p_mem_recall.add_argument("--limit", type=int, default=5, help="Maximum memories to return")
    p_mem_recall.add_argument("--exclude-stale", action="store_true", help="Exclude revision-stale memories")

    p_mem_src = mem_sub.add_parser("by-source", help="Reverse provenance lookup by source_doc")
    p_mem_src.add_argument("--source-doc", required=True, help="Source document path or URI")
    p_mem_src.add_argument("--revision", default=None, help="Optional revision filter")
    p_mem_src.add_argument("--namespace", default=None, help="Optional namespace filter")
    p_mem_src.add_argument("--memory-dir", default=".adt/memory", help="Directory for persisted memory files")

    p_pr = sub.add_parser(
        "review-pr",
        help="Run automated PR review with secret gates, durable repo memory recall, and optional GitHub comment posting",
    )
    p_pr.add_argument("--repo", default=".", help="Target repository path")
    p_pr.add_argument("--base", default=None, help="Base git ref (e.g. origin/main)")
    p_pr.add_argument("--head", default="HEAD", help="Head git ref (default: HEAD)")
    p_pr.add_argument("--tree", default="config/tree.yaml", help="Path to tree YAML")
    p_pr.add_argument("--executor", default="auto", choices=["auto", "local", "api"])
    p_pr.add_argument("--model", default=None, help="Optional LLM model ID for PR diff review")
    p_pr.add_argument("--base-url", default=None, help="Optional OpenAI-compatible base URL")
    p_pr.add_argument("--providers", default=None, help="Optional providers.yaml for multi-provider routing")
    p_pr.add_argument(
        "--gateway-strategy",
        default="gated_effective_cost",
        choices=["gated_effective_cost", "naive_cheapest"],
    )
    p_pr.add_argument("--memory-dir", default=".adt/memory", help="Durable repo memory directory")
    p_pr.add_argument("--namespace", default=None, help="Optional explicit memory namespace")
    p_pr.add_argument("--pr-title", default="", help="Optional Pull Request title")
    p_pr.add_argument("--out", default=None, help="Optional file path to write Markdown review report")
    p_pr.add_argument("--json-out", default=None, help="Optional file path to write JSON review report")
    p_pr.add_argument("--post-comment", action="store_true", help="Post or update idempotent GitHub PR comment")
    p_pr.add_argument("--github-repo", default=None, help="GitHub repo slug 'owner/repo' (defaults to $GITHUB_REPOSITORY)")
    p_pr.add_argument("--pr-number", type=int, default=None, help="PR number (defaults to $PR_NUMBER or $GITHUB_EVENT_PATH)")
    p_pr.add_argument("--fail-on-secrets", action="store_true", help="Exit with code 2 if secret exposure is detected")


    args = parser.parse_args(argv)

    if args.cmd == "init":
        result = init_workspace(args.dir, force=bool(args.force))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "serve-mcp":
        return run_stdio_server(
            tree_path=args.tree,
            sessions_dir=args.sessions_dir,
            default_repo=args.default_repo,
        )

    if args.cmd == "run":
        tree_path = resolve_default_tree(args.tree)
        initial_responses: dict[str, dict[str, object]] = {}
        if args.executor == "host" and args.host_responses:
            initial_responses = json.loads(Path(args.host_responses).read_text(encoding="utf-8"))
        repo_path = None if args.repo.lower() == "none" else args.repo
        task_input = {
            "user_goal": args.goal,
            "repo_path": repo_path,
            "depth": args.depth,
            "code_changed": bool(args.code_changed),
            "enable_test_runner": bool(args.enable_test_runner),
            "force_retest": bool(args.force_retest),
        }
        if args.executor == "host" and args.handoff_mode == "step" and not args.no_save_session:
            store = HostSessionStore(args.sessions_dir)
            rec, state = asyncio.run(
                store.start(
                    tree_path,
                    task_input,
                    host_responses=initial_responses,
                )
            )
            payload = state.to_dict()
            payload["session_id"] = rec["session_id"]
            payload["session_status"] = rec["status"]
            payload["artifacts_dir"] = rec["artifacts_dir"]
            payload["resume_hint"] = build_resume_hint(rec["session_id"], state.paused_at_node)
        else:
            executor = _build_executor(
                args.executor,
                args.handoff_mode,
                args.host_responses,
                providers_path=args.providers,
                gateway_strategy=args.gateway_strategy,
            )
            engine = BehaviorTreeEngine.from_yaml(tree_path, executor=executor)
            state = asyncio.run(engine.run(task_input))
            payload = state.to_dict()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "resume":
        store = HostSessionStore(args.sessions_dir)
        node_resp = None
        if args.response_file:
            node_resp = json.loads(Path(args.response_file).read_text(encoding="utf-8"))
        elif args.summary is not None:
            refs = [r.strip() for r in args.refs.split(",") if r.strip()]
            data_obj = json.loads(args.data_json) if args.data_json else {}
            node_resp = {
                "summary": args.summary,
                "referenced_files": refs,
                "data": data_obj,
            }
        next_files = [f.strip() for f in args.next_files.split(",") if f.strip()] or None
        rec, state = asyncio.run(
            store.resume(
                args.session_id,
                node_response=node_resp,
                node_id=args.node,
                next_files=next_files,
                next_query=args.next_query,
                force_retest=bool(args.force_retest),
            )
        )
        payload = state.to_dict()
        payload["session_id"] = rec["session_id"]
        payload["session_status"] = rec["status"]
        payload["completed_nodes"] = rec["completed_nodes"]
        payload["artifacts_dir"] = rec["artifacts_dir"]
        payload["resume_hint"] = build_resume_hint(rec["session_id"], state.paused_at_node)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "sessions":
        store = HostSessionStore(args.sessions_dir)
        print(json.dumps({"sessions": store.list_sessions()}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "bench":
        report = asyncio.run(
            run_benchmark_suite(
                tree_path=resolve_default_tree(args.tree),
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

    if args.cmd == "reflect":
        report = reflect_on_run(
            run_path=args.run,
            baseline_path=args.baseline,
            config_path=args.config,
            experience_log_path=args.experience,
        )
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "evolve":
        result = asyncio.run(
            run_evolution_cycle(
                run_path=args.run,
                config_path=args.config,
                benchmark_path=args.suite,
                baseline_path=args.baseline,
                chosen_option_id=args.choose,
                out_dir=args.out_dir,
                experience_log_path=args.experience,
                executor=_build_executor(args.executor),
                apply_live=args.apply,
            )
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "evolve-loop":
        api_key = os.environ.get("ADT_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        if not api_key:
            raise RuntimeError("API key required: export ADT_API_KEY (or DEEPSEEK_API_KEY / OPENAI_API_KEY)")
        tiers = {
            "fast": args.model_fast or args.model,
            "balanced": args.model_balanced or args.model,
            "strong": args.model_strong or args.model,
        }
        mut_model = args.mutator_model or tiers["strong"]
        lineage = asyncio.run(
            run_evolution_loop(
                task_dir=args.task_dir,
                out_dir=args.out_dir,
                generations=args.generations,
                candidates_per_gen=args.candidates_per_gen,
                tier_models=tiers,
                mutator_model=mut_model,
                api_key=api_key,
                base_url=args.base_url,
                concurrency=args.concurrency,
                timeout_s=args.timeout_s,
            )
        )
        summary_out = {
            "task_name": lineage["task_name"],
            "final_champion_id": lineage["final_champion_id"],
            "champion_dir": lineage["champion_dir"],
            "report_md": str(Path(args.out_dir) / "EVOLUTION_REPORT.md"),
            "champion_curve": [
                {
                    "gen": c["generation"],
                    "genome_id": c["genome_id"],
                    "train_score": c["train_summary"]["avg_score"],
                    "test_score": c["test_summary"]["avg_score"],
                    "test_pass_rate": c["test_summary"]["pass_rate"],
                    "total_tokens": c["train_summary"]["total_tokens"] + c["test_summary"]["total_tokens"],
                    "overfit_warning": c["overfit_warning"],
                }
                for c in lineage["champion_history"]
            ],
        }
        print(json.dumps(summary_out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "memory":
        store = RepoMemoryStore(args.memory_dir)
        if args.mem_cmd == "add":
            ns = args.namespace or RepoMemoryStore.derive_namespace(args.repo)
            rev = args.revision or git_head_sha(args.repo)
            tags = [t.strip() for t in args.tags.split(",") if t.strip()]
            try:
                rec, action = store.upsert(
                    namespace=ns,
                    memory_type=args.memory_type,
                    title=args.title,
                    content=args.content,
                    key=args.key,
                    tags=tags,
                    protected=bool(args.protected),
                    source_doc=args.source_doc,
                    revision=rev,
                    idempotency_key=args.idempotency_key,
                    force=bool(args.force),
                    on_protected="block",
                )
            except MemoryProtectionError as exc:
                print(json.dumps({"action": "blocked_protected", "error": str(exc)}, ensure_ascii=False, indent=2))
                return 2
            print(json.dumps({"action": action, "memory": rec}, ensure_ascii=False, indent=2))
            return 0 if action != "blocked_protected" else 2

        if args.mem_cmd == "list":
            ns = args.namespace or RepoMemoryStore.derive_namespace(args.repo)
            items = store.list_memories(
                namespace=ns,
                memory_type=args.memory_type,
                protected_only=bool(args.protected_only),
            )
            print(json.dumps({"namespace": ns, "count": len(items), "memories": items}, ensure_ascii=False, indent=2))
            return 0

        if args.mem_cmd == "recall":
            ns = args.namespace or RepoMemoryStore.derive_namespace(args.repo)
            cur_rev = git_head_sha(args.repo)
            items = store.recall(
                args.query,
                namespace=ns,
                current_revision=cur_rev,
                limit=args.limit,
                include_stale=not bool(args.exclude_stale),
            )
            print(
                json.dumps(
                    {"namespace": ns, "current_revision": cur_rev, "count": len(items), "memories": items},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.mem_cmd == "by-source":
            items = store.query_by_source(
                args.source_doc,
                namespace=args.namespace,
                revision=args.revision,
            )
            print(json.dumps({"source_doc": args.source_doc, "count": len(items), "memories": items}, ensure_ascii=False, indent=2))
            return 0

    if args.cmd == "review-pr":
        result = asyncio.run(
            review_pr(
                repo_path=args.repo,
                base_ref=args.base,
                head_ref=args.head,
                tree_path=args.tree,
                executor_mode=args.executor,
                model=args.model,
                base_url=args.base_url,
                memory_dir=args.memory_dir,
                namespace=args.namespace,
                pr_title=args.pr_title,
            )
        )
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(result["markdown"], encoding="utf-8")
        if args.json_out:
            json_path = Path(args.json_out)
            json_path.parent.mkdir(parents=True, exist_ok=True)
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.post_comment:
            repo_slug = args.github_repo or os.environ.get("GITHUB_REPOSITORY", "")
            pr_num = resolve_github_pr_number(explicit_pr_number=args.pr_number)
            token = os.environ.get("GITHUB_TOKEN", "")
            if not repo_slug or pr_num is None or not token:
                print(
                    json.dumps(
                        {
                            "error": "Missing --github-repo/$GITHUB_REPOSITORY, --pr-number/$GITHUB_EVENT_PATH, or $GITHUB_TOKEN for --post-comment"
                        },
                        ensure_ascii=False,
                    )
                )
                return 2
            comment_res = post_github_pr_comment(repo_slug, pr_num, result["markdown"], token)
            result["github_comment"] = comment_res
        print(result["markdown"])
        if args.fail_on_secrets and result.get("security_blocked"):
            return 2
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
