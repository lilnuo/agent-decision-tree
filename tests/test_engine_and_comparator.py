"""Unit tests for zero-dependency YAML loader, safe expr, behavior tree engine, executors, and comparator."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from adt.engine.state import RepoCache
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.benchmark import run_benchmark_suite
from adt.evolution.comparator import generate_comparison_markdown
from adt.executors.host_bridge import HostBridgeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.utils.expr import eval_condition
from adt.utils.yaml_loader import load_yaml_file

REPO_ROOT = Path(__file__).resolve().parents[1]
TREE_YAML = REPO_ROOT / "config" / "tree.yaml"
BENCH_JSON = REPO_ROOT / "benchmarks" / "analyze_v1.json"


class TestAgentDecisionTree(unittest.TestCase):
    def test_yaml_loader_parses_real_tree_config(self) -> None:
        cfg = load_yaml_file(TREE_YAML)
        self.assertEqual(cfg["version"], "0.1.1")
        self.assertEqual(cfg["parent_version"], "0.1.0")
        self.assertEqual(cfg["settings"]["evolution"]["max_latency_regression_pct"], 20)
        self.assertTrue(cfg["settings"]["evolution"]["single_layer_per_iteration"])
        self.assertEqual(len(cfg["root"]["fast_rules"]), 2)
        self.assertIn("branch_analyze", cfg["branches"])
        self.assertEqual(cfg["branches"]["branch_analyze"]["type"], "sequence")

    def test_safe_expr_evaluator(self) -> None:
        ctx = {"intent": "fix_bug", "has_repo_path": False, "depth": "deep"}
        self.assertTrue(eval_condition("intent in ['implement', 'refactor', 'fix_bug']", ctx))
        self.assertTrue(eval_condition("depth in ['medium', 'deep'] and not has_repo_path", ctx))
        self.assertFalse(eval_condition("intent == 'learn_concept'", ctx))

    def test_fast_path_routing_and_zero_llm_calls(self) -> None:
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=LocalDeterministicExecutor())
        state = asyncio.run(engine.run({"user_goal": "Traceback: ValueError in parser", "repo_path": str(REPO_ROOT)}))
        self.assertEqual(state.route_source, "fast_rule")
        self.assertEqual(state.route_target, "fast_path_debug")
        self.assertTrue(state.gatekeeper_passed)
        self.assertEqual(state.total_llm_calls, 0)
        self.assertIsNone(state.total_tokens_used)

    def test_parallel_fallback_and_repo_cache(self) -> None:
        cache = RepoCache()
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=LocalDeterministicExecutor(), repo_cache=cache)
        # First run: simulate code_reader failure -> must recover via code_reader_lite fallback
        s1 = asyncio.run(
            engine.run(
                {
                    "user_goal": "分析这个仓库结构并精读源码",
                    "repo_path": str(REPO_ROOT),
                    "depth": "medium",
                    "simulate_fail_nodes": ["code_reader"],
                }
            )
        )
        self.assertEqual(s1.route_target, "branch_analyze")
        self.assertIn("dep_scanner", s1.route_path)
        self.assertIn("code_reader_lite", s1.route_path)
        self.assertTrue(s1.gatekeeper_passed)
        self.assertEqual(s1.cache_hits, 0)

        # Second run on same repo commit: repo_mapper must hit cache
        s2 = asyncio.run(
            engine.run(
                {
                    "user_goal": "再次分析项目入口",
                    "repo_path": str(REPO_ROOT),
                    "depth": "medium",
                }
            )
        )
        self.assertGreaterEqual(s2.cache_hits, 1)
        self.assertIn("repo_mapper(cached)", s2.route_path)

    def test_host_bridge_executor_handoff_and_ingest(self) -> None:
        # Without pre-supplied host response -> emits handoff packet with verified tool facts
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=HostBridgeExecutor())
        s1 = asyncio.run(engine.run({"user_goal": "分析项目目录结构", "repo_path": str(REPO_ROOT), "depth": "shallow"}))
        self.assertTrue(any(o.get("status") == "handoff_required" for o in s1.agent_outputs))
        self.assertIn("dep_scanner", s1.blackboard)

        # With host-supplied response referencing a REAL file -> gatekeeper passes
        bridge = HostBridgeExecutor(
            host_responses={
                "repo_mapper": {
                    "summary": "Host model mapped repository layout.",
                    "referenced_files": ["README.md", "config/tree.yaml"],
                    "tokens_used": None,
                }
            }
        )
        engine2 = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=bridge)
        s2 = asyncio.run(engine2.run({"user_goal": "分析项目目录结构", "repo_path": str(REPO_ROOT), "depth": "shallow"}))
        self.assertTrue(s2.gatekeeper_passed)
        self.assertEqual(s2.blackboard["referenced_files_valid_rate"], 1.0)

    def test_gatekeeper_catches_hallucinated_file_reference(self) -> None:
        bridge = HostBridgeExecutor(
            host_responses={
                "repo_mapper": {
                    "summary": "Hallucinated path test",
                    "referenced_files": ["non_existent_file_xyz.py"],
                }
            }
        )
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=bridge)
        s = asyncio.run(engine.run({"user_goal": "分析项目", "repo_path": str(REPO_ROOT), "depth": "shallow"}))
        self.assertFalse(s.gatekeeper_passed)
        self.assertEqual(s.retries, 2)
        self.assertTrue(any("missing path" in msg for msg in s.gatekeeper_issues))

    def test_benchmark_and_no_fabrication_comparator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            run_a = tmp_dir / "run_a.json"
            run_b = tmp_dir / "run_b.json"
            cmp_md = tmp_dir / "compare.md"

            rep_a = asyncio.run(run_benchmark_suite(TREE_YAML, BENCH_JSON, output_path=run_a, repo_root=REPO_ROOT))
            rep_b = asyncio.run(run_benchmark_suite(TREE_YAML, BENCH_JSON, output_path=run_b, repo_root=REPO_ROOT))
            self.assertEqual(rep_a["summary"]["task_count"], 6)
            self.assertIsNone(rep_a["summary"]["avg_tokens_used"])
            self.assertIsNone(rep_b["summary"]["soft_quality_score"])

            md = generate_comparison_markdown(run_a, run_b, TREE_YAML, TREE_YAML, output_md_path=cmp_md)
            self.assertIn("`N/A`（未实测）", md)
            self.assertTrue(cmp_md.exists())
            loaded = json.loads(run_a.read_text(encoding="utf-8"))
            self.assertEqual(loaded["benchmark_suite"], "analyze_v1")


if __name__ == "__main__":
    unittest.main()
