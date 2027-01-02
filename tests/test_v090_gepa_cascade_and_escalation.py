"""Unit tests for v0.9.0 GEPA trace credit assignment, minibatch cascade, budget fuse, lineage merge & dynamic model escalation."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from unittest import mock

from adt.engine.state import NodeTrace  # noqa: E402
from adt.engine.tree_engine import BehaviorTreeEngine  # noqa: E402
from adt.evolution.auto_evolve import (  # noqa: E402
    LLMMutator,
    TreeGenome,
    _compute_trace_cost_usd,
    apply_genome_mutation,
    passes_minibatch_gate,
    run_evolution_loop,
    select_minibatch,
    try_lineage_merge,
    update_pareto_frontier,
    validate_genome,
)
from adt.executors.base import ExecutorResult  # noqa: E402

STRONG_BASELINE_DIR = ROOT / "examples" / "issue_triage_strong_baseline"


def _copy_triage_subset(base: Path, *, train_n: int, test_n: int = 2) -> Path:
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


class _CapturingMutator:
    def __init__(self, proposals_by_gen: list[list[dict]] | None = None) -> None:
        self.proposals_by_gen = proposals_by_gen or [[]]
        self.calls = 0
        self.seen_train_evals: list[dict] = []

    async def propose(
        self,
        champion,
        train_eval: dict,
        experience_history: list[dict],
        *,
        num_candidates: int = 2,
        heavy_model_name: str | None = None,
    ):
        self.seen_train_evals.append(train_eval)
        idx = min(self.calls, len(self.proposals_by_gen) - 1)
        self.calls += 1
        return self.proposals_by_gen[idx][:num_candidates], 0


class TestV090GepaCascadeAndEscalation(unittest.TestCase):
    def test_runtime_dynamic_model_escalation_fast_when_confident_strong_when_uncertain_or_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree_path = Path(tmp) / "esc_tree.yaml"
            tree_path.write_text(
                """version: "esc-1"
name: "esc-test"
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
        escalate_when: "status == 'failed' or confidence < 0.75"
        tools: []
gatekeeper:
  id: "final_gatekeeper"
  deterministic_checks:
    - "output_schema_valid"
