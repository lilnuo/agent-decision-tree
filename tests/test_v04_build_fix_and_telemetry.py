"""Unit tests for v0.4.0: real git_diff, safe run_tests, tests_pass_if_code_changed gatekeeper, live telemetry & quality breaker."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.benchmark import run_benchmark_suite
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.executors.openai_compat import OpenAICompatExecutor
from adt.gateway.router import GatewayRouter, RoutingRequest
from adt.gateway.telemetry import ProviderTelemetryStore
from adt.tools.repo_tools import git_diff_summary, run_tests_safe

REPO_ROOT = Path(__file__).resolve().parents[1]
TREE_YAML = REPO_ROOT / "config" / "tree.yaml"
PROVIDERS_YAML = REPO_ROOT / "config" / "providers.yaml"
BUILD_FIX_BENCH = REPO_ROOT / "benchmarks" / "build_fix_v1.json"
PASS_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "mini_py_pass_repo"
FAIL_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "mini_py_fail_repo"


class _HallucinatingProviderExecutor(OpenAICompatExecutor):
    """Simulates a shady 'FP8' provider that returns hallucinated file paths while secondary returns real files."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.calls: list[str] = []

    def _call_sync_endpoint(
        self,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        timeout_s: float,
    ) -> dict[str, Any]:
        self.calls.append(base_url)
        # OpenRouter (Ornn) hallucinates missing file; DeepSeek Official returns valid README.md
        if "openrouter.ai" in base_url:
            refs = ["hallucinated_ghost_file.py"]
        else:
            refs = ["README.md"]
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": f"Response from {base_url}",
                                "referenced_files": refs,
                                "data": {},
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200},
        }


