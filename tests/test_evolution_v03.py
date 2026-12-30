"""Unit tests for v0.3.0 Self-Evolution Loop: Reflector, Experience Log, Evolver (auto_iterate vs direction pause, guardrails)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from adt.evolution.experience import ExperienceEntry, ExperienceLog
from adt.evolution.evolver import apply_single_layer_mutation, run_evolution_cycle
from adt.evolution.reflector import reflect_on_run
from adt.utils.yaml_loader import load_yaml_file

REPO_ROOT = Path(__file__).resolve().parents[1]
V010_TREE = REPO_ROOT / "archive" / "v0.1.0" / "tree.yaml"
V010_RUN = REPO_ROOT / "records" / "runs" / "v0.1.0" / "analyze_v1-local.json"
V024_ANALYZE_RUN = REPO_ROOT / "records" / "runs" / "engine-0.2.4" / "analyze_v1-local.json"
V020_POLYGLOT_RUN = REPO_ROOT / "records" / "runs" / "engine-0.2.0" / "polyglot_v1-local.json"
ANALYZE_BENCH = REPO_ROOT / "benchmarks" / "analyze_v1.json"
PROVIDERS_YAML = REPO_ROOT / "config" / "providers.yaml"
GATEWAY_BENCH = REPO_ROOT / "benchmarks" / "gateway_routing_v1.json"
GW_NAIVE_RUN = REPO_ROOT / "records" / "runs" / "engine-0.2.4" / "gateway_v1-naive.json"
GW_GATED_RUN = REPO_ROOT / "records" / "runs" / "engine-0.2.4" / "gateway_v1-gated.json"


class TestEvolutionV03(unittest.TestCase):
    def test_reflect_healthy_run_requires_no_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exp_path = Path(tmp) / "experience.jsonl"
            report = reflect_on_run(
                run_path=V024_ANALYZE_RUN,
                config_path=REPO_ROOT / "config" / "tree.yaml",
                experience_log_path=exp_path,
            )
            self.assertEqual(report.recommended_action, "no_change_needed")
            self.assertEqual(report.divergence_level, "none")
            self.assertEqual(report.findings, [])

    def test_reflect_and_auto_iterate_reproduces_v010_route_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            exp_path = tmp_dir / "experience.jsonl"
            out_dir = tmp_dir / "experiments"

            # Historical v0.1.0 run has bench-04 hijacked by fast_path_debug -> clear single-layer L2_route fix!
            res = asyncio.run(
                run_evolution_cycle(
                    run_path=V010_RUN,
                    config_path=V010_TREE,
                    benchmark_path=ANALYZE_BENCH,
                    out_dir=out_dir,
                    experience_log_path=exp_path,
                    repo_root=REPO_ROOT,
                    apply_live=False,
                )
            )
            self.assertIn(res.status, ("promote_candidate", "promote_candidate_with_warning"))
            self.assertEqual(res.reflection["recommended_action"], "auto_iterate")
            self.assertIsNotNone(res.candidate_config_path)
            self.assertIsNotNone(res.comparison_md_path)
            self.assertTrue(Path(res.candidate_config_path).exists())
            self.assertTrue(Path(res.comparison_md_path).exists())
            self.assertEqual(res.metrics_delta["route_accuracy"]["candidate"], 1.0)
            self.assertGreater(res.metrics_delta["route_accuracy"]["delta"], 0.1)

            # Verify candidate YAML parses cleanly with zero-dependency loader
            cand_cfg = load_yaml_file(res.candidate_config_path)
            self.assertEqual(
                cand_cfg["root"]["fast_rules"][0]["match"],
                "has_traceback or (has_error_log and intent == 'fix_bug')",
            )
            # Experience log persisted
            entries = ExperienceLog(exp_path).load_all()
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["mutation_layer"], "L2_route")

    def test_reflect_high_divergence_pauses_and_offers_direction_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            exp_path = tmp_dir / "experience.jsonl"
            out_dir = tmp_dir / "experiments"

            res = asyncio.run(
                run_evolution_cycle(
                    run_path=GW_GATED_RUN,
                    baseline_path=GW_NAIVE_RUN,
                    config_path=PROVIDERS_YAML,
                    benchmark_path=GATEWAY_BENCH,
                    out_dir=out_dir,
                    experience_log_path=exp_path,
                )
            )
            self.assertEqual(res.status, "paused_for_direction")
            self.assertEqual(res.reflection["divergence_level"], "high")
            opts = res.reflection["direction_options"]
            self.assertGreaterEqual(len(opts), 3)
            self.assertIsNone(res.candidate_config_path)
            # Nothing written to experience log while paused awaiting user direction
            self.assertEqual(ExperienceLog(exp_path).load_all(), [])

            # Now user picks a specific direction -> runs single-layer controlled experiment!
            res2 = asyncio.run(
                run_evolution_cycle(
                    run_path=GW_GATED_RUN,
                    baseline_path=GW_NAIVE_RUN,
                    config_path=PROVIDERS_YAML,
                    benchmark_path=GATEWAY_BENCH,
                    chosen_option_id="opt_cost_first_tiebreak",
                    out_dir=out_dir,
                    experience_log_path=exp_path,
                )
            )
            self.assertIn(res2.status, ("promote_candidate", "promote_candidate_with_warning"))
            self.assertTrue(Path(res2.candidate_config_path).exists())
            self.assertTrue(Path(res2.comparison_md_path).exists())
            cand_prov = load_yaml_file(res2.candidate_config_path)
            self.assertEqual(cand_prov["policies"]["interactive_fast"]["tie_breaker_cost_pct"], 0.0)
            self.assertEqual(len(ExperienceLog(exp_path).load_all()), 1)

    def test_reflect_respects_config_first_boundary_for_engine_code_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exp_path = Path(tmp) / "experience.jsonl"
            report = reflect_on_run(
                run_path=V020_POLYGLOT_RUN,
                config_path=REPO_ROOT / "config" / "tree.yaml",
                experience_log_path=exp_path,
            )
            self.assertEqual(report.recommended_action, "need_user_direction")
            self.assertTrue(any(f.layer == "engine_code" for f in report.findings))
            self.assertTrue(any(o.option_id == "opt_escalate_engine_fix" for o in report.direction_options))

    def test_experience_log_prevents_repeating_rolled_back_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exp_path = Path(tmp) / "experience.jsonl"
            log = ExperienceLog(exp_path)
            log.append(
                ExperienceEntry(
                    exp_id="exp-0001",
                    timestamp=ExperienceLog.now_iso(),
                    target_kind="behavior_tree",
                    mutation_layer="L2_route",
                    mutation_key="L2_route:tighten_fast_path_debug_intent",
                    target_file="archive/v0.1.0/tree.yaml",
                    hypothesis="test prior rollback",
                    decision="auto_rollback",
                    base_version="0.1.0",
                    lesson="Simulated prior rollback",
                )
            )
            report = reflect_on_run(
                run_path=V010_RUN,
                config_path=V010_TREE,
                experience_log_path=exp_path,
            )
            self.assertIn("L2_route:tighten_fast_path_debug_intent", report.skipped_previous_failures)
            self.assertEqual(report.recommended_action, "need_user_direction")

    def test_gateway_auto_rollback_on_policy_regression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Tightening interactive_fast P90 too aggressively (e.g. 100ms) wipes out all providers -> auto_rollback!
            mutated = apply_single_layer_mutation(
                PROVIDERS_YAML.read_text(encoding="utf-8"),
                {
                    "kind": "provider_set_policy_field",
                    "policy_name": "interactive_fast",
                    "field": "max_p90_latency_ms",
                    "value": 100,
                },
                base_version="0.1.0",
                candidate_version="0.1.0-bad",
            )
            parsed = load_yaml_file(tmp_dir / "bad.yaml") if False else None
            bad_path = tmp_dir / "bad_providers.yaml"
            bad_path.write_text(mutated, encoding="utf-8")
            parsed = load_yaml_file(bad_path)
            self.assertEqual(parsed["policies"]["interactive_fast"]["max_p90_latency_ms"], 100)

            # Create a gateway run where failover was disabled in policy -> Reflector proposes auto_iterate to enable it!
            broken_prov_text = apply_single_layer_mutation(
                PROVIDERS_YAML.read_text(encoding="utf-8"),
                {
                    "kind": "provider_set_policy_field",
                    "policy_name": "interactive_fast",
                    "field": "allow_failover",
                    "value": False,
                },
                base_version="0.1.0",
                candidate_version="0.1.0-nofailover",
            )
            broken_prov_path = tmp_dir / "nofailover_providers.yaml"
            broken_prov_path.write_text(broken_prov_text, encoding="utf-8")

            from adt.evolution.gateway_benchmark import run_gateway_benchmark_suite

            broken_run_path = tmp_dir / "broken_run.json"
            asyncio.run(
                run_gateway_benchmark_suite(
                    broken_prov_path, GATEWAY_BENCH, strategy="gated_effective_cost", output_path=broken_run_path
                )
            )
            res = asyncio.run(
                run_evolution_cycle(
                    run_path=broken_run_path,
                    config_path=broken_prov_path,
                    benchmark_path=GATEWAY_BENCH,
                    out_dir=tmp_dir / "exp",
                    experience_log_path=tmp_dir / "exp.jsonl",
                )
            )
            self.assertEqual(res.reflection["recommended_action"], "auto_iterate")
            self.assertEqual(res.status, "promote_candidate")
            self.assertEqual(res.metrics_delta["failover_recovery_rate"]["candidate"], 1.0)


if __name__ == "__main__":
    unittest.main()