""",
                encoding="utf-8",
            )

            class _TieredExec:
                mode = "fake"

                def __init__(self, behavior: str) -> None:
                    self.behavior = behavior
                    self.tiers_called: list[str] = []

                async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                    tier = str(node_cfg.get("model_tier", "strong"))
                    self.tiers_called.append(tier)
                    if self.behavior == "easy":
                        return ExecutorResult(
                            node_id="triage",
                            status="ok",
                            summary="easy-fast",
                            data={"confidence": 0.95, "label": "ok"},
                            llm_calls=1,
                            tokens_used=500,
                            estimated_cost_usd=0.001,
                            provider_id="fast-m",
                        )
                    if self.behavior == "uncertain" and tier == "fast":
                        return ExecutorResult(
                            node_id="triage",
                            status="ok",
                            summary="unsure-fast",
                            data={"confidence": 0.40, "label": "guess"},
                            llm_calls=1,
                            tokens_used=500,
                            estimated_cost_usd=0.001,
                            provider_id="fast-m",
                        )
                    if self.behavior == "fail_fast" and tier == "fast":
                        return ExecutorResult(
                            node_id="triage",
                            status="failed",
                            error="bad json",
                            llm_calls=1,
                            tokens_used=200,
                            estimated_cost_usd=0.0005,
                            provider_id="fast-m",
                        )
                    return ExecutorResult(
                        node_id="triage",
                        status="ok",
                        summary="resolved-strong",
                        data={"confidence": 0.98, "label": "final"},
                        llm_calls=1,
                        tokens_used=800,
                        estimated_cost_usd=0.01,
                        provider_id="strong-m",
                    )

            # 1. Easy task -> fast only
            ex_easy = _TieredExec("easy")
            st_easy = asyncio.run(BehaviorTreeEngine.from_yaml(tree_path, executor=ex_easy).run({"user_goal": "hi", "repo_path": None}))
            self.assertEqual(ex_easy.tiers_called, ["fast"])
            self.assertEqual(st_easy.total_llm_calls, 1)
            self.assertAlmostEqual(st_easy.total_estimated_cost_usd or 0.0, 0.001, places=6)
            self.assertEqual(st_easy.route_path, ["triage"])
            easy_agent_traces = [t for t in st_easy.traces if t.node_type == "agent"]
            self.assertEqual([t.model_tier for t in easy_agent_traces], ["fast"])

            # 2. Uncertain task -> fast then strong (both traces & costs kept)
            ex_unc = _TieredExec("uncertain")
            st_unc = asyncio.run(BehaviorTreeEngine.from_yaml(tree_path, executor=ex_unc).run({"user_goal": "hard", "repo_path": None}))
            self.assertEqual(ex_unc.tiers_called, ["fast", "strong"])
            self.assertEqual(st_unc.total_llm_calls, 2)
            self.assertEqual(st_unc.total_tokens_used, 1300)
            self.assertAlmostEqual(st_unc.total_estimated_cost_usd or 0.0, 0.011, places=6)
            self.assertEqual(st_unc.route_path, ["triage(escalated:fast->strong)"])
            self.assertEqual(st_unc.agent_outputs[-1]["summary"], "resolved-strong")
            self.assertEqual([t.model_tier for t in st_unc.traces if t.node_type == "agent"], ["fast", "strong"])

            # 3. Failed fast attempt -> escalates and recovers on strong
            ex_fail = _TieredExec("fail_fast")
            st_fail = asyncio.run(BehaviorTreeEngine.from_yaml(tree_path, executor=ex_fail).run({"user_goal": "err", "repo_path": None}))
            self.assertEqual(ex_fail.tiers_called, ["fast", "strong"])
            self.assertEqual(st_fail.total_llm_calls, 2)
            self.assertTrue(st_fail.gatekeeper_passed)
            self.assertEqual(st_fail.agent_outputs[-1]["summary"], "resolved-strong")
            fail_agent_traces = [t for t in st_fail.traces if t.node_type == "agent"]
            self.assertEqual(fail_agent_traces[0].status, "fallback_recovered")

    def test_per_node_trace_credit_assignment_forwarded_to_mutator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=2, test_n=1)
            out_dir = base / "out_traces"

            class _WrongUpstreamExec:
                mode = "fake"

                async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                    nid = str(node_cfg["id"])
                    if nid == "classifier":
                        return ExecutorResult(
                            node_id=nid,
                            status="ok",
                            summary="misclassified as feature",
                            data={"category": "feature"},
                            llm_calls=1,
                            tokens_used=100,
                        )
                    return ExecutorResult(
                        node_id=nid,
                        status="ok",
                        summary=f"{nid} output",
                        data={
                            "category": "feature",
                            "severity": "P3",
                            "owner_team": "product",
                            "needs_immediate_page": False,
                        },
                        llm_calls=1,
                        tokens_used=100,
                    )

            mutator = _CapturingMutator([[]])
            asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=1,
                    candidates_per_gen=1,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=lambda _p: _WrongUpstreamExec(),
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertEqual(len(mutator.seen_train_evals), 1)
            t0 = mutator.seen_train_evals[0]["tasks"][0]
            self.assertIn("node_traces", t0)
            node_ids = [nt["node_id"] for nt in t0["node_traces"]]
            self.assertEqual(node_ids, ["classifier", "policy_verifier", "severity_assessor"])
            self.assertEqual(t0["node_traces"][0]["summary"], "misclassified as feature")

    def test_minibatch_cascade_prunes_bad_candidates_and_saves_eval_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=12, test_n=2)
            out_dir = base / "out_mb"
            train_rows = [json.loads(l) for l in (task_dir / "train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            test_rows = [json.loads(l) for l in (task_dir / "test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            exp_map = {r["user_goal"]: r["expected"] for r in train_rows + test_rows}

            # Verify deterministic, unique, error-weighted minibatch selection
            fake_champ_tasks = [{"passed": i >= 3, "score": 0.0 if i < 3 else 1.0} for i in range(12)]
            picked = select_minibatch(train_rows, {"tasks": fake_champ_tasks}, 4)
            self.assertEqual(len(picked), 4)
            self.assertEqual(len(set(picked)), 4)
            self.assertIn(0, picked)
            self.assertIn(1, picked)

            calls_by_marker = {"BAD": 0, "GOOD": 0, "BASE": 0}

            def _make_exec(prompts_dir: Path):
                assessor_txt = (prompts_dir / "severity_assessor.md").read_text(encoding="utf-8")
                mode_tag = "BAD" if "BAD_MARKER" in assessor_txt else ("GOOD" if "GOOD_MARKER" in assessor_txt else "BASE")

                class _Exec:
                    mode = "fake"

                    async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                        nid = str(node_cfg["id"])
                        if nid == "severity_assessor":
                            calls_by_marker[mode_tag] += 1
                        goal = task_input["user_goal"]
                        exp = exp_map[goal]
                        if mode_tag == "BAD":
                            data = {"category": "wrong", "severity": "P3", "owner_team": "wrong", "needs_immediate_page": False}
                        elif mode_tag == "BASE":
                            # Partial accuracy on first 6 tasks, perfect on last 6
                            is_first_half = any(goal == r["user_goal"] for r in train_rows[:6])
                            data = dict(exp) if not is_first_half else {"category": exp["category"], "severity": "P3", "owner_team": "wrong", "needs_immediate_page": False}
                        else:
                            data = dict(exp)
                        return ExecutorResult(
                            node_id=nid,
                            status="ok",
                            summary="ok",
                            data=data,
                            llm_calls=1,
                            tokens_used=200,
                            prompt_tokens=150,
                            completion_tokens=50,
                        )

                return _Exec()

            mutator = _CapturingMutator(
                [
                    [
                        {
                            "hypothesis": "Bad regression mutation",
                            "mutation": {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# BAD_MARKER"},
                        },
                        {
                            "hypothesis": "Good improvement mutation",
                            "mutation": {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# GOOD_MARKER"},
                        },
                    ]
                ]
            )
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=1,
                    candidates_per_gen=2,
                    minibatch_size=4,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=_make_exec,
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertEqual(lineage["minibatch_pruned_count"], 1)
            self.assertEqual(calls_by_marker["BAD"], 4)  # pruned after Stage-1 minibatch!
            self.assertEqual(calls_by_marker["GOOD"], 14)  # 4 Stage-1 + 8 Stage-2 (zero re-runs) + 2 held-out test!
            self.assertEqual(lineage["final_champion_id"], "gen-1-cand-2")
            statuses = {e["genome_id"]: e["status"] for e in lineage["all_candidates"]}
            self.assertEqual(statuses["gen-1-cand-1"], "pruned_minibatch")
            self.assertEqual(statuses["gen-1-cand-2"], "promoted")

    def test_hard_usd_budget_fuse_halts_evolution_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=2, test_n=2)
            out_dir = base / "out_budget"

            class _CostlyExec:
                mode = "fake"

                async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                    return ExecutorResult(
                        node_id=str(node_cfg["id"]),
                        status="ok",
                        summary="ok",
                        data={"category": "bug", "severity": "P2", "owner_team": "backend", "needs_immediate_page": False},
                        llm_calls=1,
                        tokens_used=1000,
                        prompt_tokens=800,
                        completion_tokens=200,
                        estimated_cost_usd=0.05,
                    )

            mutator = _CapturingMutator(
                [
                    [
                        {"hypothesis": "c1", "mutation": {"op": "mutate_model_tier", "node_id": "classifier", "new_tier": "fast"}},
                        {"hypothesis": "c2", "mutation": {"op": "mutate_model_tier", "node_id": "policy_verifier", "new_tier": "fast"}},
                    ]
                ]
            )
            # Gen 0 uses (2 train + 2 test) * 3 nodes * $0.05 = $0.60
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=3,
                    candidates_per_gen=2,
                    max_budget_usd=0.50,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=lambda _p: _CostlyExec(),
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertTrue(lineage["budget_exhausted"])
            self.assertEqual(mutator.calls, 0)
            self.assertAlmostEqual(lineage["cumulative_cost_usd"], 0.60, places=5)

    def test_gepa_pareto_frontier_and_zero_cost_lineage_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=4, test_n=2)
            out_dir = base / "out_merge"
            train_rows = [json.loads(l) for l in (task_dir / "train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            test_rows = [json.loads(l) for l in (task_dir / "test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            exp_map = {r["user_goal"]: r["expected"] for r in train_rows + test_rows}

            # Direct unit test of try_lineage_merge & update_pareto_frontier
            g0 = TreeGenome.load(task_dir, genome_id="gen-0", generation=0)
            ca = apply_genome_mutation(g0, {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# IMPROVED"}, genome_id="gen-1-cand-1", generation=1)
            cb = apply_genome_mutation(g0, {"op": "mutate_model_tier", "node_id": "policy_verifier", "new_tier": "fast"}, genome_id="gen-1-cand-2", generation=1)
            merged = try_lineage_merge(g0, ca, cb, genome_id="gen-1-merge-1", generation=1)
            self.assertIsNotNone(merged)
            assert merged is not None
            self.assertIn("IMPROVED", merged.prompts["severity_assessor"])
            self.assertIn('model_tier: "fast"', merged.tree_yaml)
            self.assertEqual(merged.parent_id, "gen-1-cand-1+gen-1-cand-2")

            # Node removal conflict must refuse merge
            crem = apply_genome_mutation(g0, {"op": "mutate_topology", "action": "remove_node", "node_id": "policy_verifier"}, genome_id="gen-1-rm", generation=1)
            self.assertIsNone(try_lineage_merge(g0, crem, cb, genome_id="bad-merge", generation=1))

            # Pareto frontier keeps non-dominated trade-offs
            f = update_pareto_frontier([], {"genome_id": "a", "generation": 0, "train_score": 0.90, "train_pass_rate": 0.8, "train_tokens": 1000, "train_cost_usd": 0.10, "train_latency_ms": 100.0, "mutation": None})
            f = update_pareto_frontier(f, {"genome_id": "b", "generation": 1, "train_score": 0.95, "train_pass_rate": 0.9, "train_tokens": 1200, "train_cost_usd": 0.12, "train_latency_ms": 110.0, "mutation": None})
            f = update_pareto_frontier(f, {"genome_id": "c_dom", "generation": 1, "train_score": 0.85, "train_pass_rate": 0.7, "train_tokens": 1500, "train_cost_usd": 0.15, "train_latency_ms": 150.0, "mutation": None})
            self.assertEqual([x["genome_id"] for x in f], ["b", "a"])

            # End-to-end loop: cand-1 boosts quality, cand-2 cuts USD cost, merge wins BOTH!
            def _make_exec(prompts_dir: Path):
                improved = "IMPROVED_ASSESSOR" in (prompts_dir / "severity_assessor.md").read_text(encoding="utf-8")

                class _Exec:
                    mode = "fake"

                    async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                        tier = str(node_cfg.get("model_tier", "strong"))
                        cost = 0.002 if tier == "fast" else 0.02
                        exp = exp_map[task_input["user_goal"]]
                        data = dict(exp) if improved else {"category": exp["category"], "severity": "P3", "owner_team": exp["owner_team"], "needs_immediate_page": False}
                        return ExecutorResult(
                            node_id=str(node_cfg["id"]),
                            status="ok",
                            summary="ok",
                            data=data,
                            llm_calls=1,
                            tokens_used=500,
                            prompt_tokens=400,
                            completion_tokens=100,
                            estimated_cost_usd=cost,
                        )

                return _Exec()

            mutator = _CapturingMutator(
                [
                    [
                        {"hypothesis": "Boost accuracy", "mutation": {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# IMPROVED_ASSESSOR"}},
                        {"hypothesis": "Cut verifier cost", "mutation": {"op": "mutate_model_tier", "node_id": "policy_verifier", "new_tier": "fast"}},
                    ]
                ]
            )
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=1,
                    candidates_per_gen=2,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=_make_exec,
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertEqual(mutator.calls, 1)  # merge required 0 extra Mutator calls!
            self.assertEqual(lineage["merges_attempted"], 1)
            self.assertEqual(lineage["merges_promoted"], 1)
            self.assertEqual(lineage["final_champion_id"], "gen-1-merge-1")
            self.assertTrue(lineage["pareto_frontier"])

            report = (out_dir / "EVOLUTION_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("Pareto Frontier & Evolution Efficiency", report)
            self.assertIn('-->|"MERGE"| gen_1_merge_1', report)

    def test_mutate_model_tier_with_escalate_to_tier_validates_and_bills_accurately(self) -> None:
        g0 = TreeGenome.load(STRONG_BASELINE_DIR, genome_id="gen-0", generation=0)
        g1 = apply_genome_mutation(
            g0,
            {
                "op": "mutate_model_tier",
                "node_id": "classifier",
                "new_tier": "fast",
                "escalate_to_tier": "strong",
                "escalate_when": "confidence < 0.8 or status == 'failed'",
            },
            genome_id="gen-1",
            generation=1,
        )
        ok, reason = validate_genome(g1)
        self.assertTrue(ok, reason)
        self.assertIn('escalate_to_tier: "strong"', g1.tree_yaml)
        self.assertIn("escalate_when:", g1.tree_yaml)

        prices = {"fast": (2.0, 10.0), "strong": (8.0, 40.0)}
        tr_fast = NodeTrace(node_id="classifier", node_type="agent", status="ok", latency_ms=10.0, prompt_tokens=1000, completion_tokens=500, model_tier="fast")
        tr_strong = NodeTrace(node_id="classifier", node_type="agent", status="ok", latency_ms=20.0, prompt_tokens=1000, completion_tokens=500, model_tier="strong")
        # fast: (1000*2 + 500*10)/1e6 = 0.007; strong: (1000*8 + 500*40)/1e6 = 0.028
        self.assertAlmostEqual(_compute_trace_cost_usd(tr_fast, tier_prices=prices, node_tiers={"classifier": "fast"}) or 0.0, 0.007, places=6)
        self.assertAlmostEqual(_compute_trace_cost_usd(tr_strong, tier_prices=prices, node_tiers={"classifier": "fast"}) or 0.0, 0.028, places=6)

    def test_cli_v090_flags_exposed(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        proc = subprocess.run(
            [sys.executable, "-m", "adt", "evolve-loop", "--help"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--minibatch-size", proc.stdout)
        self.assertIn("--max-budget-usd", proc.stdout)

    def test_mutator_prompt_explicitly_states_4500_char_hard_limit(self) -> None:
        captured_messages: list[list[dict]] = []

        def _fake_call_llm(self_mut, messages):
            captured_messages.append(messages)
            return {
                "choices": [{"message": {"content": json.dumps({"diagnosis": "ok", "proposals": []})}}],
                "usage": {"total_tokens": 10},
            }

        g0 = TreeGenome.load(STRONG_BASELINE_DIR, genome_id="gen-0", generation=0)
        mut = LLMMutator(api_key="k", base_url="https://example.invalid/v1", model="m")
        fake_train = {
            "avg_score": 0.9,
            "pass_rate": 0.8,
            "avg_latency_ms": 1000.0,
            "total_tokens": 1000,
            "total_cost_usd": 0.01,
            "tokens_by_model": {},
            "cost_by_model": {},
            "route_counts": {},
            "node_hotspots": {},
            "tasks": [],
        }
        with mock.patch.object(LLMMutator, "_call_llm", _fake_call_llm):
            asyncio.run(mut.propose(g0, fake_train, [], num_candidates=2))
        self.assertEqual(len(captured_messages), 1)
        sys_msg = captured_messages[0][0]["content"]
        self.assertIn("4000", sys_msg)
        self.assertIn("4500", sys_msg)

    def test_minibatch_gate_rejects_slight_regression_and_token_bloat(self) -> None:
        base = {
            "avg_score": 0.95,
            "pass_rate": 0.90,
            "total_tokens": 10000,
            "total_cost_usd": 0.10,
            "avg_latency_ms": 2000.0,
            "tokens_by_model": {"strong-m": 10000},
        }
        # -0.025 regression -> REJECT
        ok_reg, _ = passes_minibatch_gate(base, {**base, "avg_score": 0.925})
        self.assertFalse(ok_reg)
        # Efficiency-only with -0.01 dip -> REJECT
        ok_dip, _ = passes_minibatch_gate(base, {**base, "avg_score": 0.94, "total_cost_usd": 0.07})
        self.assertFalse(ok_dip)
        # Quality gain with token bloat (2.5x) -> REJECT
        ok_bloat, _ = passes_minibatch_gate(base, {**base, "avg_score": 0.96, "total_tokens": 25000, "total_cost_usd": 0.25})
        self.assertFalse(ok_bloat)
        # Steady score with -15% USD savings and tok_ratio=1.0 -> ACCEPT
        ok_save, _ = passes_minibatch_gate(base, {**base, "avg_score": 0.95, "total_cost_usd": 0.085, "total_tokens": 10000})
        self.assertTrue(ok_save)

    def test_budget_fuse_reserves_test_buffer_preventing_overshoot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _copy_triage_subset(base, train_n=2, test_n=2)
            out_dir = base / "out_reserve"
            train_rows = [json.loads(l) for l in (task_dir / "train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            test_rows = [json.loads(l) for l in (task_dir / "test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            exp_map = {r["user_goal"]: r["expected"] for r in train_rows + test_rows}

            def _make_exec(prompts_dir: Path):
                improved = "WIN_RESERVE" in (prompts_dir / "severity_assessor.md").read_text(encoding="utf-8")

                class _CostlyExec:
                    mode = "fake"

                    async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                        exp = exp_map[task_input["user_goal"]]
                        data = dict(exp) if improved else {"category": exp["category"], "severity": "P3", "owner_team": exp["owner_team"], "needs_immediate_page": False}
                        return ExecutorResult(
                            node_id=str(node_cfg["id"]),
                            status="ok",
                            summary="ok",
                            data=data,
                            llm_calls=1,
                            tokens_used=1000,
                            prompt_tokens=800,
                            completion_tokens=200,
                            # 2 tasks * 3 nodes * $0.05 = $0.30 per split (train=$0.30, test=$0.30)
                            estimated_cost_usd=0.05,
                        )

                return _CostlyExec()

            mutator = _CapturingMutator(
                [
                    [
                        {"hypothesis": "c1 wins", "mutation": {"op": "mutate_prompt", "node_id": "severity_assessor", "new_prompt": "# WIN_RESERVE"}},
                        {"hypothesis": "c2 should be halted by reserve", "mutation": {"op": "mutate_model_tier", "node_id": "policy_verifier", "new_tier": "fast"}},
                    ]
                ]
            )
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=2,
                    candidates_per_gen=2,
                    max_budget_usd=1.25,
                    tier_models={"fast": "m-f", "balanced": "m-b", "strong": "m-s"},
                    mutator_model="m-s",
                    api_key="test",
                    base_url="https://example.invalid/v1",
                    executor_factory_override=_make_exec,
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertTrue(lineage["budget_exhausted"])
            self.assertEqual(lineage["final_champion_id"], "gen-1-cand-1")
            self.assertLessEqual(lineage["cumulative_cost_usd"], 1.25)
            self.assertAlmostEqual(lineage["cumulative_cost_usd"], 1.20, places=5)


if __name__ == "__main__":
    unittest.main()
