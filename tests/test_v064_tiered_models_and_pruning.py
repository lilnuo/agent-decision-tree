"""Unit tests for v0.6.4 tiered models, prompt-budget pruning, and targeted gatekeeper retries."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.engine.tree_engine import BehaviorTreeEngine  # noqa: E402
from adt.executors.base import ExecutorResult  # noqa: E402
from adt.executors.openai_compat import (  # noqa: E402
    OpenAICompatExecutor,
    _compact_blackboard,
    _compact_tool_facts,
)


class TestV064TieredModelsAndPruning(unittest.TestCase):
    def test_compact_tool_facts_and_blackboard_prune_input_bloat(self) -> None:
        huge_files = [f"records/runs/run_{i}.json" for i in range(120)] + [f"src/adt/mod_{i}.py" for i in range(60)]
        facts = {
            "list_dir": {"exists": True, "files": huge_files, "total_files": len(huge_files)},
            "read_file": {
                "files": [
                    {"path": f"src/adt/mod_{i}.py", "content": "X" * 6000, "exists": True}
                    for i in range(4)
                ]
            },
            "search_code": {"hits": [{"path": "a.py", "line": i, "snippet": "def f():"} for i in range(20)]},
        }
        pruned_fast = _compact_tool_facts(facts, "fast")
        self.assertEqual(len(pruned_fast["list_dir"]["files"]), 30)
        self.assertTrue(all(f.startswith("src/adt/") for f in pruned_fast["list_dir"]["files"]))
        self.assertEqual(len(pruned_fast["read_file"]["files"]), 2)
        self.assertLessEqual(len(pruned_fast["read_file"]["files"][0]["content"]), 2300)
        self.assertEqual(len(pruned_fast["search_code"]["hits"]), 5)

        bb = {
            "dep_scanner": {
                "scan_manifests": {"primary_language": "Python", "manifests": ["a"] * 20, "detected_stack": ["Python"]},
                "detect_entrypoints": {"code_entrypoints": [f"e{i}.py" for i in range(10)], "doc_entrypoints": ["README.md"]},
            },
            "repo_mapper": {
                "summary": "S" * 900,
                "referenced_files": [f"f{i}.py" for i in range(12)],
                "data": {"huge_blob": "B" * 5000},
            },
        }
        compact_bb = _compact_blackboard(bb, current_tool_names=set())
        self.assertEqual(len(compact_bb["dep_scanner"]["code_entrypoints"]), 5)
        self.assertNotIn("manifests", compact_bb["dep_scanner"])
        self.assertLessEqual(len(compact_bb["repo_mapper"]["summary"]), 420)
        self.assertNotIn("data", compact_bb["repo_mapper"])

    def test_targeted_gatekeeper_retry_reuses_valid_upstream_node(self) -> None:
        calls: dict[str, int] = {"node_ok": 0, "node_bad": 0}

        class _MixedExec:
            mode = "mock_retry"

            async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                nid = node_cfg["id"]
                calls[nid] += 1
                if nid == "node_ok":
                    return ExecutorResult(
                        node_id=nid,
                        status="ok",
                        summary="valid upstream",
                        referenced_files=["README.md"],
                        llm_calls=1,
                    )
                # First call hallucinates nonexistent file; second call fixes it
                if calls[nid] == 1:
                    return ExecutorResult(
                        node_id=nid,
                        status="ok",
                        summary="bad ref",
                        referenced_files=["nonexistent_hallucination.py"],
                        llm_calls=1,
                    )
                return ExecutorResult(
                    node_id=nid,
                    status="ok",
                    summary="fixed ref",
                    referenced_files=["pyproject.toml"],
                    llm_calls=1,
                )

        cfg = {
            "version": "test",
            "settings": {"max_retries_per_node": 2},
            "root": {"fast_rules": [], "branches": [{"condition": "True", "target": "seq"}]},
            "branches": {
                "seq": {
                    "id": "seq",
                    "type": "sequence",
                    "children": [
                        {"id": "node_ok", "type": "agent", "tools": []},
                        {"id": "node_bad", "type": "agent", "tools": []},
                    ],
                }
            },
            "gatekeeper": {"deterministic_checks": ["referenced_files_exist", "output_schema_valid"]},
        }
        st = asyncio.run(BehaviorTreeEngine(cfg, executor=_MixedExec()).run({"user_goal": "test", "repo_path": str(ROOT)}))
        self.assertTrue(st.gatekeeper_passed)
        self.assertEqual(st.retries, 1)
        # node_ok must NOT be re-executed on retry! Only node_bad re-runs!
        self.assertEqual(calls["node_ok"], 1)
        self.assertEqual(calls["node_bad"], 2)

    def test_openai_compat_uses_tiered_models_and_records_provider_id(self) -> None:
        used_models: list[str] = []

        class _TierExec(OpenAICompatExecutor):
            def _call_sync(self, model, messages, timeout_s):
                used_models.append(model)
                return {
                    "choices": [{"message": {"content": json.dumps({"summary": "ok", "referenced_files": ["README.md"], "data": {}})}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
                }

        ex = _TierExec(
            api_key="k",
            tier_models={"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.3-astra"},
        )
        r_fast = asyncio.run(ex.execute({"id": "repo_mapper", "model_tier": "fast"}, {"user_goal": "g"}, {}, {}))
        r_bal = asyncio.run(ex.execute({"id": "reviewer", "model_tier": "balanced"}, {"user_goal": "g"}, {}, {}))
        r_str = asyncio.run(ex.execute({"id": "code_reader", "model_tier": "strong"}, {"user_goal": "g"}, {}, {}))
        self.assertEqual(used_models, ["gpt-6-sol", "gpt-6.2-sol", "gpt-6.3-astra"])
        self.assertEqual([r_fast.provider_id, r_bal.provider_id, r_str.provider_id], used_models)


if __name__ == "__main__":
    unittest.main()
