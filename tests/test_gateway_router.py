"""Unit tests for LLM Gateway Router: Hard Gates, Cache-Aware Effective Cost, Sticky Affinity, Failover, Circuit Breaker, and Executor Integration."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.gateway_benchmark import (
    generate_gateway_comparison_markdown,
    run_gateway_benchmark_suite,
)
from adt.executors.openai_compat import OpenAICompatExecutor
from adt.gateway.router import (
    CircuitBreaker,
    GatewayRouter,
    ProviderProfile,
    RoutingRequest,
    compute_effective_cost_usd,
)
from adt.utils.yaml_loader import load_yaml_file

REPO_ROOT = Path(__file__).resolve().parents[1]
PROVIDERS_YAML = REPO_ROOT / "config" / "providers.yaml"
TREE_YAML = REPO_ROOT / "config" / "tree.yaml"
GATEWAY_BENCH_JSON = REPO_ROOT / "benchmarks" / "gateway_routing_v1.json"


class _FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _MockGatewayOpenAIExecutor(OpenAICompatExecutor):
    """Subclasses OpenAICompatExecutor to mock HTTP calls without network."""

    def __init__(self, fail_models: set[str] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_models = fail_models or set()
        self.called_endpoints: list[tuple[str, str]] = []

    def _call_sync_endpoint(
        self,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        timeout_s: float,
    ) -> dict[str, Any]:
        self.called_endpoints.append((base_url, model))
        if f"{base_url}|{model}" in self.fail_models or model in self.fail_models:
            raise OSError(f"Simulated 503 for {base_url} / {model}")
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": f"Mocked response from {model}",
                                "referenced_files": ["README.md"],
                                "data": {"model": model},
                            }
                        )
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 10000,
                "completion_tokens": 1000,
                "total_tokens": 11000,
                "prompt_tokens_details": {"cached_tokens": 6000},
            },
        }


class TestGatewayRouter(unittest.TestCase):
    def test_yaml_loader_parses_providers_config(self) -> None:
        cfg = load_yaml_file(PROVIDERS_YAML)
        self.assertEqual(cfg["version"], "0.1.0")
        self.assertIn("interactive_fast", cfg["policies"])
        self.assertIn("batch_offline", cfg["policies"])
        self.assertGreaterEqual(len(cfg["providers"]), 6)

    def test_hard_gates_reject_baidu_discount_and_int4_on_interactive(self) -> None:
        router = GatewayRouter.from_yaml(PROVIDERS_YAML, strategy="gated_effective_cost")
        trace = router.plan(
            RoutingRequest(
                tier="fast",
                policy_name="interactive_fast",
                estimated_input_tokens=10000,
                estimated_output_tokens=1000,
                expected_cache_hit_rate=0.0,
            )
        )
        self.assertEqual(trace.selected_provider_id, "ornn_fp8_ds_v41_flash")
        self.assertEqual(
            trace.ranked_failover_chain,
            ["ornn_fp8_ds_v41_flash", "deepseek_official_v41_flash"],
        )
        evals = {e.provider_id: e for e in trace.evaluated_candidates}
        self.assertFalse(evals["baidu_openrouter_ds_v41_flash"].passed_hard_gates)
        self.assertTrue(any("p90_latency_ms" in r for r in evals["baidu_openrouter_ds_v41_flash"].reject_reasons))
        self.assertIn("quantization_undeclared", evals["baidu_openrouter_ds_v41_flash"].reject_reasons)
        self.assertIn("region_undeclared", evals["baidu_openrouter_ds_v41_flash"].reject_reasons)
        self.assertFalse(evals["budget_int4_proxy"].passed_hard_gates)
        self.assertIn("quantization_disallowed(int4)", evals["budget_int4_proxy"].reject_reasons)

    def test_cache_aware_effective_cost_and_sticky_affinity(self) -> None:
        router = GatewayRouter.from_yaml(PROVIDERS_YAML, strategy="gated_effective_cost")
        # With sticky_provider_id on deepseek_official and 90% cache hit, staying beats cold-switching to Ornn
        trace = router.plan(
            RoutingRequest(
                tier="fast",
                policy_name="interactive_fast",
                estimated_input_tokens=80000,
                estimated_output_tokens=1000,
                expected_cache_hit_rate=0.90,
                sticky_provider_id="deepseek_official_v41_flash",
            )
        )
        self.assertEqual(trace.selected_provider_id, "deepseek_official_v41_flash")
        evals = {e.provider_id: e for e in trace.evaluated_candidates}
        self.assertEqual(evals["deepseek_official_v41_flash"].effective_cache_hit_rate, 0.90)
        self.assertEqual(evals["ornn_fp8_ds_v41_flash"].effective_cache_hit_rate, 0.0)
        self.assertLess(
            evals["deepseek_official_v41_flash"].effective_cost_usd,
            evals["ornn_fp8_ds_v41_flash"].effective_cost_usd,
        )

    def test_circuit_breaker_trips_and_recovers_after_cooldown(self) -> None:
        clock = _FakeClock(100.0)
        cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=60.0, clock=clock)
        router = GatewayRouter.from_yaml(PROVIDERS_YAML, strategy="gated_effective_cost", circuit_breaker=cb)

        async def _fail_ornn(prov: ProviderProfile) -> dict[str, Any]:
            if prov.id == "ornn_fp8_ds_v41_flash":
                raise RuntimeError("HTTP 503")
            return {"ok": True, "prompt_tokens": 2000, "cached_tokens": 0, "completion_tokens": 500}

        # 1st failure -> fails over to deepseek_official (failure count = 1, circuit still closed)
        resp1, t1 = asyncio.run(router.execute_with_failover(RoutingRequest(tier="fast"), _fail_ornn))
        self.assertIsNotNone(resp1)
        self.assertEqual(t1.final_provider_id, "deepseek_official_v41_flash")
        self.assertTrue(t1.recovered_via_failover)
        self.assertFalse(cb.is_open("ornn_fp8_ds_v41_flash"))

        # 2nd failure -> trips circuit OPEN
        resp2, t2 = asyncio.run(router.execute_with_failover(RoutingRequest(tier="fast"), _fail_ornn))
        self.assertIsNotNone(resp2)
        self.assertTrue(cb.is_open("ornn_fp8_ds_v41_flash"))

        # 3rd call -> skips Ornn at Hard Gate stage (0 failed attempts!)
        resp3, t3 = asyncio.run(router.execute_with_failover(RoutingRequest(tier="fast"), _fail_ornn))
        self.assertIsNotNone(resp3)
        self.assertEqual(t3.final_provider_id, "deepseek_official_v41_flash")
        self.assertEqual(len(t3.attempts), 1)
        self.assertEqual(t3.failover_count, 0)

        # After cooldown -> circuit closes again
        clock.advance(61.0)
        self.assertFalse(cb.is_open("ornn_fp8_ds_v41_flash"))

    def test_behavior_tree_engine_with_gateway_routed_executor_failover_and_trace(self) -> None:
        # Fail OpenRouter (Ornn) -> must failover inside OpenAICompatExecutor to DeepSeek Official and record full trace!
        executor = _MockGatewayOpenAIExecutor(
            fail_models={"https://openrouter.ai/api/v1|deepseek/deepseek-v4.1-flash"},
            providers_path=PROVIDERS_YAML,
            gateway_strategy="gated_effective_cost",
        )
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=executor)
        state = asyncio.run(
            engine.run(
                {
                    "user_goal": "分析项目目录结构",
                    "repo_path": str(REPO_ROOT),
                    "depth": "shallow",
                }
            )
        )
        self.assertTrue(state.gatekeeper_passed)
        self.assertIsNotNone(state.total_estimated_cost_usd)
        self.assertGreater(state.total_estimated_cost_usd or 0.0, 0.0)

        mapper_traces = [t for t in state.traces if t.node_id == "repo_mapper"]
        self.assertEqual(len(mapper_traces), 1)
        mt = mapper_traces[0]
        self.assertEqual(mt.provider_id, "deepseek_official_v41_flash")
        self.assertEqual(mt.prompt_tokens, 10000)
        self.assertEqual(mt.cached_tokens, 6000)
        self.assertEqual(mt.completion_tokens, 1000)
        self.assertIsNotNone(mt.gateway_trace)
        self.assertTrue(mt.gateway_trace["recovered_via_failover"])
        self.assertEqual(len(mt.gateway_trace["attempts"]), 2)

    def test_gateway_benchmark_and_comparator_no_fabrication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            naive_json = tmp_dir / "naive.json"
            gated_json = tmp_dir / "gated.json"
            cmp_md = tmp_dir / "cmp.md"

            rep_naive = asyncio.run(
                run_gateway_benchmark_suite(
                    PROVIDERS_YAML, GATEWAY_BENCH_JSON, strategy="naive_cheapest", output_path=naive_json
                )
            )
            rep_gated = asyncio.run(
                run_gateway_benchmark_suite(
                    PROVIDERS_YAML, GATEWAY_BENCH_JSON, strategy="gated_effective_cost", output_path=gated_json
                )
            )
            self.assertEqual(rep_gated["summary"]["hard_gate_compliance_rate"], 1.0)
            self.assertEqual(rep_gated["summary"]["expected_provider_accuracy"], 1.0)
            self.assertEqual(rep_gated["summary"]["recoverable_success_rate"], 1.0)
            self.assertGreater(
                rep_gated["summary"]["hard_gate_compliance_rate"],
                rep_naive["summary"]["hard_gate_compliance_rate"],
            )
            self.assertIsNone(rep_gated["summary"]["live_api_p90_latency_ms"])

            md = generate_gateway_comparison_markdown(naive_json, gated_json, output_md_path=cmp_md)
            self.assertIn("`N/A`（未实测）", md)
            self.assertTrue(cmp_md.exists())


if __name__ == "__main__":
    unittest.main()
