"""Unit tests for v0.8.0 GatewayRouter + real USD cost Pareto selection and CLI refocus."""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.evolution.auto_evolve import (  # noqa: E402
    pareto_compare,
    parse_tier_prices,
    run_evolution_loop,
)
from adt.executors.base import ExecutorResult  # noqa: E402
from adt.executors.openai_compat import OpenAICompatExecutor  # noqa: E402
from adt.utils.paths import build_ssl_context, load_dotenv_if_present  # noqa: E402

STRONG_BASELINE_DIR = ROOT / "examples" / "issue_triage_strong_baseline"
PROVIDERS_YAML = ROOT / "config" / "providers.yaml"


class _CapturingMutator:
    def __init__(self, proposals: list[dict] | None = None) -> None:
        self.proposals = proposals or []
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
        return self.proposals[:num_candidates], 0


def _make_mini_task_dir(base: Path) -> Path:
    task_dir = base / "mini_triage"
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
    train_lines = (STRONG_BASELINE_DIR / "train.jsonl").read_text(encoding="utf-8").splitlines()[:2]
    test_lines = (STRONG_BASELINE_DIR / "test.jsonl").read_text(encoding="utf-8").splitlines()[:2]
    (task_dir / "train.jsonl").write_text("\n".join(train_lines) + "\n", encoding="utf-8")
    (task_dir / "test.jsonl").write_text("\n".join(test_lines) + "\n", encoding="utf-8")
    return task_dir


