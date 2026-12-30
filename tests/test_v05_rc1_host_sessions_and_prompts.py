"""Unit tests for v0.5.0-rc1: specialist prompts/ SOPs, proposal_only write guard, HostSessionStore & adt resume."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from adt.engine.session import HostSessionStore, build_resume_hint
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.host_bridge import HostBridgeExecutor
from adt.tools.repo_tools import run_tool
from adt.utils.prompts import load_node_prompt

REPO_ROOT = Path(__file__).resolve().parents[1]
TREE_YAML = REPO_ROOT / "config" / "tree.yaml"
GO_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "mini_go_repo"
PASS_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "mini_py_pass_repo"


class TestV05Rc1HostSessionsAndPrompts(unittest.TestCase):
    def test_all_core_specialist_prompts_exist_and_load(self) -> None:
        for name in ("repo_mapper", "code_reader", "auditor", "architect", "debugger", "coder", "reviewer"):
            text, path = load_node_prompt(name)
            self.assertIsNotNone(text, f"Missing prompt for {name}")
            self.assertIsNotNone(path)
            self.assertIn("岗位说明书", text or "")

        # Fast-path node resolves via agent_name fallback ('fast_path_debug' -> 'debugger.md')
        fb_text, fb_path = load_node_prompt("fast_path_debug", agent_name="debugger")
        self.assertIsNotNone(fb_text)
        self.assertTrue((fb_path or "").endswith("debugger.md"))

    def test_write_tools_are_strictly_proposal_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "hello.py"
            target.write_text("print('orig')\n", encoding="utf-8")

            r1 = run_tool("edit_file", root, {"path": "hello.py", "content": "print('hacked')"})
            r2 = run_tool("write_file", root, {"path": "new.py", "content": "x = 1"})

            self.assertEqual(r1["mode"], "proposal_only")
            self.assertFalse(r1["executed"])
            self.assertEqual(r2["mode"], "proposal_only")
            self.assertFalse(r2["executed"])
            # Disk must remain completely untouched
            self.assertEqual(target.read_text(encoding="utf-8"), "print('orig')\n")
            self.assertFalse((root / "new.py").exists())

    def test_host_handoff_includes_node_prompt_and_patch_proposal_schema(self) -> None:
        engine = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=HostBridgeExecutor(step_mode=True))
        state = asyncio.run(
            engine.run(
                {
                    "user_goal": "修改 calc.py 修复加法问题",
                    "repo_path": str(PASS_FIXTURE),
                }
            )
        )
        self.assertEqual(state.route_target, "branch_build_fix")
        self.assertEqual(state.paused_at_node, "debugger")
        pkt = state.pending_handoff
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt["write_policy"], "proposal_only")
        self.assertIn("岗位说明书", pkt["node_prompt"] or "")
        self.assertIn("patch_proposal", pkt["expected_output_schema"]["data"])

    def test_host_session_store_full_step_by_step_resume_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HostSessionStore(Path(tmp) / "sessions")
            task_input = {
                "user_goal": "对这个 Go 项目做深度架构分析",
                "repo_path": str(GO_FIXTURE),
                "depth": "deep",
            }
            # Step 1: initial run pauses at repo_mapper
            e1 = BehaviorTreeEngine.from_yaml(TREE_YAML, executor=HostBridgeExecutor(step_mode=True))
            s1 = asyncio.run(e1.run(task_input))
            rec1 = store.save_from_state(TREE_YAML, task_input, {}, s1)
            sid = rec1["session_id"]
            self.assertEqual(rec1["status"], "paused")
            self.assertEqual(rec1["paused_at_node"], "repo_mapper")
            self.assertIn(sid, build_resume_hint(sid, rec1["paused_at_node"]))

            # Step 2: resume repo_mapper -> advances & pauses at code_reader (with SOP prompt!)
            rec2, s2 = asyncio.run(
                store.resume(
                    sid,
                    node_response={
                        "summary": "Go CLI + HTTP server layout mapped.",
                        "referenced_files": ["go.mod", "main.go", "server/main.go"],
                    },
                )
            )
            self.assertEqual(rec2["status"], "paused")
            self.assertEqual(rec2["paused_at_node"], "code_reader")
            self.assertIn("repo_mapper", s2.pending_handoff["upstream_blackboard"])
            self.assertIn("源码解剖师", s2.pending_handoff["node_prompt"] or "")

            # Step 3: resume code_reader -> advances & pauses at auditor
            rec3, s3 = asyncio.run(
                store.resume(
                    sid,
                    node_response={
                        "summary": "Traced main.go and server/main.go request flow.",
                        "referenced_files": ["main.go", "server/main.go"],
                    },
                )
            )
            self.assertEqual(rec3["status"], "paused")
            self.assertEqual(rec3["paused_at_node"], "auditor")
            self.assertIn("架构审计师", s3.pending_handoff["node_prompt"] or "")

            # Step 4: resume auditor with hallucinated path -> gatekeeper blocks (status='failed')
            rec_bad, s_bad = asyncio.run(
                store.resume(
                    sid,
                    node_response={
                        "summary": "Found issue in ghost file.",
                        "referenced_files": ["non_existent_ghost.go"],
                    },
                )
            )
            self.assertEqual(rec_bad["status"], "failed")
            self.assertFalse(s_bad.gatekeeper_passed)

            # Step 5: overwrite auditor response with real file -> recovers cleanly to 'completed'!
            rec_ok, s_ok = asyncio.run(
                store.resume(
                    sid,
                    node_id="auditor",
                    node_response={
                        "summary": "Verified architecture risks in server/main.go.",
                        "referenced_files": ["server/main.go"],
                    },
                )
            )
            self.assertEqual(rec_ok["status"], "completed")
            self.assertTrue(s_ok.gatekeeper_passed)
            self.assertEqual(s_ok.blackboard["referenced_files_valid_rate"], 1.0)

            # Verify sessions listing works
            listed = store.list_sessions()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["session_id"], sid)
            self.assertEqual(listed[0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
