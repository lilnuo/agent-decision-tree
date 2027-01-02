"""Unit tests for v0.10.0 Phase B (P2): modular evolution engine, narrowed exceptions, Mermaid frontier switch, and 100-task multi-branch benchmark."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import adt.evolution as evo_pkg  # noqa: E402
from adt.engine.state import NodeTrace, TaskState  # noqa: E402
from adt.engine.tree_engine import BehaviorTreeEngine  # noqa: E402
from adt.evolution import (  # noqa: E402
    auto_evolve,
    genome,
    mutator,
    pareto,
    report,
    runner,
)
from adt.evolution.auto_evolve import (  # noqa: E402
    TreeGenome,
    _compute_trace_cost_usd,
    load_evaluator_fn,
    load_jsonl,
    pareto_compare,
    render_evolution_report,
    run_evolution_loop,
    try_lineage_merge,
    update_pareto_frontier,
    validate_genome,
)
from adt.executors.base import ExecutorResult  # noqa: E402
from adt.executors.openai_compat import OpenAICompatExecutor, _compact_blackboard  # noqa: E402

MULTIBRANCH_DIR = ROOT / "examples" / "support_router_multibranch"


class TestV010P2RefactorAndMultibranch(unittest.TestCase):
    def test_modular_imports_and_backward_compatible_facade(self) -> None:
        self.assertIs(auto_evolve.TreeGenome, genome.TreeGenome)
        self.assertIs(auto_evolve.validate_genome, genome.validate_genome)
        self.assertIs(auto_evolve.apply_genome_mutation, genome.apply_genome_mutation)
        self.assertIs(auto_evolve.parse_tier_prices, pareto.parse_tier_prices)
        self.assertIs(auto_evolve._compute_trace_cost_usd, pareto._compute_trace_cost_usd)
        self.assertIs(auto_evolve.pareto_compare, pareto.pareto_compare)
        self.assertIs(auto_evolve.try_lineage_merge, pareto.try_lineage_merge)
        self.assertIs(auto_evolve.update_pareto_frontier, pareto.update_pareto_frontier)
        self.assertIs(auto_evolve.LLMMutator, mutator.LLMMutator)
        self.assertIs(auto_evolve.render_evolution_report, report.render_evolution_report)
        self.assertIs(auto_evolve.evaluate_genome_on_split, runner.evaluate_genome_on_split)
        self.assertIs(auto_evolve.run_evolution_loop, runner.run_evolution_loop)
        self.assertIs(evo_pkg.LLMMutator, mutator.LLMMutator)
        self.assertIs(evo_pkg.run_evolution_loop, runner.run_evolution_loop)
        facade_lines = (ROOT / "src" / "adt" / "evolution" / "auto_evolve.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(facade_lines), 120, f"Expected thin facade, got {len(facade_lines)} lines")

    def test_narrowed_exception_handlers_behave_cleanly(self) -> None:
        # 1. validate_genome catches malformed YAML and unsafe/bad AST expressions
        bad_yaml = TreeGenome(genome_id="bad-yaml", generation=1, tree_yaml="root: [unclosed", prompts={})
        ok, reason = validate_genome(bad_yaml)
        self.assertFalse(ok)
        self.assertRegex(reason, r"YAML parse error|must declare 'root'")

        gen0 = TreeGenome.load(MULTIBRANCH_DIR)
        bad_expr = TreeGenome(
            genome_id="bad-expr",
            generation=1,
            tree_yaml=gen0.tree_yaml.replace(
                'condition: "always"',
                'condition: "obj._private_attr == 1"',
                1,
            ),
            prompts=dict(gen0.prompts),
        )
        ok2, reason2 = validate_genome(bad_expr)
        self.assertFalse(ok2)
        self.assertIn("Invalid condition", reason2)

        # 2. try_lineage_merge catches ValueError cleanly and returns None
        cand_a = TreeGenome(
            genome_id="cand-a",
            generation=1,
            tree_yaml=gen0.tree_yaml,
            prompts=dict(gen0.prompts),
            parent_id=gen0.genome_id,
            mutation_applied={"op": "mutate_prompt", "node_id": "tech_responder", "new_prompt": "SOP A"},
        )
        cand_b = TreeGenome(
            genome_id="cand-b",
            generation=1,
            tree_yaml=gen0.tree_yaml,
            prompts=dict(gen0.prompts),
            parent_id=gen0.genome_id,
            mutation_applied={"op": "mutate_model_tier", "node_id": "nonexistent_node", "new_tier": "fast"},
        )
        self.assertIsNone(try_lineage_merge(gen0, cand_a, cand_b, genome_id="merge-1", generation=1))

        # 3. _route_async falls back deterministically when fallback LLM raises RuntimeError or TimeoutError
        tree_cfg = {
            "root": {
                "id": "r",
                "type": "router",
                "fallback_model_tier": "fast",
                "fast_rules": [],
                "branches": [{"condition": "always", "target": "main_branch"}],
            },
            "fast_paths": {},
            "branches": {"main_branch": {"type": "agent", "role": "Worker", "model_tier": "fast", "tools": []}},
        }

        class _FailingFallbackExec:
            mode = "api"

            def __init__(self, exc: Exception) -> None:
                self._exc = exc

            async def execute(self, node_cfg, ctx, inputs, blackboard):
                if node_cfg.get("id") == "hybrid_router_fallback":
                    raise self._exc
                return ExecutorResult(
                    node_id=str(node_cfg.get("id", "worker")),
                    status="ok",
                    summary="ok",
                    data={"done": True},
                    llm_calls=1,
                    tokens_used=10,
                )

        for exc in (RuntimeError("gateway down"), asyncio.TimeoutError()):
            engine = BehaviorTreeEngine(tree_cfg, executor=_FailingFallbackExec(exc))
            state = asyncio.run(engine.run({"user_goal": "ambiguous xyz request"}))
            self.assertEqual(state.route_target, "main_branch")
            self.assertEqual(state.route_source, "fallback_low_confidence")
            self.assertIsNone(state.error)

    def test_render_evolution_report_mermaid_after_frontier_parent_switch(self) -> None:
        lineage = {
            "task_name": "support_router_multibranch",
            "mode": "sim_test",
            "timestamp": "2027-01-02T00:00:00+08:00",
            "generations": 2,
            "train_size": 50,
            "test_size": 50,
            "tier_models": {"fast": "m-fast", "balanced": "m-bal", "strong": "m-strong"},
            "heavy_model": "m-strong",
            "mutator_model": "m-strong",
            "minibatch_size": 10,
            "minibatch_pruned_count": 1,
            "merges_attempted": 1,
            "merges_promoted": 0,
            "frontier_parent_switches": 1,
            "cumulative_cost_usd": 1.23456,
            "budget_exhausted": False,
            "pareto_frontier": [
                {
                    "genome_id": "gen-1-cand-1",
                    "generation": 1,
                    "train_score": 0.90,
                    "train_pass_rate": 0.85,
                    "train_tokens": 12000,
                    "train_cost_usd": 0.45,
                    "train_latency_ms": 180.0,
                }
            ],
            "champion_history": [
                {
                    "generation": 0,
                    "genome_id": "gen-0",
                    "parent_id": None,
                    "mutation": None,
                    "hypothesis": "Baseline",
                    "selection_reason": "baseline",
                    "overfit_warning": False,
                    "diff": "",
                    "train_summary": {"avg_score": 0.80, "pass_rate": 0.70, "total_tokens": 20000, "total_cost_usd": 0.80, "avg_latency_ms": 200.0},
                    "test_summary": {"avg_score": 0.78, "pass_rate": 0.68, "total_tokens": 18000, "total_cost_usd": 0.72, "avg_latency_ms": 210.0},
                },
                {
                    "generation": 2,
                    "genome_id": "gen-2-cand-1",
                    "parent_id": "gen-1-cand-1",
                    "mutation": {"op": "mutate_prompt", "node_id": "incident_commander"},
                    "hypothesis": "Refine P0 escalation from rolled-back frontier peer",
                    "selection_reason": "quality_win",
                    "overfit_warning": False,
                    "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-old\n+new\n",
                    "train_summary": {"avg_score": 0.94, "pass_rate": 0.90, "total_tokens": 14000, "total_cost_usd": 0.50, "avg_latency_ms": 175.0},
                    "test_summary": {"avg_score": 0.92, "pass_rate": 0.88, "total_tokens": 13500, "total_cost_usd": 0.48, "avg_latency_ms": 178.0},
                },
            ],
            "all_candidates": [
                {
                    "generation": 1,
                    "genome_id": "gen-1-cand-1",
                    "parent_id": "gen-0",
                    "status": "rolled_back",
                    "mutation": {"op": "mutate_model_tier", "node_id": "billing_policy_checker"},
                    "train_score": 0.90,
                    "reason": "kept as non-dominated frontier peer",
                },
                {
                    "generation": 2,
                    "genome_id": "gen-2-cand-1",
                    "parent_id": "gen-1-cand-1",
                    "status": "promoted",
                    "mutation": {"op": "mutate_prompt", "node_id": "incident_commander"},
                    "train_score": 0.94,
                    "test_score": 0.92,
                    "reason": "quality_win",
                },
            ],
        }
        md = render_evolution_report(lineage)
        self.assertIn("parent_switches=1", md)
        self.assertIn("entries=1", md)
        self.assertIn("flowchart TD", md)
        self.assertIn('gen_1_cand_1["ROLLED BACK gen-1-cand-1', md)
        self.assertIn('gen_1_cand_1 -->|"WIN"| gen_2_cand_1', md)

    def test_support_router_multibranch_integrity_rubric_and_routing(self) -> None:
        train = load_jsonl(MULTIBRANCH_DIR / "train.jsonl")
        test = load_jsonl(MULTIBRANCH_DIR / "test.jsonl")
        self.assertEqual(len(train), 50)
        self.assertEqual(len(test), 50)

        train_ids = {t["id"] for t in train}
        test_ids = {t["id"] for t in test}
        self.assertEqual(len(train_ids), 50)
        self.assertEqual(len(test_ids), 50)
        self.assertEqual(train_ids & test_ids, set())

        norm = lambda s: " ".join(str(s).lower().split())
        train_goals = {norm(t["user_goal"]) for t in train}
        test_goals = {norm(t["user_goal"]) for t in test}
        self.assertEqual(len(train_goals), 50)
        self.assertEqual(len(test_goals), 50)
        self.assertEqual(train_goals & test_goals, set())

        for split_name, rows in (("train", train), ("test", test)):
            counts = Counter(r["expected"]["route_domain"] for r in rows)
            for dom in ("faq", "security", "billing", "technical"):
                self.assertGreaterEqual(counts[dom], 10, f"{split_name} missing balance for {dom}: {counts}")
            for row in rows:
                self.assertEqual(
                    row["input_context"],
                    {
                        "customer_tier": row["customer_tier"],
                        "order_amount_usd": row["order_amount_usd"],
                        "days_since_charge": row["days_since_charge"],
                    },
                    f"input_context mismatch on {row['id']}",
                )
                exp = row["expected"]
                # Verify deterministic requires_human_approval rubric invariant across all 100 tasks
                want_approval = exp["action"] == "manual_billing_review" or (
                    exp["route_domain"] == "security" and exp["priority"] == "P0"
                )
                self.assertIs(
                    exp["requires_human_approval"],
                    want_approval,
                    f"Rubric mismatch on {row['id']}: {exp}",
                )

        gen0 = TreeGenome.load(MULTIBRANCH_DIR)
        ok, reason = validate_genome(gen0, sample_task=train[0])
        self.assertTrue(ok, reason)
        self.assertEqual(len(gen0.prompts), 7)
        for name, txt in gen0.prompts.items():
            self.assertLessEqual(len(txt), 2000, f"Prompt {name} exceeded 2000 chars")

        # Verify all 4 routes are reachable and evaluator scores accurately
        ev_fn = load_evaluator_fn(MULTIBRANCH_DIR / "evaluator.py")

        class _EchoExecutor:
            mode = "sim"

            async def execute(self, node_cfg, ctx, inputs, blackboard):
                return ExecutorResult(
                    node_id=str(node_cfg.get("id", "echo")),
                    status="ok",
                    summary="echo",
                    data=dict(ctx.get("expected") or {}),
                    llm_calls=1,
                    tokens_used=100,
                    provider_id="mock-model",
                )

        engine = BehaviorTreeEngine.from_yaml(MULTIBRANCH_DIR / "tree.yaml", executor=_EchoExecutor())
        route_hits: Counter[str] = Counter()
        for row in train + test:
            st = asyncio.run(engine.run(row))
            route_hits[st.route_target] += 1
            res = ev_fn(row, st)
            self.assertEqual(res["score"], 1.0, row["id"])
            self.assertTrue(res["passed"], row["id"])

        for expected_route in (
            "fast_faq_responder",
            "security_incident_pipeline",
            "billing_refund_pipeline",
            "technical_support_pipeline",
        ):
            self.assertGreater(route_hits[expected_route], 0, f"Route not hit: {expected_route}")

        # Verify partial scoring & strict boolean checking
        sample_task = train[0]
        partial_state = TaskState(
            task_id="p1",
            tree_version="gen-0-multibranch",
            executor_mode="sim",
            user_goal=sample_task["user_goal"],
        )
        partial_state.agent_outputs.append(
            {
                "node_id": "fast_faq_responder",
                "node_type": "agent",
                "data": {
                    "route_domain": "faq",
                    "priority": "P3",
                    "action": "self_serve_link",
                    "owner_team": "tech_support",  # wrong
                    "requires_human_approval": 0,  # wrong type (int instead of bool False)
                },
            }
        )
        partial_res = ev_fn(sample_task, partial_state)
        self.assertEqual(partial_res["score"], 0.6)
        self.assertFalse(partial_res["passed"])

    def test_support_router_multibranch_mock_evolution_fixes_fast_rule_trap(self) -> None:
        train_all = load_jsonl(MULTIBRANCH_DIR / "train.jsonl")
        test_all = load_jsonl(MULTIBRANCH_DIR / "test.jsonl")
        # Pick subset including both adversarial fast_rules traps (sr-train-013, sr-train-027) and normal tasks
        tr_ids = {"sr-train-001", "sr-train-013", "sr-train-017", "sr-train-026", "sr-train-027", "sr-train-039"}
        te_ids = {"sr-test-001", "sr-test-013", "sr-test-017", "sr-test-026", "sr-test-027", "sr-test-039"}
        train_sub = [r for r in train_all if r["id"] in tr_ids]
        test_sub = [r for r in test_all if r["id"] in te_ids]

        class _RouteSensitiveExecutor:
            mode = "sim"

            def __init__(self, prompts_dir: Path) -> None:
                self.prompts_dir = prompts_dir

            async def execute(self, node_cfg, ctx, inputs, blackboard):
                nid = node_cfg["id"]
                exp = ctx.get("expected") or {}
                if nid == "fast_faq_responder":
                    # Fast FAQ node blindly labels hijacked tickets as faq
                    data = {
                        "route_domain": "faq",
                        "priority": "P3",
                        "action": "self_serve_link",
                        "owner_team": "support_bot",
                        "requires_human_approval": False,
                    }
                    tok = 80
                else:
                    data = dict(exp)
                    tok = 200
                return ExecutorResult(
                    node_id=nid,
                    status="ok",
                    summary=nid,
                    data=data,
                    llm_calls=1,
                    tokens_used=tok,
                    provider_id="mock-strong" if node_cfg.get("model_tier") == "strong" else "mock-fast",
                )

        old_match = (
            "('password' in goal_lower or 'reset' in goal_lower or 'invoice' in goal_lower "
            "or 'receipt' in goal_lower or 'documentation' in goal_lower or 'api docs' in goal_lower) "
            "and 'outage' not in goal_lower and 'breach' not in goal_lower and 'unauthorized' not in goal_lower"
        )
        new_match = (
            "('password' in goal_lower or 'reset' in goal_lower or 'invoice' in goal_lower "
            "or 'receipt' in goal_lower or 'documentation' in goal_lower or 'api docs' in goal_lower) "
            "and 'outage' not in goal_lower and 'breach' not in goal_lower and 'unauthorized' not in goal_lower "
            "and 'leaked' not in goal_lower and 'compromised' not in goal_lower and 'double billed' not in goal_lower"
        )

        class _FixRouteMutator:
            async def propose(self, champion, train_eval, experience_history, *, num_candidates=2, heavy_model_name=None, pareto_inspirations=None):
                return (
                    [
                        {
                            "hypothesis": "Exclude leaked/compromised/double-billed traps from fast_faq_responder",
                            "mutation": {
                                "op": "mutate_route",
                                "action": "replace_fast_rule",
                                "old_match": old_match,
                                "new_match": new_match,
                            },
                        }
                    ],
                    120,
                )

        with tempfile.TemporaryDirectory() as td:
            t_dir = Path(td) / "task"
            (t_dir / "prompts").mkdir(parents=True, exist_ok=True)
            (t_dir / "tree.yaml").write_text((MULTIBRANCH_DIR / "tree.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            for p in (MULTIBRANCH_DIR / "prompts").glob("*.md"):
                (t_dir / "prompts" / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
            (t_dir / "evaluator.py").write_text((MULTIBRANCH_DIR / "evaluator.py").read_text(encoding="utf-8"), encoding="utf-8")
            (t_dir / "train.jsonl").write_text("\n".join(json.dumps(r) for r in train_sub) + "\n", encoding="utf-8")
            (t_dir / "test.jsonl").write_text("\n".join(json.dumps(r) for r in test_sub) + "\n", encoding="utf-8")

            out_dir = Path(td) / "out"
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=t_dir,
                    out_dir=out_dir,
                    generations=1,
                    candidates_per_gen=1,
                    tier_models={"fast": "mock-fast", "balanced": "mock-fast", "strong": "mock-strong"},
                    mutator_model="mock-strong",
                    api_key="mock",
                    base_url="http://127.0.0.1",
                    mode="sim_test",
                    executor_factory_override=lambda pdir: _RouteSensitiveExecutor(pdir),
                    mutator_override=_FixRouteMutator(),
                    verbose=False,
                )
            )
            self.assertEqual(lineage["final_champion_id"], "gen-1-cand-1")
            champs = lineage["champion_history"]
            self.assertEqual(len(champs), 2)
            self.assertLess(champs[0]["test_summary"]["avg_score"], 1.0)
            self.assertEqual(champs[1]["test_summary"]["avg_score"], 1.0)
            self.assertTrue((out_dir / "lineage.json").is_file())
            self.assertTrue((out_dir / "EVOLUTION_REPORT.md").is_file())
            self.assertTrue((out_dir / "champion" / "tree.yaml").is_file())

    def test_openai_compat_forwards_input_context_and_compact_non_repo_upstream_data(self) -> None:
        captured_messages: list[list[dict[str, str]]] = []

        def _fake_call_sync(self, model, messages, timeout_s):
            captured_messages.append(messages)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "ok",
                                    "referenced_files": [],
                                    "data": {"route_domain": "billing"},
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            }

        bb = {
            "billing_policy_checker": {
                "summary": "Matched manual review rule.",
                "referenced_files": [],
                "data": {"matched_rule": "rule_1", "priority": "P1", "requires_human_approval": True},
            },
            "huge_node": {
                "summary": "Large output.",
                "referenced_files": [],
                "data": {"blob": "x" * 700},
            },
        }
        # Default include_compact_data=False keeps legacy repo pruning behavior unchanged
        legacy_bb = _compact_blackboard(bb, current_tool_names=set(), include_compact_data=False)
        self.assertNotIn("data", legacy_bb["billing_policy_checker"])

        executor = OpenAICompatExecutor(
            api_key="mock",
            base_url="http://127.0.0.1/v1",
            tier_models={"fast": "m-fast", "balanced": "m-bal", "strong": "m-strong"},
            prompts_dir=MULTIBRANCH_DIR / "prompts",
        )
        task_input = {
            "user_goal": "Enterprise SLA refund request",
            "input_context": {
                "customer_tier": "enterprise",
                "order_amount_usd": 80,
                "days_since_charge": 12,
            },
        }
        node_cfg = {"id": "refund_resolver", "type": "agent", "role": "Refund Resolver", "model_tier": "strong", "tools": []}
        with mock.patch.object(OpenAICompatExecutor, "_call_sync", _fake_call_sync):
            res = asyncio.run(executor.execute(node_cfg, task_input, {}, bb))
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(captured_messages), 1)
        user_payload = json.loads(captured_messages[0][1]["content"])
        self.assertEqual(user_payload["input_context"], task_input["input_context"])
        self.assertEqual(
            user_payload["upstream_blackboard"]["billing_policy_checker"]["data"],
            bb["billing_policy_checker"]["data"],
        )
        self.assertNotIn("data", user_payload["upstream_blackboard"]["huge_node"])

    def test_uncached_list_price_usd_and_cache_immune_pareto_and_frontier(self) -> None:
        trace = NodeTrace(
            node_id="billing_policy_checker",
            node_type="agent",
            status="ok",
            latency_ms=100.0,
            llm_calls=1,
            tokens_used=1_000_000,
            prompt_tokens=900_000,
            cached_tokens=800_000,
            completion_tokens=100_000,
            model_tier="strong",
        )
        prices = {"strong": (8.0, 40.0, 0.4)}
        node_tiers = {"billing_policy_checker": "strong"}
        billed = _compute_trace_cost_usd(trace, tier_prices=prices, node_tiers=node_tiers)
        list_price = _compute_trace_cost_usd(trace, tier_prices=prices, node_tiers=node_tiers, ignore_cache=True)
        # Billed: 100k*8 + 800k*0.4 + 100k*40 = 0.8 + 0.32 + 4.0 = 5.12
        # List price: 900k*8 + 100k*40 = 7.2 + 4.0 = 11.2
        self.assertAlmostEqual(billed, 5.12, places=6)
        self.assertAlmostEqual(list_price, 11.2, places=6)

        # Cache warmup alone (billed drops 40%, uncached flat) must NOT win efficiency Pareto
        champ = {
            "avg_score": 0.98,
            "pass_rate": 0.96,
            "total_tokens": 100000,
            "avg_latency_ms": 5000.0,
            "total_cost_usd": 1.00,
            "total_uncached_cost_usd": 1.00,
        }
        cache_only = {
            "avg_score": 0.98,
            "pass_rate": 0.96,
            "total_tokens": 100000,
            "avg_latency_ms": 5000.0,
            "total_cost_usd": 0.60,
            "total_uncached_cost_usd": 1.00,
        }
        ok_cache, _, _ = pareto_compare(champ, cache_only)
        self.assertFalse(ok_cache)

        # Real structural downgrade (list-price USD drops 35%) MUST win
        real_win = {
            "avg_score": 0.98,
            "pass_rate": 0.96,
            "total_tokens": 100000,
            "avg_latency_ms": 5000.0,
            "total_cost_usd": 0.65,
            "total_uncached_cost_usd": 0.65,
        }
        ok_real, reason_real, _ = pareto_compare(champ, real_win)
        self.assertTrue(ok_real, reason_real)

        # Frontier dominance also ignores cache-only billed dips
        f_base = {
            "genome_id": "g0",
            "generation": 0,
            "train_score": 0.98,
            "train_pass_rate": 0.96,
            "train_tokens": 100000,
            "train_cost_usd": 1.00,
            "train_uncached_cost_usd": 1.00,
            "train_latency_ms": 5000.0,
        }
        f_cache = {**f_base, "genome_id": "g1", "generation": 1, "train_cost_usd": 0.60, "train_uncached_cost_usd": 1.00}
        frontier = update_pareto_frontier([f_base], f_cache)
        self.assertEqual({e["genome_id"] for e in frontier}, {"g0", "g1"})

    def test_report_renders_dual_usd_and_frontier_switch_lineage_label(self) -> None:
        lineage = {
            "task_name": "support_router_multibranch",
            "mode": "live_api",
            "timestamp": "2027-01-02T19:00:00+08:00",
            "generations": 3,
            "train_size": 50,
            "test_size": 50,
            "tier_models": {"fast": "m-fast", "balanced": "m-bal", "strong": "m-strong"},
            "heavy_model": "m-strong",
            "mutator_model": "m-strong",
            "minibatch_size": 16,
            "minibatch_pruned_count": 2,
            "merges_attempted": 1,
            "merges_promoted": 1,
            "frontier_parent_switches": 1,
            "cumulative_cost_usd": 9.36,
            "budget_exhausted": False,
            "pareto_frontier": [
                {
                    "genome_id": "gen-3-cand-2",
                    "generation": 3,
                    "train_score": 1.0,
                    "train_pass_rate": 1.0,
                    "train_tokens": 252038,
                    "train_cost_usd": 0.55401,
                    "train_uncached_cost_usd": 1.12000,
                    "train_latency_ms": 8960.0,
                }
            ],
            "champion_history": [
                {
                    "generation": 0,
                    "genome_id": "gen-0",
                    "parent_id": None,
                    "mutation": None,
                    "hypothesis": "Baseline",
                    "selection_reason": "baseline",
                    "overfit_warning": False,
                    "diff": "",
                    "train_summary": {
                        "avg_score": 0.96, "pass_rate": 0.92, "total_tokens": 270000,
                        "total_cost_usd": 1.40, "total_uncached_cost_usd": 2.10, "avg_latency_ms": 8500.0,
                    },
                    "test_summary": {
                        "avg_score": 0.98, "pass_rate": 0.94, "total_tokens": 270000,
                        "total_cost_usd": 1.30, "total_uncached_cost_usd": 2.00, "avg_latency_ms": 8000.0,
                    },
                },
                {
                    "generation": 3,
                    "genome_id": "gen-3-cand-2",
                    "parent_id": "gen-2-cand-2",
                    "mutation": {"op": "mutate_model_tier", "node_id": "refund_resolver"},
                    "hypothesis": "Downgrade refund resolver",
                    "selection_reason": "efficiency_pareto_win",
                    "overfit_warning": False,
                    "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-strong\n+balanced\n",
                    "train_summary": {
                        "avg_score": 1.0, "pass_rate": 1.0, "total_tokens": 250000,
                        "total_cost_usd": 0.55, "total_uncached_cost_usd": 1.12, "avg_latency_ms": 8900.0,
                    },
                    "test_summary": {
                        "avg_score": 0.988, "pass_rate": 0.98, "total_tokens": 270000,
                        "total_cost_usd": 0.70, "total_uncached_cost_usd": 1.28, "avg_latency_ms": 8980.0,
                    },
                },
            ],
            "all_candidates": [
                {
                    "generation": 2,
                    "genome_id": "gen-2-cand-2",
                    "parent_id": "gen-0",
                    "status": "rolled_back",
                    "mutation": {"op": "mutate_model_tier", "node_id": "incident_commander"},
                    "train_score": 0.988,
                    "reason": "kept in frontier",
                },
                {
                    "generation": 3,
                    "genome_id": "gen-3-cand-2",
                    "parent_id": "gen-2-cand-2",
                    "status": "promoted",
                    "mutation": {"op": "mutate_model_tier", "node_id": "refund_resolver"},
                    "train_score": 1.0,
                    "test_score": 0.988,
                    "reason": "efficiency_pareto_win",
                },
            ],
        }
        md = render_evolution_report(lineage)
        self.assertIn("$4.10000 (billed $2.70000)", md)
        self.assertIn("$2.40000 (billed $1.25000)", md)
        self.assertIn("$1.12000 (billed $0.55401)", md)
        self.assertIn("`mutate_model_tier` (refund_resolver; via `gen-2-cand-2`)", md)
        self.assertIn("- **Lineage Parent**: `gen-2-cand-2` (frontier switch from `gen-0`)", md)


if __name__ == "__main__":
    unittest.main()
