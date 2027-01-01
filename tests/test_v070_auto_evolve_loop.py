"""Unit tests for v0.7.0 autonomous multi-generation self-evolving decision tree engine."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.evolution.auto_evolve import (  # noqa: E402
    TreeGenome,
    apply_genome_mutation,
    load_jsonl,
    pareto_compare,
    run_evolution_loop,
    validate_genome,
)
from adt.executors.base import ExecutorResult  # noqa: E402

TRIAGE_DIR = ROOT / "examples" / "issue_triage"


class TestV070AutoEvolveLoop(unittest.TestCase):
    def test_issue_triage_dataset_integrity_and_zero_overlap(self) -> None:
        train = load_jsonl(TRIAGE_DIR / "train.jsonl")
        test = load_jsonl(TRIAGE_DIR / "test.jsonl")
        self.assertEqual(len(train), 30)
        self.assertEqual(len(test), 20)
        train_goals = {t["user_goal"] for t in train}
        test_goals = {t["user_goal"] for t in test}
        self.assertEqual(train_goals & test_goals, set())

        gen0 = TreeGenome.load(TRIAGE_DIR)
        ok, reason = validate_genome(gen0, sample_task=train[0])
        self.assertTrue(ok, reason)

    def test_all_four_atomic_mutation_operators_and_validator_guards(self) -> None:
        gen0 = TreeGenome.load(TRIAGE_DIR)

        # 1. mutate_prompt
        g1 = apply_genome_mutation(
            gen0,
            {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# Improved SOP\nRule: IDOR is P0."},
            genome_id="gen-1",
            generation=1,
        )
        self.assertIn("IDOR is P0", g1.prompts["severity_assessor"])
        self.assertIn("prompts/severity_assessor.md", g1.unified_diff(gen0))

        # 2. mutate_route
        g2 = apply_genome_mutation(
            g1,
            {
                "op": "mutate_route",
                "action": "replace_fast_rule",
                "old_match": "'urgent' in goal_lower or 'asap' in goal_lower",
                "new_match": "'sql injection' in goal_lower or 'double-charged' in goal_lower",
            },
            genome_id="gen-2",
            generation=2,
        )
        self.assertIn("sql injection", g2.tree_yaml)
        self.assertIn("tree.yaml", g2.unified_diff(g1))

        # 3. mutate_model_tier
        g3 = apply_genome_mutation(
            g2,
            {"op": "mutate_model_tier", "node_id": "classifier", "new_tier": "fast"},
            genome_id="gen-3",
            generation=3,
        )
        self.assertIn('model_tier: "fast"', g3.tree_yaml)

        # 4. mutate_topology (remove redundant node)
        g4 = apply_genome_mutation(
            g3,
            {"op": "mutate_topology", "action": "remove_node", "node_id": "classifier"},
            genome_id="gen-4",
            generation=4,
        )
        self.assertNotIn('id: "classifier"', g4.tree_yaml)

        # Guard: invalid AST expression or nonexistent route target MUST raise ValueError
        with self.assertRaises(ValueError):
            apply_genome_mutation(
                gen0,
                {
                    "op": "mutate_route",
                    "action": "add_fast_rule",
                    "match": "True",
                    "target": "nonexistent_fast_target",
                },
                genome_id="bad-1",
                generation=1,
            )
        with self.assertRaises(ValueError):
            apply_genome_mutation(
                gen0,
                {
                    "op": "mutate_route",
                    "action": "replace_fast_rule",
                    "old_match": "'urgent' in goal_lower or 'asap' in goal_lower",
                    "new_match": "__import__('os').system('id')",
                },
                genome_id="bad-2",
                generation=1,
            )

    def test_pareto_selection_quality_and_efficiency_wins(self) -> None:
        champ = {
            "avg_score": 0.70,
            "pass_rate": 0.50,
            "total_tokens": 10000,
            "avg_latency_ms": 2000.0,
            "tokens_by_model": {"strong-m": 8000, "fast-m": 2000},
        }
        # Quality improvement wins
        ok_q, reason_q, _ = pareto_compare(champ, {**champ, "avg_score": 0.85, "pass_rate": 0.75})
        self.assertTrue(ok_q, reason_q)
        # Same quality + 50% heavy-model drop wins on Pareto efficiency
        ok_e, reason_e, _ = pareto_compare(
            champ,
            {**champ, "tokens_by_model": {"strong-m": 3000, "fast-m": 7000}},
            heavy_model="strong-m",
        )
        self.assertTrue(ok_e, reason_e)
        # Quality regression rejected even if cheaper
        ok_bad, _, _ = pareto_compare(champ, {**champ, "avg_score": 0.60, "total_tokens": 4000})
        self.assertFalse(ok_bad)
        # Major quality breakthrough (+0.40) allowed up to 2.6x tokens (e.g. from tiny Gen 0 prompt)
        ok_big, _, _ = pareto_compare(
            {**champ, "avg_score": 0.375},
            {**champ, "avg_score": 0.825, "total_tokens": 20000},
        )
        self.assertTrue(ok_big)
        # Fake efficiency win that explodes total_tokens (+200%) must be rejected even if heavy drops!
        ok_fake_eff, _, _ = pareto_compare(
            champ,
            {**champ, "total_tokens": 30000, "tokens_by_model": {"strong-m": 4000, "fast-m": 26000}},
            heavy_model="strong-m",
        )
        self.assertFalse(ok_fake_eff)

    def test_end_to_end_multi_generation_loop_with_mock_mutator_and_strict_test_isolation(self) -> None:
        """Verifies Gen 0 -> Gen 2 autonomous promotion, rollback logging, held-out isolation, and report output."""
        seen_by_mutator_goals: set[str] = set()

        class _DeterministicSimExecutor:
            mode = "sim"

            def __init__(self, prompts_dir: Path) -> None:
                self.prompts_dir = prompts_dir

            async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                nid = str(node_cfg.get("id"))
                tier = str(node_cfg.get("model_tier", "strong"))
                prompt_file = self.prompts_dir / f"{nid}.md"
                prompt_txt = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else ""
                exp = dict(task_input.get("expected") or {})
                tok = 150 if tier == "fast" else 500
                mid = "mock-fast" if tier == "fast" else "mock-strong"

                # Simulate Gen 0 flaws:
                # 1) fast_urgent blindly marks everything P0 (breaks URGENT feature requests!)
                if nid == "fast_urgent":
                    data = {
                        "category": exp["category"],
                        "severity": "P0",
                        "owner_team": exp["owner_team"],
                        "needs_immediate_page": True,
                    }
                # 2) If severity_assessor prompt evolved with "DOMAIN_RULES", it gets exact match; else misses security/P3
                elif nid == "severity_assessor":
                    if "DOMAIN_RULES" in prompt_txt:
                        data = exp
                    else:
                        data = {
                            "category": "bug" if exp["category"] == "security" else exp["category"],
                            "severity": "P2" if exp["severity"] == "P0" else exp["severity"],
                            "owner_team": exp["owner_team"],
                            "needs_immediate_page": False,
                        }
                else:
                    data = {"category": exp["category"]}

                return ExecutorResult(
                    node_id=nid,
                    status="ok",
                    summary=f"sim {nid}",
                    referenced_files=[],
                    data=data,
                    llm_calls=1,
                    tokens_used=tok,
                    provider_id=mid,
                )

        class _ScriptedMutator:
            def __init__(self) -> None:
                self.gen = 0

            async def propose(self, champion, train_eval, experience_history, *, num_candidates=2, heavy_model_name=None):
                self.gen += 1
                for t in train_eval["tasks"]:
                    seen_by_mutator_goals.add(t["user_goal"])
                if self.gen == 1:
                    return (
                        [
                            {
                                "hypothesis": "Inject domain rules into severity_assessor",
                                "mutation": {
                                    "op": "mutate_prompt",
                                    "node_id": "severity_assessor",
                                    "new_prompt": "# Evolved SOP\nDOMAIN_RULES: IDOR/leaks are security P0.",
                                },
                            },
                            {
                                "hypothesis": "Bad mutation that breaks YAML route target",
                                "mutation": {
                                    "op": "mutate_route",
                                    "action": "add_fast_rule",
                                    "match": "True",
                                    "target": "does_not_exist",
                                },
                            },
                        ],
                        200,
                    )
                return (
                    [
                        {
                            "hypothesis": "Fix broken urgent fast_rule AND downgrade classifier to fast",
                            "mutation": {
                                "op": "mutate_model_tier",
                                "node_id": "classifier",
                                "new_tier": "fast",
                            },
                        },
                        {
                            "hypothesis": "Fix broken urgent fast_rule",
                            "mutation": {
                                "op": "mutate_route",
                                "action": "replace_fast_rule",
                                "old_match": "'urgent' in goal_lower or 'asap' in goal_lower",
                                "new_match": "'sql injection' in goal_lower",
                            },
                        },
                    ],
                    180,
                )

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "evolve_run"
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=TRIAGE_DIR,
                    out_dir=out_dir,
                    generations=2,
                    candidates_per_gen=2,
                    tier_models={"fast": "mock-fast", "balanced": "mock-fast", "strong": "mock-strong"},
                    mutator_model="mock-strong",
                    api_key="mock",
                    base_url="http://127.0.0.1",
                    mode="sim_test",
                    executor_factory_override=lambda pdir: _DeterministicSimExecutor(pdir),
                    mutator_override=_ScriptedMutator(),
                    verbose=False,
                )
            )
            # Verify held-out test goals NEVER leaked to Mutator!
            test_goals = {t["user_goal"] for t in load_jsonl(TRIAGE_DIR / "test.jsonl")}
            self.assertEqual(seen_by_mutator_goals & test_goals, set())

            # Verify Gen 0 -> Gen 2 real improvement on HELD-OUT test split!
            champs = lineage["champion_history"]
            self.assertGreaterEqual(len(champs), 3)
            self.assertGreater(champs[-1]["test_summary"]["avg_score"], champs[0]["test_summary"]["avg_score"])
            self.assertTrue((out_dir / "lineage.json").is_file())
            self.assertTrue((out_dir / "EVOLUTION_REPORT.md").is_file())
            self.assertTrue((out_dir / "champion" / "tree.yaml").is_file())
            report = (out_dir / "EVOLUTION_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("flowchart TD", report)
            self.assertIn("```diff", report)


if __name__ == "__main__":
    unittest.main()
