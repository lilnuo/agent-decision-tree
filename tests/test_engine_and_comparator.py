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

    def test_iss001_002_003_go_repo_stack_entrypoints_and_auto_context(self) -> None:
        go_fixture = REPO_ROOT / "tests" / "fixtures" / "mini_go_repo"
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=LocalDeterministicExecutor())
        state = asyncio.run(
            engine.run(
                {
                    "user_goal": "对这个 Go 项目做深度架构分析并梳理核心入口",
                    "repo_path": str(go_fixture),
                    "depth": "deep",
                }
            )
        )
        dep = state.blackboard["dep_scanner"]
        self.assertIn("Go", dep["scan_manifests"]["detected_stack"])
        self.assertEqual(dep["scan_manifests"]["primary_language"], "Go")
        self.assertIn("main.go", dep["detect_entrypoints"]["code_entrypoints"])
        self.assertIn("server/main.go", dep["detect_entrypoints"]["code_entrypoints"])

        cr_data = state.blackboard["code_reader"]["data"]
        self.assertTrue(cr_data["source_files_read"])
        self.assertGreater(cr_data["symbol_hits"], 0)
        self.assertTrue(state.gatekeeper_passed)

    def test_iss004_host_bridge_step_handoff_and_resume(self) -> None:
        go_fixture = REPO_ROOT / "tests" / "fixtures" / "mini_go_repo"
        # Step 1: pauses at repo_mapper (does NOT blindly march into code_reader / auditor)
        e1 = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=HostBridgeExecutor(step_mode=True))
        s1 = asyncio.run(e1.run({"user_goal": "分析项目架构", "repo_path": str(go_fixture), "depth": "deep"}))
        self.assertEqual(s1.paused_at_node, "repo_mapper")
        self.assertNotIn("code_reader", s1.route_path)
        self.assertNotIn("auditor", s1.route_path)

        # Step 2: supply repo_mapper response -> advances and pauses at code_reader WITH repo_mapper in upstream_blackboard
        responses = {
            "repo_mapper": {
                "summary": "Go CLI + HTTP server layout verified.",
                "referenced_files": ["go.mod", "main.go", "server/main.go"],
            }
        }
        e2 = BehaviorTreeEngine.from_yaml(
            TREE_YAML, executor=HostBridgeExecutor(host_responses=responses, step_mode=True)
        )
        s2 = asyncio.run(e2.run({"user_goal": "分析项目架构", "repo_path": str(go_fixture), "depth": "deep"}))
        self.assertEqual(s2.paused_at_node, "code_reader")
        self.assertIsNotNone(s2.pending_handoff)
        self.assertIn("repo_mapper", s2.pending_handoff["upstream_blackboard"])
        # And code_reader handoff packet automatically includes real Go source code & key symbols!
        facts = s2.pending_handoff["verified_tool_facts"]
        self.assertTrue(facts["read_file"]["source_files_read"])
        self.assertGreater(len(facts["search_code"]["hits"]), 0)

    def test_iss005_006_tool_cache_and_aux_entrypoint_demotion(self) -> None:
        from adt.tools.repo_tools import detect_entrypoints, read_entrypoints_bundle

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.go").write_text("package main\nfunc main(){}\n", encoding="utf-8")
            (root / "core").mkdir()
            (root / "core" / "service.go").write_text("package core\nfunc Run(){}\n", encoding="utf-8")
            (root / "tools" / "diag").mkdir(parents=True)
            (root / "tools" / "diag" / "main.go").write_text("package main\nfunc main(){}\n", encoding="utf-8")

            ep = detect_entrypoints(root)
            self.assertEqual(ep["code_entrypoints"][0], "main.go")
            self.assertEqual(ep["code_entrypoints"][-1], "tools/diag/main.go")

            from adt.tools.repo_tools import list_dir

            bundle = read_entrypoints_bundle(root, candidate_paths=ep["code_entrypoints"], max_files=2, listing=list_dir(root))
            # Should prefer core/service.go over tools/diag/main.go when filling top 2 source files
            self.assertEqual(bundle["source_files_read"], ["main.go", "core/service.go"])

    def test_iss008_009_web_entrypoints_and_bundle_demotion(self) -> None:
        web_fixture = REPO_ROOT / "tests" / "fixtures" / "mini_web_repo"
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=LocalDeterministicExecutor())
        state = asyncio.run(
            engine.run(
                {
                    "user_goal": "对这个前端项目做深度架构分析并梳理入口与核心逻辑",
                    "repo_path": str(web_fixture),
                    "depth": "deep",
                }
            )
        )
        dep = state.blackboard["dep_scanner"]
        self.assertIn("JavaScript", dep["scan_manifests"]["detected_stack"])
        self.assertIn("HTML", dep["scan_manifests"]["detected_stack"])
        self.assertEqual(dep["scan_manifests"]["primary_language"], "JavaScript")
        self.assertIn("index.html", dep["detect_entrypoints"]["code_entrypoints"])
        self.assertIn("app.js", dep["detect_entrypoints"]["code_entrypoints"])

        cr_data = state.blackboard["code_reader"]["data"]
        top_sources = cr_data["source_files_read"]
        self.assertIn("app.js", top_sources)
        self.assertIn("coop.js", top_sources)
        self.assertNotIn("bundle.js", top_sources)
        self.assertNotIn("vendor.min.js", top_sources)
        self.assertTrue(state.gatekeeper_passed)


if __name__ == "__main__":
    unittest.main()
