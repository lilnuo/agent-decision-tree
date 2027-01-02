"""Unit tests for v0.10.0 Phase A (P0+P1): AST private-attr guard, escalation contract & draft forwarding, cache-aware USD costing, and active Pareto frontier."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.engine.state import NodeTrace  # noqa: E402
from adt.engine.tree_engine import BehaviorTreeEngine  # noqa: E402
from adt.evolution.auto_evolve import (  # noqa: E402
    _compute_trace_cost_usd,
    parse_tier_prices,
    run_evolution_loop,
)
from adt.executors.base import ExecutorResult  # noqa: E402
from adt.executors.openai_compat import OpenAICompatExecutor  # noqa: E402
from adt.utils.expr import eval_condition  # noqa: E402

STRONG_BASELINE_DIR = ROOT / "examples" / "issue_triage_strong_baseline"


def _copy_triage_subset(base: Path, *, train_n: int = 2, test_n: int = 1) -> Path:
    task_dir = base / "triage_sub"
    (task_dir / "prompts").mkdir(parents=True, exist_ok=True)
    (task_dir / "tree.yaml").write_text(
        (STRONG_BASELINE_DIR / "tree.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    for md in (STRONG_BASELINE_DIR / "prompts").glob("*.md"):
        (task_dir / "prompts" / md.name).write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
    (task_dir / "evaluator.py").write_text(
        (STRONG_BASELINE_DIR / "evaluator.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    train_lines = (STRONG_BASELINE_DIR / "train.jsonl").read_text(encoding="utf-8").splitlines()[:train_n]
    test_lines = (STRONG_BASELINE_DIR / "test.jsonl").read_text(encoding="utf-8").splitlines()[:test_n]
    (task_dir / "train.jsonl").write_text("\n".join(train_lines) + "\n", encoding="utf-8")
    (task_dir / "test.jsonl").write_text("\n".join(test_lines) + "\n", encoding="utf-8")
    return task_dir


class TestV010P0P1Fixes(unittest.TestCase):
    def test_expr_blocks_dunder_and_private_attribute_access(self) -> None:
        ctx = {"obj": {"public": "ok"}, "raw": "hello"}
        self.assertTrue(eval_condition("obj.public == 'ok'", ctx))
        for bad_expr in (
            "raw.__class__",
            "obj.__dict__",
            "obj._secret",
        ):
            with self.assertRaises(ValueError, msg=f"Should block {bad_expr}"):
                eval_condition(bad_expr, ctx)

    def test_openai_compat_injects_confidence_contract_and_forwards_escalation_draft(self) -> None:
        captured: list[list[dict]] = []

        def _fake_call(self_exec, model, messages, timeout_s):
            captured.append(messages)
            tier_is_strong = "strong" in model
            data = (
                {"category": "bug", "severity": "P1", "owner_team": "backend", "needs_immediate_page": False, "confidence": 0.96, "needs_escalation": False}
                if tier_is_strong
                else {"category": "bug", "severity": "P2", "owner_team": "backend", "needs_immediate_page": False, "confidence": 0.40, "needs_escalation": True}
            )
            return {
                "choices": [{"message": {"content": json.dumps({"summary": "draft" if not tier_is_strong else "final", "referenced_files": [], "data": data})}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            }

        with tempfile.TemporaryDirectory() as tmp:
            tree_path = Path(tmp) / "esc_tree.yaml"
            tree_path.write_text(
                """version: "esc-1"
name: "esc-contract"
root:
  id: "r"
  type: "router"
  fast_rules: []
  branches:
    - condition: "always"
      target: "main_branch"
fast_paths: {}
branches:
  main_branch:
    type: "sequence"
    children:
      - id: "triage"
        type: "agent"
        role: "Triage"
        model_tier: "fast"
        escalate_to_tier: "strong"
        escalate_when: "confidence < 0.75 or status == 'failed'"
        tools: []
gatekeeper:
  id: "final_gatekeeper"
  deterministic_checks:
    - "output_schema_valid"
