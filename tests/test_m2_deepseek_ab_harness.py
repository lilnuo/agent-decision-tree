"""Unit tests for the M2 DeepSeek A/B benchmark harness (fairness, security, and truthful failure accounting)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from adt.executors.openai_compat import parse_llm_json
from scripts.run_m2_deepseek_ab import (
    _MockOpenAIHandler,
    estimate_deepseek_cost_usd,
    run_adt_candidate,
    run_experiment,
    score_referenced_files,
)


class TestM2DeepSeekAbHarness(unittest.TestCase):
    def test_deepseek_cache_aware_cost_calculation_supports_chat_and_flash(self) -> None:
        # deepseek-flash off-peak: miss $0.15/1M, hit $0.003/1M, out $0.60/1M
        cost_flash = estimate_deepseek_cost_usd(
            model="deepseek-flash",
            pricing_tier="off_peak",
            prompt_tokens=1_000_000,
            cached_tokens=800_000,
            completion_tokens=100_000,
        )
        self.assertEqual(cost_flash, 0.0924)

        # deepseek-chat off-peak: miss $0.135/1M, hit $0.035/1M, out $0.55/1M
        cost_chat = estimate_deepseek_cost_usd(
            model="deepseek-chat",
            pricing_tier="off_peak",
            prompt_tokens=1_000_000,
            cached_tokens=500_000,
            completion_tokens=100_000,
        )
        self.assertEqual(cost_chat, 0.14)

    def test_parse_llm_json_strips_markdown_fences(self) -> None:
        fenced = '```json\n{"summary": "ok", "referenced_files": ["README.md"], "data": {}}\n```'
        parsed = parse_llm_json(fenced)
        self.assertEqual(parsed["summary"], "ok")
        self.assertEqual(parsed["referenced_files"], ["README.md"])

    def test_score_referenced_files_precision_recall_f1_and_path_traversal_guard(self) -> None:
        # Dumping extra unrelated valid files must lower precision & F1 even if recall == 1.0
        scores = score_referenced_files(
            _REPO_ROOT,
            refs=["src/adt/__main__.py", "README.md", "pyproject.toml", "LICENSE"],
            expected_files=["src/adt/__main__.py"],
        )
        self.assertEqual(scores["valid_file_rate"], 1.0)
        self.assertEqual(scores["recall"], 1.0)
        self.assertEqual(scores["precision"], 0.25)
        self.assertEqual(scores["f1"], 0.4)

        # Workspace escape paths like ../../etc/hosts must NEVER count as valid repo files
        esc = score_referenced_files(
            _REPO_ROOT,
            refs=["../../../../etc/hosts"],
            expected_files=["src/adt/__main__.py"],
        )
        self.assertEqual(esc["valid_file_rate"], 0.0)
        self.assertEqual(esc["f1"], 0.0)

    def test_truthful_json_valid_accounting_on_malformed_llm_response(self) -> None:
        _MockOpenAIHandler.repo_root = _REPO_ROOT
        _MockOpenAIHandler.force_invalid_json = True
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            task = {
                "id": "m2-bad-json",
                "goal": "分析 CLI 入口",
                "repo_path": ".",
                "depth": "medium",
                "expected_branch": "branch_analyze",
                "expected_files": ["src/adt/__main__.py"],
            }
            res = asyncio.run(
                run_adt_candidate(
                    tree_path=_REPO_ROOT / "config" / "tree.yaml",
                    base_url=f"http://127.0.0.1:{port}/v1",
                    api_key="mock-key",
                    model="deepseek-chat",
                    task=task,
                    repo_root=_REPO_ROOT,
                )
            )
            self.assertFalse(res["json_valid"])
            self.assertFalse(res["gatekeeper_passed"])
            self.assertEqual(res["status"], "failed")
        finally:
            _MockOpenAIHandler.force_invalid_json = False
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_mock_http_end_to_end_ab_run_generates_fair_metrics_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "runs"
            cmp_md = Path(tmp) / "comparison.md"
            res = run_experiment(
                mode="mock",
                suite_path=_REPO_ROOT / "benchmarks" / "m2_real_e2e_v1.json",
                tree_path=_REPO_ROOT / "config" / "tree.yaml",
                out_dir=out_dir,
                comparison_md=cmp_md,
                model="deepseek-chat",
                pricing_tier="off_peak",
                limit=3,
            )
            self.assertEqual(res["execution_mode"], "mock_http")
            self.assertTrue(Path(res["single_json"]).is_file())
            self.assertTrue(Path(res["adt_json"]).is_file())
            self.assertTrue(cmp_md.is_file())

            single_data = json.loads(Path(res["single_json"]).read_text(encoding="utf-8"))
            adt_data = json.loads(Path(res["adt_json"]).read_text(encoding="utf-8"))
            self.assertEqual(single_data["summary"]["sample_size"], 3)
            self.assertEqual(adt_data["summary"]["sample_size"], 3)
            self.assertEqual(adt_data["summary"]["route_accuracy"], 1.0)
            self.assertIn("avg_ground_truth_f1", single_data["summary"])
            self.assertIn("avg_ground_truth_f1", adt_data["summary"])

            md_text = cmp_md.read_text(encoding="utf-8")
            self.assertIn("MOCK_HTTP", md_text)
            self.assertIn("deepseek-chat", md_text)
            self.assertIn("目标文件综合 F1", md_text)
            self.assertIn("路由分支准确率", md_text)


if __name__ == "__main__":
    unittest.main()