class TestV080CostParetoAndGatewayEvolve(unittest.TestCase):
    def test_pareto_compare_rejects_gen3_token_explosion_regression(self) -> None:
        # Exact numbers from records/runs/evolve-issue-triage-live/lineage.json (Gen 2 -> Gen 3)
        gen2_train = {
            "avg_score": 0.9667,
            "pass_rate": 0.90,
            "total_tokens": 28952,
            "avg_latency_ms": 6647.0,
            "tokens_by_model": {"gpt-6.2-astra": 19477, "gpt-6-sol": 9475},
        }
        gen3_cand2_train = {
            "avg_score": 0.9667,
            "pass_rate": 0.90,
            "total_tokens": 88426,
            "avg_latency_ms": 6634.0,
            "tokens_by_model": {"gpt-6-sol": 76442, "gpt-6.2-astra": 11984},
        }
        accepted, reason, _ = pareto_compare(
            gen2_train, gen3_cand2_train, heavy_model="gpt-6.2-astra"
        )
        self.assertFalse(accepted, f"Expected Gen 3 token explosion to be rejected, got: {reason}")
        self.assertIn("no_pareto_gain", reason)

    def test_pareto_compare_real_usd_cost_accepts_true_savings_and_rejects_cost_spike(self) -> None:
        champ = {
            "avg_score": 0.95,
            "pass_rate": 0.90,
            "total_tokens": 20000,
            "total_cost_usd": 0.10,
            "avg_latency_ms": 5000.0,
            "tokens_by_model": {"strong-m": 20000},
        }
        # Downgrade to fast model: -40% USD cost, modest token rise (+20% <= 50%), same quality -> ACCEPT
        cheaper = {
            "avg_score": 0.95,
            "pass_rate": 0.90,
            "total_tokens": 24000,
            "total_cost_usd": 0.06,
            "avg_latency_ms": 5000.0,
            "tokens_by_model": {"fast-m": 24000},
        }
        ok, reason, _ = pareto_compare(champ, cheaper, heavy_model="strong-m")
        self.assertTrue(ok, reason)
        self.assertIn("efficiency_pareto_win", reason)
        self.assertIn("usd", reason)

        # Cost rises +15% despite faster latency -> REJECT
        cost_spike = {
            "avg_score": 0.95,
            "pass_rate": 0.90,
            "total_tokens": 21000,
            "total_cost_usd": 0.115,
            "avg_latency_ms": 3000.0,
            "tokens_by_model": {"strong-m": 21000},
        }
        ok2, reason2, _ = pareto_compare(champ, cost_spike, heavy_model="strong-m")
        self.assertFalse(ok2, reason2)

        # Cheap USD on paper but total tokens explode > 1.50x -> REJECT
        tok_explosion = {
            "avg_score": 0.95,
            "pass_rate": 0.90,
            "total_tokens": 35000,
            "total_cost_usd": 0.05,
            "avg_latency_ms": 4800.0,
            "tokens_by_model": {"fast-m": 35000},
        }
        ok3, reason3, _ = pareto_compare(champ, tok_explosion, heavy_model="strong-m")
        self.assertFalse(ok3, reason3)

    def test_run_evolution_loop_with_gateway_router_tracks_real_usd_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _make_mini_task_dir(base)
            out_dir = base / "out_gw"
            train_rows = [
                json.loads(line)
                for line in (task_dir / "train.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            expected_by_goal = {r["user_goal"]: r["expected"] for r in train_rows}
            test_rows = [
                json.loads(line)
                for line in (task_dir / "test.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for r in test_rows:
                expected_by_goal[r["user_goal"]] = r["expected"]

            def _fake_call_endpoint(self_exec, base_url, api_key, model, messages, timeout_s):
                user_payload = json.loads(messages[-1]["content"])
                exp = expected_by_goal[user_payload["user_goal"]]
                content = json.dumps(
                    {
                        "summary": "Triaged ticket.",
                        "referenced_files": [],
                        "data": dict(exp),
                    }
                )
                return {
                    "choices": [{"message": {"content": content}}],
                    "usage": {
                        "prompt_tokens": 500,
                        "completion_tokens": 100,
                        "total_tokens": 600,
                    },
                }

            mutator = _CapturingMutator(
                proposals=[
                    {
                        "hypothesis": "Downgrade classifier to fast tier to cut USD cost.",
                        "expected_effect": "Lower cost with identical accuracy.",
                        "mutation": {"op": "mutate_model_tier", "node_id": "classifier", "new_tier": "fast"},
                    }
                ]
            )

            with mock.patch.object(OpenAICompatExecutor, "_call_sync_endpoint", _fake_call_endpoint):
                lineage = asyncio.run(
                    run_evolution_loop(
                        task_dir=task_dir,
                        out_dir=out_dir,
                        generations=1,
                        candidates_per_gen=1,
                        tier_models={
                            "fast": "deepseek/deepseek-v4.1-flash",
                            "balanced": "deepseek/deepseek-v4.1-flash",
                            "strong": "kimi-k3.2-flash",
                        },
                        mutator_model="kimi-k3.2-flash",
                        api_key="test-key",
                        base_url="https://example.invalid/v1",
                        providers_path=PROVIDERS_YAML,
                        gateway_strategy="gated_effective_cost",
                        mutator_override=mutator,
                        concurrency=2,
                        verbose=False,
                    )
                )

            self.assertTrue(lineage["pricing_enabled"])
            self.assertEqual(lineage["final_champion_id"], "gen-1-cand-1")
            gen0_train = lineage["champion_history"][0]["train_summary"]
            gen0_test = lineage["champion_history"][0]["test_summary"]
            gen1_train = lineage["champion_history"][1]["train_summary"]
            self.assertIsInstance(gen0_train["total_cost_usd"], float)
            self.assertGreater(gen0_train["total_cost_usd"], 0.0)
            self.assertIsInstance(gen0_test["total_cost_usd"], float)
            self.assertGreater(gen0_test["total_cost_usd"], 0.0)
            self.assertLess(gen1_train["total_cost_usd"], gen0_train["total_cost_usd"])

            self.assertEqual(len(mutator.seen_train_evals), 1)
            self.assertGreater(mutator.seen_train_evals[0]["total_cost_usd"], 0.0)
            self.assertTrue(mutator.seen_train_evals[0]["cost_by_model"])

            report = (out_dir / "EVOLUTION_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("Cost (USD)", report)
            self.assertIn("$0.", report)

    def test_run_evolution_loop_with_tier_prices_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _make_mini_task_dir(base)
            out_dir = base / "out_prices"
            parsed = parse_tier_prices('{"fast":[0.10,0.40],"balanced":[0.50,1.50],"strong":[2.00,8.00]}')

            class _FakeExec:
                mode = "fake"

                async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                    tier = str(node_cfg.get("model_tier", "strong"))
                    return ExecutorResult(
                        node_id=str(node_cfg["id"]),
                        status="ok",
                        summary="ok",
                        referenced_files=[],
                        data={
                            "category": "bug",
                            "severity": "P2",
                            "owner_team": "backend",
                            "needs_immediate_page": False,
                        },
                        llm_calls=1,
                        tokens_used=1200,
                        prompt_tokens=1000,
                        completion_tokens=200,
                        provider_id=f"model-{tier}",
                    )

            mutator = _CapturingMutator(
                proposals=[
                    {
                        "hypothesis": "Downgrade classifier to fast tier.",
                        "mutation": {"op": "mutate_model_tier", "node_id": "classifier", "new_tier": "fast"},
                    }
                ]
            )
            lineage = asyncio.run(
                run_evolution_loop(
                    task_dir=task_dir,
                    out_dir=out_dir,
                    generations=1,
                    candidates_per_gen=1,
                    tier_models={"fast": "m-fast", "balanced": "m-bal", "strong": "m-strong"},
                    mutator_model="m-strong",
                    api_key="test-key",
                    base_url="https://example.invalid/v1",
                    tier_prices=parsed,
                    executor_factory_override=lambda _p: _FakeExec(),
                    mutator_override=mutator,
                    verbose=False,
                )
            )
            self.assertTrue(lineage["pricing_enabled"])
            # Gen 0: 2 train tasks * 3 strong nodes * ((1000*2 + 200*8)/1e6) = 6 * 0.0036 = 0.0216
            gen0_cost = lineage["champion_history"][0]["train_summary"]["total_cost_usd"]
            self.assertAlmostEqual(gen0_cost, 0.0216, places=6)
            # Gen 1: 1 fast node (0.00018) + 2 strong nodes (0.0072) per task * 2 = 0.01476
            gen1_cost = lineage["champion_history"][1]["train_summary"]["total_cost_usd"]
            self.assertAlmostEqual(gen1_cost, 0.01476, places=6)
            self.assertEqual(lineage["final_champion_id"], "gen-1-cand-1")

    def test_cli_refocus_removed_legacy_subcommands_and_added_cost_flags(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")

        help_proc = subprocess.run(
            [sys.executable, "-m", "adt", "evolve-loop", "--help"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        self.assertIn("--providers", help_proc.stdout)
        self.assertIn("--gateway-strategy", help_proc.stdout)
        self.assertIn("--tier-prices", help_proc.stdout)

        for removed in ("review-pr", "reflect", "evolve"):
            proc = subprocess.run(
                [sys.executable, "-m", "adt", removed, "--help"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(proc.returncode, 0, f"Removed subcommand '{removed}' should fail")

    def test_load_dotenv_if_present_sets_missing_keys_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / ".env").write_text(
                "\n".join(
                    [
                        "# comment line",
                        "ADT_TEST_DOTENV_A=hello",
                        'export ADT_TEST_DOTENV_B="quoted value"',
                        "ADT_TEST_DOTENV_EXISTING=should_not_override",
                        "INVALID-KEY=ignored",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"ADT_TEST_DOTENV_EXISTING": "keep_me"}, clear=False):
                os.environ.pop("ADT_TEST_DOTENV_A", None)
                os.environ.pop("ADT_TEST_DOTENV_B", None)
                loaded = load_dotenv_if_present([d])
                self.assertEqual(loaded, ["ADT_TEST_DOTENV_A", "ADT_TEST_DOTENV_B"])
                self.assertEqual(os.environ["ADT_TEST_DOTENV_A"], "hello")
                self.assertEqual(os.environ["ADT_TEST_DOTENV_B"], "quoted value")
                self.assertEqual(os.environ["ADT_TEST_DOTENV_EXISTING"], "keep_me")

    def test_build_ssl_context_enforces_cert_verification(self) -> None:
        ctx = build_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)

    def test_run_evolution_loop_fails_fast_when_gen0_all_llm_calls_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_dir = _make_mini_task_dir(base)
            out_dir = base / "out_failfast"

            class _FailingExec:
                mode = "fake"

                async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                    return ExecutorResult(
                        node_id=str(node_cfg["id"]),
                        status="failed",
                        error="HTTP 401 Unauthorized",
                        llm_calls=1,
                        tokens_used=None,
                    )

            mutator = _CapturingMutator()
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    run_evolution_loop(
                        task_dir=task_dir,
                        out_dir=out_dir,
                        generations=1,
                        candidates_per_gen=1,
                        tier_models={"fast": "m-fast", "balanced": "m-bal", "strong": "m-strong"},
                        mutator_model="m-strong",
                        api_key="test-key",
                        base_url="https://example.invalid/v1",
                        executor_factory_override=lambda _p: _FailingExec(),
                        mutator_override=mutator,
                        verbose=False,
                    )
                )
            self.assertIn("Gen 0 evaluation failed completely", str(ctx.exception))
            self.assertIn("HTTP 401 Unauthorized", str(ctx.exception))
            self.assertEqual(len(mutator.seen_train_evals), 0)


if __name__ == "__main__":
    unittest.main()
