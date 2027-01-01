"""Unit tests for v0.7.1 strong-baseline Pareto evolution task & bilingual README links."""

from __future__ import annotations

import asyncio
from pathlib import Path
import unittest

from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.auto_evolve import TreeGenome, load_evaluator_fn, load_jsonl, validate_genome
from adt.executors.local_deterministic import LocalDeterministicExecutor


REPO_ROOT = Path(__file__).resolve().parents[1]
STRONG_DIR = REPO_ROOT / "examples" / "issue_triage_strong_baseline"


class TestV071StrongBaselineAndReadme(unittest.TestCase):
    def test_strong_baseline_genome_loads_validates_and_executes_cleanly(self) -> None:
        self.assertTrue((STRONG_DIR / "tree.yaml").is_file())
        self.assertTrue((STRONG_DIR / "evaluator.py").is_file())
        self.assertTrue((STRONG_DIR / "train.jsonl").is_file())
        self.assertTrue((STRONG_DIR / "test.jsonl").is_file())

        genome = TreeGenome.load(STRONG_DIR)
        self.assertEqual(genome.genome_id, "gen-0")
        # All 3 stages in Gen 0 strong baseline must have detailed human SOPs
        for node_id in ("classifier", "policy_verifier", "severity_assessor"):
            self.assertIn(node_id, genome.prompts)
            self.assertGreater(len(genome.prompts[node_id]), 200)

        train_tasks = load_jsonl(STRONG_DIR / "train.jsonl")
        test_tasks = load_jsonl(STRONG_DIR / "test.jsonl")
        self.assertEqual(len(train_tasks), 30)
        self.assertEqual(len(test_tasks), 20)
        # Strict train/test isolation: zero overlapping IDs or user_goal strings
        self.assertFalse({t["id"] for t in train_tasks} & {t["id"] for t in test_tasks})
        self.assertFalse({t["user_goal"] for t in train_tasks} & {t["user_goal"] for t in test_tasks})

        ok, reason = validate_genome(genome, sample_task=train_tasks[0])
        self.assertTrue(ok, reason)

        # Smoke run through BehaviorTreeEngine + evaluator
        evaluator = load_evaluator_fn(STRONG_DIR / "evaluator.py")
        eng = BehaviorTreeEngine.from_yaml(STRONG_DIR / "tree.yaml", executor=LocalDeterministicExecutor())
        state = asyncio.run(eng.run({"user_goal": train_tasks[0]["user_goal"], "repo_path": None}))
        ev = evaluator(train_tasks[0], state)
        self.assertIn("score", ev)
        self.assertIn("passed", ev)
        self.assertIn("feedback", ev)

    def test_bilingual_readme_cross_links_exist(self) -> None:
        en_readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        cn_readme = (REPO_ROOT / "README_CN.md").read_text(encoding="utf-8")
        self.assertIn("README_CN.md", en_readme)
        self.assertIn("README.md", cn_readme)
        self.assertIn("examples/issue_triage_strong_baseline", en_readme)
        self.assertIn("examples/issue_triage_strong_baseline", cn_readme)


if __name__ == "__main__":
    unittest.main()