""",
                encoding="utf-8",
            )
            ex = OpenAICompatExecutor(
                api_key="test",
                base_url="https://example.invalid/v1",
                tier_models={"fast": "fast-m", "balanced": "bal-m", "strong": "strong-m"},
            )
            with mock.patch.object(OpenAICompatExecutor, "_call_sync", _fake_call):
                st = asyncio.run(BehaviorTreeEngine.from_yaml(tree_path, executor=ex).run({"user_goal": "ambiguous ticket", "repo_path": None}))

            self.assertEqual(len(captured), 2)
            # Attempt 1 system prompt gets the automatic escalation contract
            self.assertIn("Escalation contract:", captured[0][0]["content"])
            self.assertIn('"confidence"', captured[0][0]["content"])
            # Attempt 2 user payload receives the escalation draft from attempt 1
            payload_2 = json.loads(captured[1][1]["content"])
            self.assertIn("escalation_context", payload_2)
            self.assertEqual(payload_2["escalation_context"]["from_tier"], "fast")
            self.assertAlmostEqual(payload_2["escalation_context"]["confidence"], 0.40, places=2)
            self.assertEqual(payload_2["escalation_context"]["summary"], "draft")
            # Scratchpad cleaned up after escalation completes
            self.assertNotIn("__escalation_draft__", st.blackboard)
            self.assertEqual(st.route_path, ["triage(escalated:fast->strong)"])

    def test_cache_aware_three_tuple_tier_prices_billing(self) -> None:
        prices = parse_tier_prices('{"fast":[2.0,10.0,0.20],"legacy":[2.0,10.0]}')
        self.assertEqual(prices["fast"], (2.0, 10.0, 0.20))
        self.assertEqual(prices["legacy"], (2.0, 10.0))

        # 10,000 prompt tokens (8,000 cached), 500 completion tokens
        # uncached: 2,000 * $2/1M = $0.004; cached: 8,000 * $0.20/1M = $0.0016; out: 500 * $10/1M = $0.005 => $0.0106
        tr_cached = NodeTrace(
            node_id="n1",
            node_type="agent",
            status="ok",
            latency_ms=10.0,
            prompt_tokens=10000,
            cached_tokens=8000,
            completion_tokens=500,
            model_tier="fast",
        )
        cost = _compute_trace_cost_usd(tr_cached, tier_prices=prices, node_tiers={"n1": "fast"})
        self.assertAlmostEqual(cost or 0.0, 0.0106, places=6)

        # Clamping when cached_tokens > prompt_tokens (should not produce negative uncached tokens)
        tr_clamped = NodeTrace(
            node_id="n1",
            node_type="agent",
            status="ok",
            latency_ms=10.0,
            prompt_tokens=1000,
            cached_tokens=5000,
            completion_tokens=0,
            model_tier="fast",
        )
        cost_clamped = _compute_trace_cost_usd(tr_clamped, tier_prices=prices, node_tiers={"n1": "fast"})
        self.assertAlmostEqual(cost_clamped or 0.0, 0.0002, places=6)

        # 2-tuple backward compatibility bills full prompt at uncached input price
        tr_legacy = NodeTrace(
            node_id="n2",
            node_type="agent",
            status="ok",
            latency_ms=10.0,
            prompt_tokens=10000,
            cached_tokens=8000,
            completion_tokens=500,
            model_tier="legacy",
        )
        cost_legacy = _compute_trace_cost_usd(tr_legacy, tier_prices=prices, node_tiers={"n2": "legacy"})
        self.assertAlmostEqual(cost_legacy or 0.0, 0.025, places=6)

    def test_pareto_frontier_inspirations_and_stall_parent_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=2, test_n=1)
            out_dir = base / "out_frontier"
            train_rows = [json.loads(l) for l in (task_dir / "train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            test_rows = [json.loads(l) for l in (task_dir / "test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            exp_map = {r["user_goal"]: r["expected"] for r in train_rows + test_rows}

            # Gen 1 proposes a non-dominated cheaper-but-lower-score peer -> enters pareto_frontier, rejected for promotion -> stalled_gens = 1
            # Gen 2 should switch active_parent to gen-1-cand-1 AND pass pareto_frontier_inspirations containing gen-0!
            class _FrontierMutator:
                def __init__(self) -> None:
                    self.calls: list[tuple[str, list[dict] | None]] = []

                async def propose(
                    self,
                    champion,
                    train_eval,
                    experience_history,
                    *,
                    num_candidates=2,
                    heavy_model_name=None,
                    pareto_inspirations=None,
                ):
                    self.calls.append((champion.genome_id, pareto_inspirations))
                    if len(self.calls) == 1:
                        return [
                            {
                                "hypothesis": "Much cheaper but lower accuracy peer on frontier",
                                "mutation": {"op": "mutate_model_tier", "node_id": "severity_assessor", "new_tier": "fast"},
                            }
                        ], 0
                    return [], 0

            def _make_exec(prompts_dir: Path):
                class _Exec:
                    mode = "fake"

                    async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                        tier = str(node_cfg.get("model_tier", "strong"))
                        exp = exp_map[task_input["user_goal"]]
                        if tier == "fast":
                            # Lower score (0.75 vs 1.0) and much cheaper ($0.001 vs $0.05) -> non-dominated frontier peer!
                            return ExecutorResult(
                                node_id=str(node_cfg["id"]),
                                status="ok",
                                summary="fast",
                                data={"category": exp["category"], "severity": "P3", "owner_team": exp["owner_team"], "needs_immediate_page": False},
                                llm_calls=1,
                                tokens_used=200,
                                estimated_cost_usd=0.001,
                            )
                        return ExecutorResult(
                            node_id=str(node_cfg["id"]),
                            status="ok",
                            summary="strong",
                            data=dict(exp),
                            llm_calls=1,
                            tokens_used=1000,
                            estimated_cost_usd=0.05,
                        )

                return _Exec()

            mut = _FrontierMutator()
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=2,
                    candidates_per_gen=1,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=_make_exec,
                    mutator_override=mut,
                    verbose=False,
                )
            )
            # Gen 1 started from gen-0 with no peers yet
            self.assertEqual(mut.calls[0][0], "gen-0")
            self.assertFalse(mut.calls[0][1])
            # Gen 2 stalled -> switched parent to non-dominated gen-1-cand-1 and passed gen-0 as inspiration!
            self.assertEqual(mut.calls[1][0], "gen-1-cand-1")
            insp_ids = [item["genome_id"] for item in (mut.calls[1][1] or [])]
            self.assertIn("gen-0", insp_ids)
            self.assertEqual(lineage["frontier_parent_switches"], 1)


if __name__ == "__main__":
    unittest.main()
