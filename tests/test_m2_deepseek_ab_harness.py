"""Unit tests for the M2 DeepSeek A/B benchmark harness (mock HTTP end-to-end verification)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.run_m2_deepseek_ab import estimate_deepseek_cost_usd, run_experiment


class TestM2DeepSeekAbHarness(unittest.TestCase):
    def test_deepseek_cache_aware_cost_calculation(self) -> None:
        # deepseek-flash off-peak: miss $0.15/1M, hit $0.003/1M, out $0.60/1M
        cost = estimate_deepseek_cost_usd(
            model="deepseek-flash",
            pricing_tier="off_peak",
            prompt_tokens=1_000_000,
            cached_tokens=800_000,
            completion_tokens=100_000,
        )
        # 0.2M * 0.15 + 0.8M * 0.003 + 0.1M * 0.60 = 0.03 + 0.0024 + 0.06 = 0.0924
        self.assertEqual(cost, 0.0924)

    def test_mock_http_end_to_end_ab_run_generates_json_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "runs"
            cmp_md = Path(tmp) / "comparison.md"
            res = run_experiment(
                mode="mock",
                suite_path=_REPO_ROOT / "benchmarks" / "m2_real_e2e_v1.json",
                tree_path=_REPO_ROOT / "config" / "tree.yaml",
                out_dir=out_dir,
                comparison_md=cmp_md,
                model="deepseek-flash",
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
            self.assertGreater(
                adt_data["summary"]["avg_valid_file_rate"],
                single_data["summary"]["avg_valid_file_rate"],
            )

            md_text = cmp_md.read_text(encoding="utf-8")
            self.assertIn("MOCK_HTTP", md_text)
            self.assertIn("deepseek-flash", md_text)
            self.assertIn("m2-01-entry-cli", md_text)


if __name__ == "__main__":
    unittest.main()
