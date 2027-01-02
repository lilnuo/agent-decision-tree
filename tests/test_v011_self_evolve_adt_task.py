"""Unit tests validating examples/self_evolve_adt integrity, routing accuracy, and deterministic evaluator."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.engine.state import TaskState  # noqa: E402
from adt.engine.tree_engine import BehaviorTreeEngine, infer_signals  # noqa: E402
from adt.evolution.auto_evolve import (  # noqa: E402
    TreeGenome,
    load_evaluator_fn,
    load_jsonl,
    validate_genome,
)

SELF_DIR = ROOT / "examples" / "self_evolve_adt"


class TestV011SelfEvolveAdtTask(unittest.TestCase):
    def test_dataset_integrity_existing_files_and_routing(self) -> None:
        train = load_jsonl(SELF_DIR / "train.jsonl")
        test = load_jsonl(SELF_DIR / "test.jsonl")
        self.assertEqual(len(train), 12)
        self.assertEqual(len(test), 8)

        train_ids = {r["id"] for r in train}
        test_ids = {r["id"] for r in test}
        self.assertEqual(len(train_ids), 12)
        self.assertEqual(len(test_ids), 8)
        self.assertEqual(train_ids & test_ids, set())

        train_goals = {r["user_goal"] for r in train}
        test_goals = {r["user_goal"] for r in test}
        self.assertEqual(train_goals & test_goals, set())

        gen0 = TreeGenome.load(SELF_DIR)
        ok, reason = validate_genome(gen0, sample_task=train[0])
        self.assertTrue(ok, reason)
        self.assertEqual(len(gen0.prompts), 7)

        engine = BehaviorTreeEngine.from_yaml(SELF_DIR / "tree.yaml")
        for row in train + test:
            self.assertEqual(row["repo_path"], ".", row["id"])
            for fp in row["expected_files"]:
                self.assertTrue((ROOT / fp).is_file(), f"{row['id']} missing file on disk: {fp}")
            _, target, _ = engine._route(infer_signals(row))
            self.assertEqual(
                target,
                row["expected_branch"],
                f"{row['id']} misrouted: got={target!r}, want={row['expected_branch']!r}, goal={row['user_goal']!r}",
            )

    def test_evaluator_scores_exact_partial_and_hallucinated_refs(self) -> None:
        ev_fn = load_evaluator_fn(SELF_DIR / "evaluator.py")
        task = {
            "id": "t1",
            "expected_branch": "branch_analyze",
            "expected_files": ["src/adt/engine/tree_engine.py", "src/adt/engine/gatekeeper.py"],
        }

        exact_state = TaskState(
            task_id="t1",
            tree_version="0.1.1",
            executor_mode="sim",
            user_goal="trace",
            route_target="branch_analyze",
            gatekeeper_passed=True,
            agent_outputs=[
                {
                    "node_id": "code_reader",
                    "node_type": "agent",
                    "referenced_files": ["./src/adt/engine/tree_engine.py", "src/adt/engine/gatekeeper.py"],
                }
            ],
        )
        r_exact = ev_fn(task, exact_state)
        self.assertEqual(r_exact["score"], 1.0)
        self.assertTrue(r_exact["passed"])

        partial_state = TaskState(
            task_id="t1",
            tree_version="0.1.1",
            executor_mode="sim",
            user_goal="trace",
            route_target="branch_analyze",
            gatekeeper_passed=True,
            agent_outputs=[
                {
                    "node_id": "code_reader",
                    "node_type": "agent",
                    "referenced_files": ["src/adt/engine/tree_engine.py", "src/adt/noise_a.py", "src/adt/noise_b.py"],
                }
            ],
        )
        r_partial = ev_fn(task, partial_state)
        self.assertFalse(r_partial["passed"])
        self.assertLess(r_partial["score"], 0.8)
        self.assertIn("missing expected_files", r_partial["feedback"])
        self.assertIn("noisy extra files", r_partial["feedback"])

        bad_state = TaskState(
            task_id="t1",
            tree_version="0.1.1",
            executor_mode="sim",
            user_goal="trace",
            route_target="branch_build_fix",
            gatekeeper_passed=False,
            gatekeeper_issues=["nonexistent.py"],
            agent_outputs=[],
        )
        r_bad = ev_fn(task, bad_state)
        self.assertEqual(r_bad["score"], 0.0)
        self.assertFalse(r_bad["passed"])

    def test_infer_signals_does_not_hijack_chinese_exception_noun(self) -> None:
        engine = BehaviorTreeEngine.from_yaml(SELF_DIR / "tree.yaml")

        audit_goal = "审计原生 MCP stdio JSON-RPC 2.0 服务端如何分发工具请求并隔离单次工具异常"
        audit_sig = infer_signals({"user_goal": audit_goal, "repo_path": "."})
        self.assertFalse(audit_sig["has_traceback"])
        _, audit_target, _ = engine._route(audit_sig)
        self.assertEqual(audit_target, "branch_analyze")

        fix_goal = "修复工作区指纹单测复用机制在未跟踪文件变更或异常退出时漏失效的 bug，给出补丁方案"
        fix_sig = infer_signals({"user_goal": fix_goal, "repo_path": "."})
        self.assertFalse(fix_sig["has_traceback"])
        _, fix_target, _ = engine._route(fix_sig)
        self.assertEqual(fix_target, "branch_build_fix")

        for tb_goal in (
            "Traceback: ValueError in parser",
            "TypeError: cannot unpack non-iterable NoneType",
            "帮我排查这个报错: ConnectionResetError: reset by peer",
            "异常堆栈显示死锁",
        ):
            tb_sig = infer_signals({"user_goal": tb_goal, "repo_path": "."})
            self.assertTrue(tb_sig["has_traceback"], tb_goal)
            _, tb_target, _ = engine._route(tb_sig)
            self.assertEqual(tb_target, "fast_path_debug", tb_goal)


if __name__ == "__main__":
    unittest.main()
