import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.engine.artifacts import ArtifactManager, atomic_write_text  # noqa: E402
from adt.engine.gatekeeper import run_deterministic_gatekeeper  # noqa: E402
from adt.engine.session import HostSessionStore  # noqa: E402
from adt.engine.state import TaskState  # noqa: E402
from adt.engine.tree_engine import BehaviorTreeEngine  # noqa: E402
from adt.executors.base import ExecutorResult  # noqa: E402
from adt.tools.repo_tools import (  # noqa: E402
    git_diff_summary,
    read_file_safe,
    run_tests_safe,
    working_tree_fingerprint,
)

TREE_PATH = ROOT / "config" / "tree.yaml"


def _init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


class TestV05Rc5M1ReliabilityAndE2E(unittest.TestCase):
    def test_iss024_git_diff_excludes_secret_files_and_redacts_inline_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / ".env").write_text("API_KEY=initial_val\n", encoding="utf-8")
            (repo / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
            _init_git_repo(repo)

            # Mutate both .env (secret file) and app.py (with an inline token & private key block)
            (repo / ".env").write_text("API_KEY=super_secret_env_value_99999\n", encoding="utf-8")
            (repo / "app.py").write_text(
                "def greet():\n"
                "    # safe change\n"
                "    tok = 'sk-abcdefghijklmnopqrstuvwxyz123456'\n"
                "    pem = '''-----BEGIN RSA PRIVATE KEY-----\n"
                "MIIBOgIBAAJBALeakSecretBody\n"
                "-----END RSA PRIVATE KEY-----'''\n"
                "    return 'hello'\n",
                encoding="utf-8",
            )

            diff = git_diff_summary(repo, include_full_diff=True)
            self.assertTrue(diff["is_git_repo"])
            self.assertIn("app.py", diff["changed_files"])
            self.assertNotIn(".env", diff["changed_files"])
            self.assertIn(".env", diff.get("redacted_secret_files", []))
            self.assertNotIn("super_secret_env_value_99999", diff["diff_excerpt"])
            self.assertNotIn("super_secret_env_value_99999", diff.get("_full_diff", ""))
            self.assertNotIn(".env", diff["diff_stat"])
            self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", diff["diff_excerpt"])
            self.assertNotIn("MIIBOgIBAAJBALeakSecretBody", diff["diff_excerpt"])
            self.assertIn("[REDACTED_SECRET]", diff["diff_excerpt"])
            self.assertIn("[REDACTED_PRIVATE_KEY_BLOCK]", diff["diff_excerpt"])
            self.assertGreaterEqual(diff.get("inline_secrets_redacted", 0), 2)

    def test_fail_closed_path_prefix_collision_and_command_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            evil = base / "repo_evil"
            repo.mkdir()
            evil.mkdir()
            (repo / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (evil / "secret.py").write_text("SECRET = 'leak'\n", encoding="utf-8")

            # Prefix collision: /.../repo_evil starts with /.../repo as string, must be rejected!
            res = read_file_safe(repo, "../repo_evil/secret.py")
            self.assertFalse(res["exists"])
            self.assertTrue(res.get("blocked"))
            self.assertEqual(res.get("reason"), "outside_workspace")

            st = TaskState(
                task_id="t1",
                tree_version="0.1.1",
                executor_mode="local",
                user_goal="test",
                repo_path=str(repo),
                agent_outputs=[
                    {
                        "node_id": "coder",
                        "summary": "checked",
                        "referenced_files": ["../repo_evil/secret.py"],
                    }
                ],
            )
            passed, issues, valid_rate = run_deterministic_gatekeeper(st, ["referenced_files_exist"])
            self.assertFalse(passed)
            self.assertEqual(valid_rate, 0.0)
            self.assertTrue(any("missing path" in msg for msg in issues))

            # Command whitelist fail-closed on arbitrary execution flags even without shell metacharacters
            for bad_cmd in (
                ["python3", "-c", "print(1)"],
                ["node", "-e", "console.log(1)"],
                ["go", "run", "main.go"],
                ["cargo", "run"],
                ["npm", "exec", "something"],
                ["mvn", "clean", "deploy"],
            ):
                r = run_tests_safe(repo, test_cmd=bad_cmd)
                self.assertFalse(r["executed"], f"Expected blocked for {bad_cmd}")
                self.assertEqual(r["reason"], "disallowed_command", f"Expected disallowed for {bad_cmd}")

    def test_iss025_artifact_offloading_and_deduped_handoff_payload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            sessions_dir = base / "sessions"
            (repo / "tests").mkdir(parents=True)
            (repo / "main.py").write_text("\n".join(f"x_{i} = {i}" for i in range(180)) + "\n", encoding="utf-8")
            (repo / "tests" / "test_ok.py").write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_many(self):\n"
                "        for i in range(40):\n"
                "            print(f'noisy test line {i}: ' + 'A'*80)\n"
                "        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            _init_git_repo(repo)
            # Create a large >150-line diff
            (repo / "main.py").write_text("\n".join(f"x_{i} = {i + 1000}" for i in range(180)) + "\n", encoding="utf-8")

            store = HostSessionStore(sessions_dir)
            rec, state = asyncio.run(
                store.start(
                    TREE_PATH,
                    {
                        "user_goal": "修复 main.py 里的边界问题并跑单测",
                        "repo_path": str(repo),
                        "code_changed": True,
                        "enable_test_runner": True,
                    },
                )
            )
            self.assertEqual(rec["status"], "paused")
            self.assertEqual(state.paused_at_node, "debugger")
            self.assertIsNone(state.gatekeeper_passed)

            # Verify large diff & test log offloaded to per-session artifacts dir
            pkt = state.pending_handoff
            self.assertIsNotNone(pkt)
            facts = pkt["verified_tool_facts"]
            diff_art = facts["git_diff"].get("diff_artifact_path")
            log_art = facts["run_tests"].get("log_artifact_path")
            self.assertTrue(diff_art and Path(diff_art).is_file())
            self.assertTrue(log_art and Path(log_art).is_file())
            self.assertIn("x_179 = 1179", Path(diff_art).read_text(encoding="utf-8"))
            self.assertIn("noisy test line 39", Path(log_art).read_text(encoding="utf-8"))

            # Verify zero 3x handoff duplication & zero internal __* keys in serialized output
            serialized = state.to_dict()
            self.assertFalse(any(k.startswith("__") for k in serialized["blackboard"]))
            self.assertNotIn("handoff_packet", serialized["blackboard"]["debugger"].get("data", {}))
            self.assertNotIn("handoff_packet", serialized["agent_outputs"][-1].get("data", {}))
            # Verify latest_git_diff & latest_run_tests not duplicated inside upstream_blackboard
            self.assertNotIn("latest_git_diff", pkt["upstream_blackboard"])
            self.assertNotIn("latest_run_tests", pkt["upstream_blackboard"])

    def test_iss026_targeted_downstream_reading_and_next_files_steering(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            sessions_dir = base / "sessions"
            (repo / "lib").mkdir(parents=True)
            (repo / "server.py").write_text("\n".join(f"# server line {i}" for i in range(120)) + "\n", encoding="utf-8")
            (repo / "lib" / "alpha.py").write_text("def a():\n    return 1\n", encoding="utf-8")
            (repo / "lib" / "beta.py").write_text("def b():\n    return 2\n", encoding="utf-8")
            (repo / "lib" / "core.py").write_text("def core_entry():\n    return 3\n", encoding="utf-8")
            (repo / "lib" / "rules.py").write_text("def rule_check():\n    return True\n", encoding="utf-8")
            (repo / "lib" / "extra.py").write_text("TARGET_MARKER = 'found_me'\n", encoding="utf-8")

            store = HostSessionStore(sessions_dir)
            rec1, s1 = asyncio.run(
                store.start(
                    TREE_PATH,
                    {
                        "user_goal": "深度审计项目架构",
                        "repo_path": str(repo),
                        "depth": "deep",
                    },
                )
            )
            self.assertEqual(s1.paused_at_node, "repo_mapper")
            step1_files = [f["path"] for f in s1.pending_handoff["verified_tool_facts"]["read_file"]["files"]]
            self.assertEqual(step1_files, ["server.py", "lib/alpha.py", "lib/beta.py"])
            server_entry = next(
                f for f in s1.pending_handoff["verified_tool_facts"]["read_file"]["files"] if f["path"] == "server.py"
            )
            self.assertTrue(server_entry["truncated"])
            self.assertEqual(server_entry["lines_shown"], "1-80")

            # Step 2: repo_mapper points to lib/core.py, lib/rules.py -> code_reader prioritizes unread files
            _, s2 = asyncio.run(
                store.resume(
                    rec1["session_id"],
                    node_response={
                        "summary": "mapped modules",
                        "referenced_files": ["server.py", "lib/core.py", "lib/rules.py"],
                        "data": {},
                    },
                )
            )
            self.assertEqual(s2.paused_at_node, "code_reader")
            step2_files = [f["path"] for f in s2.pending_handoff["verified_tool_facts"]["read_file"]["files"]]
            self.assertIn("lib/core.py", step2_files)
            self.assertIn("lib/rules.py", step2_files)
            self.assertNotIn("server.py", step2_files)

            # Step 3: explicit --next-files & --next-query steering (even for an earlier-read file or new file)
            _, s3 = asyncio.run(
                store.resume(
                    rec1["session_id"],
                    node_response={
                        "summary": "traced flow",
                        "referenced_files": ["lib/core.py"],
                        "data": {},
                    },
                    next_files=["lib/extra.py", "server.py"],
                    next_query="TARGET_MARKER",
                )
            )
            self.assertEqual(s3.paused_at_node, "auditor")
            step3_files = [f["path"] for f in s3.pending_handoff["verified_tool_facts"]["read_file"]["files"]]
            self.assertEqual(step3_files[:2], ["lib/extra.py", "server.py"])
            search_hits = s3.pending_handoff["verified_tool_facts"]["search_code"]["hits"]
            self.assertTrue(any(h["path"] == "lib/extra.py" for h in search_hits))

    def test_iss027_fingerprint_test_reuse_and_invalidation_on_edit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            sessions_dir = base / "sessions"
            (repo / "tests").mkdir(parents=True)
            (repo / "app.py").write_text("VAL = 1\n", encoding="utf-8")
            (repo / "tests" / "test_app.py").write_text(
                "import unittest\nfrom app import VAL\n"
                "class T(unittest.TestCase):\n"
                "    def test_val(self):\n"
                "        self.assertEqual(VAL, 1)\n",
                encoding="utf-8",
            )
            _init_git_repo(repo)
            (repo / "app.py").write_text("# comment\nVAL = 1\n", encoding="utf-8")

            calls = {"count": 0}
            real_run_tests = run_tests_safe

            def _counting_run_tests(*args, **kwargs):
                calls["count"] += 1
                return real_run_tests(*args, **kwargs)

            store = HostSessionStore(sessions_dir)
            with patch("adt.tools.repo_tools.run_tests_safe", side_effect=_counting_run_tests), patch(
                "adt.engine.gatekeeper.run_tests_safe", side_effect=_counting_run_tests
            ):
                rec, s1 = asyncio.run(
                    store.start(
                        TREE_PATH,
                        {
                            "user_goal": "修复 app.py 边界问题并通过单测",
                            "repo_path": str(repo),
                            "code_changed": True,
                            "enable_test_runner": True,
                        },
                    )
                )
                self.assertEqual(s1.paused_at_node, "debugger")
                self.assertEqual(calls["count"], 1)

                # debugger -> coder -> reviewer -> final_gatekeeper: working tree unchanged => still 1 real test run!
                _, s2 = asyncio.run(
                    store.resume(rec["session_id"], {"summary": "debug ok", "referenced_files": ["app.py"], "data": {}})
                )
                self.assertEqual(s2.paused_at_node, "coder")
                _, s3 = asyncio.run(
                    store.resume(rec["session_id"], {"summary": "proposal ok", "referenced_files": ["app.py"], "data": {}})
                )
                self.assertEqual(s3.paused_at_node, "reviewer")
                self.assertTrue(s3.pending_handoff["verified_tool_facts"]["run_tests"].get("reused_from_cache"))
                self.assertEqual(calls["count"], 1)

                rec_done, s4 = asyncio.run(
                    store.resume(rec["session_id"], {"summary": "review ok", "referenced_files": ["app.py"], "data": {}})
                )
                self.assertEqual(rec_done["status"], "completed")
                self.assertTrue(s4.gatekeeper_passed)
                self.assertEqual(calls["count"], 1)
                self.assertTrue(any(tr.node_id == "final_gatekeeper" and tr.node_type == "gatekeeper" for tr in s4.traces))

                # Now mutate repo on disk -> fingerprint MUST change and trigger a fresh test run
                fp_before = working_tree_fingerprint(repo)
                (repo / "app.py").write_text("# modified again\nVAL = 1\n", encoding="utf-8")
                fp_after = working_tree_fingerprint(repo)
                self.assertNotEqual(fp_before, fp_after)

                rec_re, s5 = asyncio.run(
                    store.resume(
                        rec["session_id"],
                        node_id="reviewer",
                        node_response={"summary": "review after edit", "referenced_files": ["app.py"], "data": {}},
                    )
                )
                self.assertEqual(rec_re["status"], "completed")
                self.assertTrue(s5.gatekeeper_passed)
                self.assertEqual(calls["count"], 2)

    def test_m1_atomic_session_and_crash_timeout_idempotent_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            sessions_dir = base / "sessions"
            repo.mkdir()
            (repo / "main.py").write_text("def main():\n    return 42\n", encoding="utf-8")

            store = HostSessionStore(sessions_dir)
            rec1, s1 = asyncio.run(
                store.start(
                    TREE_PATH,
                    {"user_goal": "分析项目架构", "repo_path": str(repo), "depth": "medium"},
                )
            )
            sid = rec1["session_id"]
            self.assertEqual(s1.paused_at_node, "repo_mapper")

            # Simulate an unexpected crash during resume at code_reader (e.g. API drop / host abort)
            with patch(
                "adt.executors.host_bridge.HostBridgeExecutor.execute",
                side_effect=RuntimeError("simulated mid-run crash"),
            ):
                with self.assertRaises(RuntimeError):
                    asyncio.run(
                        store.resume(
                            sid,
                            node_response={"summary": "mapped", "referenced_files": ["main.py"], "data": {}},
                        )
                    )

            # Session JSON must remain valid, atomic (no leftover tmp files), status=interrupted, committed response kept
            leftover_tmps = list(sessions_dir.glob("*.tmp.*"))
            self.assertEqual(leftover_tmps, [])
            crashed_rec = store.load(sid)
            self.assertEqual(crashed_rec["status"], "interrupted")
            self.assertIn("simulated mid-run crash", crashed_rec.get("last_error") or "")
            self.assertIn("repo_mapper", crashed_rec["host_responses"])

            # Idempotent resume after crash without supplying a new summary advances cleanly to code_reader
            rec_recov, s_recov = asyncio.run(store.resume(sid))
            self.assertEqual(rec_recov["status"], "paused")
            self.assertEqual(s_recov.paused_at_node, "code_reader")
            self.assertIsNone(rec_recov.get("last_error"))

            # Finish cleanly
            rec_fin, s_fin = asyncio.run(
                store.resume(sid, {"summary": "code read done", "referenced_files": ["main.py"], "data": {}})
            )
            self.assertEqual(rec_fin["status"], "completed")
            self.assertTrue(s_fin.gatekeeper_passed)

    def test_m1_node_timeout_fails_cleanly_with_checkpoint(self) -> None:
        class _SlowExecutor:
            mode = "slow_test"

            async def execute(self, node_cfg, task_input, tool_facts, blackboard):
                await asyncio.sleep(0.5)
                return ExecutorResult(node_id=node_cfg["id"], status="ok", summary="late")

        cfg = {
            "version": "test",
            "settings": {"default_timeout_ms": 50, "max_retries_per_node": 0},
            "root": {"fast_rules": [], "branches": [{"condition": "True", "target": "b"}]},
            "branches": {"b": {"id": "slow_node", "type": "agent", "tools": []}},
            "gatekeeper": {"deterministic_checks": ["output_schema_valid"]},
        }
        checkpoints: list[int] = []
        engine = BehaviorTreeEngine(cfg, executor=_SlowExecutor())
        st = asyncio.run(engine.run({"user_goal": "test"}, on_checkpoint=lambda s: checkpoints.append(len(s.traces))))
        self.assertFalse(st.gatekeeper_passed)
        self.assertTrue(any(tr.node_id == "slow_node" and tr.status == "failed" and "Timeout" in tr.detail for tr in st.traces))
        self.assertGreaterEqual(len(checkpoints), 1)

    def test_atomic_write_and_artifact_manager_list_dir_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            art_dir = Path(td) / "artifacts"
            mgr = ArtifactManager(art_dir, max_inline_list_files=5)
            big_listing = {"exists": True, "files": [f"f_{i}.py" for i in range(20)], "total_files": 20}
            budgeted, arts = mgr.offload_tool_result("repo_mapper", "list_dir", big_listing)
            self.assertEqual(len(budgeted["files"]), 5)
            self.assertTrue(budgeted["inline_files_truncated"])
            self.assertEqual(len(arts), 1)
            self.assertTrue(Path(budgeted["artifact_path"]).is_file())
            saved = json.loads(Path(budgeted["artifact_path"]).read_text(encoding="utf-8"))
            self.assertEqual(len(saved["files"]), 20)

            p = Path(td) / "atomic.txt"
            atomic_write_text(p, "hello\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "hello\n")


if __name__ == "__main__":
    unittest.main()
