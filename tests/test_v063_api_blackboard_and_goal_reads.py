"""Unit tests for ISS-031..034: OpenAI executor upstream_blackboard, goal-targeted reading, and chunk continuation."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.executors.openai_compat import OpenAICompatExecutor  # noqa: E402
from adt.tools.repo_tools import list_dir, read_entrypoints_bundle  # noqa: E402


class TestV063ApiBlackboardAndGoalReads(unittest.TestCase):
    def test_iss031_openai_compat_forwards_upstream_blackboard(self) -> None:
        captured: list[dict] = []

        class _CapturingExecutor(OpenAICompatExecutor):
            def _call_sync(self, model, messages, timeout_s):
                captured.append(json.loads(messages[1]["content"]))
                return {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "summary": "used upstream findings",
                                        "referenced_files": ["src/adt/gateway/router.py"],
                                        "data": {},
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                }

        ex = _CapturingExecutor(api_key="test-key")
        res = asyncio.run(
            ex.execute(
                node_cfg={"id": "code_reader", "role": "源码解剖师", "model_tier": "strong"},
                task_input={"user_goal": "审计网关路由"},
                tool_facts={"read_file": {"files": []}},
                blackboard={
                    "repo_mapper": {
                        "summary": "核心网关模块位于 src/adt/gateway/router.py",
                        "referenced_files": ["src/adt/gateway/router.py"],
                        "data": {"primary_language": "Python"},
                    }
                },
            )
        )
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(captured), 1)
        self.assertIn("upstream_blackboard", captured[0])
        self.assertIn("repo_mapper", captured[0]["upstream_blackboard"])
        self.assertIn("router.py", captured[0]["upstream_blackboard"]["repo_mapper"]["summary"])

    def test_iss032_goal_targeted_reads_and_chunk_continuation(self) -> None:
        listing = list_dir(ROOT, max_depth=8, max_files=300)
        # 1. Gateway audit goal MUST surface src/adt/gateway/router.py & telemetry.py directly!
        b1 = read_entrypoints_bundle(
            ROOT,
            listing=listing,
            goal="审计多供应商 LLM 网关的硬门槛过滤与滑动窗口熔断实现",
            max_files=3,
            max_lines_per_file=80,
        )
        read_paths = [f["path"] for f in b1["files"]]
        self.assertIn("src/adt/gateway/router.py", read_paths)
        self.assertIn("src/adt/gateway/telemetry.py", read_paths)

        # 2. If src/adt/__main__.py was already read lines 1-80, goal-targeted continuation reads lines 81-160!
        b2 = read_entrypoints_bundle(
            ROOT,
            listing=listing,
            goal="分析 CLI 入口和子命令分发逻辑",
            exclude_paths=["src/adt/__main__.py"],
            read_line_ranges={"src/adt/__main__.py": 80},
            max_files=3,
            max_lines_per_file=80,
        )
        main_entry = next((f for f in b2["files"] if f["path"] == "src/adt/__main__.py"), None)
        self.assertIsNotNone(main_entry, f"Expected chunk continuation of __main__.py, got {[f['path'] for f in b2['files']]}")
        self.assertEqual(main_entry["lines_shown"], "81-160")


if __name__ == "__main__":
    unittest.main()