class TestV04BuildFixAndTelemetry(unittest.TestCase):
    def test_git_diff_summary_detects_modified_code_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=str(root), capture_output=True, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=str(root), check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), capture_output=True, check=True)

            clean = git_diff_summary(root)
            self.assertTrue(clean["is_git_repo"])
            self.assertFalse(clean["has_code_changes"])

            (root / "app.py").write_text("x = 2\n", encoding="utf-8")
            dirty = git_diff_summary(root)
            self.assertTrue(dirty["has_code_changes"])
            self.assertIn("app.py", dirty["changed_files"])
            self.assertIn("+x = 2", dirty["diff_excerpt"])

    def test_run_tests_safe_pass_fail_and_security_guard(self) -> None:
        # Temporarily ensure nested guard env isn't blocking our direct fixture tests
        prev = os.environ.pop("ADT_INSIDE_RUN_TESTS", None)
        try:
            ok_res = run_tests_safe(PASS_FIXTURE)
            self.assertTrue(ok_res["executed"])
            self.assertTrue(ok_res["passed"])
            self.assertEqual(ok_res["returncode"], 0)

            fail_res = run_tests_safe(FAIL_FIXTURE)
            self.assertTrue(fail_res["executed"])
            self.assertFalse(fail_res["passed"])
            self.assertNotEqual(fail_res["returncode"], 0)

            # Disallowed shell binary must be rejected cleanly
            bad_cmd = run_tests_safe(PASS_FIXTURE, test_cmd=["rm", "-rf", "/"])
            self.assertFalse(bad_cmd["executed"])
            self.assertEqual(bad_cmd["reason"], "disallowed_command")

            # Shell metacharacter must be rejected cleanly
            bad_meta = run_tests_safe(PASS_FIXTURE, test_cmd=["python3", "-c", "print(1); import os"])
            self.assertFalse(bad_meta["executed"])
            self.assertEqual(bad_meta["reason"], "disallowed_command")
        finally:
            if prev is not None:
                os.environ["ADT_INSIDE_RUN_TESTS"] = prev

    def test_gatekeeper_enforces_tests_pass_if_code_changed(self) -> None:
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=LocalDeterministicExecutor())
        # Passing repo with code_changed=True -> gatekeeper MUST PASS
        s_pass = asyncio.run(
            engine.run(
                {
                    "user_goal": "实现新功能并跑单测",
                    "repo_path": str(PASS_FIXTURE),
                    "code_changed": True,
                    "enable_test_runner": True,
                }
            )
        )
        self.assertEqual(s_pass.route_target, "branch_build_fix")
        self.assertTrue(s_pass.gatekeeper_passed)
        self.assertTrue(s_pass.blackboard["latest_run_tests"]["passed"])

        # Failing repo with code_changed=True -> gatekeeper MUST FAIL and report tests_pass_if_code_changed!
        s_fail = asyncio.run(
            engine.run(
                {
                    "user_goal": "修改代码修复 bug",
                    "repo_path": str(FAIL_FIXTURE),
                    "code_changed": True,
                    "enable_test_runner": True,
                }
            )
        )
        self.assertEqual(s_fail.route_target, "branch_build_fix")
        self.assertFalse(s_fail.gatekeeper_passed)
        self.assertTrue(any("tests_pass_if_code_changed" in msg for msg in s_fail.gatekeeper_issues))

    def test_build_fix_v1_benchmark_suite(self) -> None:
        rep = asyncio.run(run_benchmark_suite(TREE_YAML, BUILD_FIX_BENCH, repo_root=REPO_ROOT))
        self.assertEqual(rep["summary"]["task_count"], 4)
        self.assertEqual(rep["summary"]["route_accuracy"], 1.0)
        self.assertEqual(rep["summary"]["gatekeeper_pass_rate"], 1.0)
        self.assertEqual(rep["summary"]["test_gate_accuracy"], 1.0)

    def test_live_telemetry_p90_override_and_jsonl_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t_path = Path(tmp) / "telemetry.jsonl"
            store = ProviderTelemetryStore(window_size=10, min_latency_samples=3, path=t_path)
            # Static providers.yaml says ornn_fp8 has p90=680ms, but live latency degraded to >2000ms!
            store.record_transport("ornn_fp8_ds_v41_flash", latency_ms=2100.0, ok=True)
            store.record_transport("ornn_fp8_ds_v41_flash", latency_ms=2400.0, ok=True)
            store.record_transport("ornn_fp8_ds_v41_flash", latency_ms=2600.0, ok=True)

            # Reload from JSONL to verify cross-process persistence
            reloaded = ProviderTelemetryStore(window_size=10, min_latency_samples=3, path=t_path)
            router = GatewayRouter.from_yaml(PROVIDERS_YAML, telemetry=reloaded)
            trace = router.plan(RoutingRequest(tier="fast", policy_name="interactive_fast"))
            self.assertEqual(trace.selected_provider_id, "deepseek_official_v41_flash")
            evals = {e.provider_id: e for e in trace.evaluated_candidates}
            ornn = evals["ornn_fp8_ds_v41_flash"]
            self.assertFalse(ornn.passed_hard_gates)
            self.assertEqual(ornn.p90_source, "live_telemetry")
            self.assertEqual(ornn.p90_latency_ms, 2600.0)
            self.assertTrue(any("live_telemetry" in r for r in ornn.reject_reasons))

    def test_gatekeeper_quality_feedback_trips_gateway_breaker(self) -> None:
        store = ProviderTelemetryStore(min_quality_samples=2, max_gatekeeper_fail_rate=0.40)
        router = GatewayRouter.from_yaml(PROVIDERS_YAML, telemetry=store)
        executor = _HallucinatingProviderExecutor(gateway_router=router)
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=executor)

        # Run 1: repo_mapper routes to ornn_fp8 (OpenRouter), hallucinates missing file -> gatekeeper fails & feeds back!
        # Retries inside run (max_retries=2 -> 3 attempts): after 2 quality failures, Quality Breaker trips OPEN,
        # so the 3rd attempt automatically routes to deepseek_official (returns valid README.md) and PASSES!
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
        self.assertTrue(router.circuit_breaker.is_open("ornn_fp8_ds_v41_flash"))
        # Confirm it started on OpenRouter and automatically recovered via DeepSeek Official!
        self.assertTrue(any("openrouter.ai" in u for u in executor.calls))
        self.assertTrue(any("deepseek.com" in u for u in executor.calls))


if __name__ == "__main__":
    unittest.main()
