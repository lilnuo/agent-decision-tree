"""Unit tests for v0.6.0 MCP stdio server, `adt init`, and bundled default path resolution."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from adt import __version__
from adt.__main__ import main as cli_main
from adt.mcp.server import AdtMcpServer, SAFE_MCP_REPO_TOOLS
from adt.utils.paths import init_workspace, resolve_default_tree


def _make_sample_repo(base: Path) -> Path:
    repo = base / "sample_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    (repo / "src" / "main.py").write_text(
        "def run_app() -> str:\n    return 'ok'\n", encoding="utf-8"
    )
    (repo / ".env").write_text("SECRET_TOKEN=super-secret-value-123\n", encoding="utf-8")
    return repo


class TestV06McpServerAndInit(unittest.TestCase):
    def test_mcp_initialize_ping_and_tools_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            server = AdtMcpServer(
                sessions_dir=Path(tmp) / "sessions",
                default_repo=tmp,
            )
            stdin = io.StringIO(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "initialize",
                                "params": {"protocolVersion": "2025-03-26"},
                            }
                        ),
                        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                    ]
                )
                + "\n"
            )
            stdout = io.StringIO()
            rc = server.serve_streams(stdin, stdout)
            self.assertEqual(rc, 0)

            responses = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
            self.assertEqual(len(responses), 3)

            init_res = responses[0]["result"]
            self.assertEqual(init_res["protocolVersion"], "2025-03-26")
            self.assertEqual(init_res["serverInfo"]["name"], "agent-decision-tree")
            self.assertEqual(init_res["serverInfo"]["version"], __version__)

            self.assertEqual(responses[1]["result"], {})

            tools = responses[2]["result"]["tools"]
            names = {t["name"] for t in tools}
            self.assertEqual(
                names,
                {
                    "adt_start_session",
                    "adt_resume_session",
                    "adt_list_sessions",
                    "adt_run_local",
                    "adt_repo_tool",
                },
            )

    def test_mcp_session_start_resume_and_list_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = _make_sample_repo(tmp_path)
            sessions_dir = tmp_path / "sessions"
            server = AdtMcpServer(sessions_dir=sessions_dir, default_repo=repo)

            start_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_start_session",
                        "arguments": {
                            "goal": "分析这个项目的核心入口和结构",
                            "depth": "shallow",
                        },
                    },
                }
            )
            self.assertIsNotNone(start_resp)
            assert start_resp is not None
            self.assertFalse(start_resp["result"]["isError"])
            start_payload = json.loads(start_resp["result"]["content"][0]["text"])
            session_id = start_payload["session_id"]
            self.assertTrue(session_id)
            self.assertEqual(start_payload["session_status"], "paused")
            self.assertTrue(start_payload["paused_at_node"])

            list_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "adt_list_sessions", "arguments": {}},
                }
            )
            assert list_resp is not None
            sessions_payload = json.loads(list_resp["result"]["content"][0]["text"])
            self.assertEqual(len(sessions_payload["sessions"]), 1)
            self.assertEqual(sessions_payload["sessions"][0]["session_id"], session_id)

            resume_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_resume_session",
                        "arguments": {
                            "session_id": session_id,
                            "summary": "已定位核心入口 src/main.py 的 run_app 函数",
                            "referenced_files": ["src/main.py"],
                            "next_files": ["src/main.py"],
                        },
                    },
                }
            )
            assert resume_resp is not None
            self.assertFalse(resume_resp["result"]["isError"])
            resume_payload = json.loads(resume_resp["result"]["content"][0]["text"])
            self.assertEqual(resume_payload["session_id"], session_id)
            self.assertIn(start_payload["paused_at_node"], resume_payload["completed_nodes"])

    def test_mcp_repo_tool_enforces_secret_guard_and_path_jail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            server = AdtMcpServer(sessions_dir=Path(tmp) / "sessions", default_repo=repo)

            # Allowed tool works
            list_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 20,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_repo_tool",
                        "arguments": {"tool_name": "list_dir"},
                    },
                }
            )
            assert list_resp is not None
            self.assertFalse(list_resp["result"]["isError"])
            list_data = json.loads(list_resp["result"]["content"][0]["text"])
            self.assertIn("src/main.py", list_data["files"])

            # Secret file read must be blocked
            secret_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_repo_tool",
                        "arguments": {
                            "tool_name": "read_file_safe",
                            "params": {"rel_path": ".env"},
                        },
                    },
                }
            )
            assert secret_resp is not None
            secret_text = secret_resp["result"]["content"][0]["text"]
            self.assertNotIn("super-secret-value-123", secret_text)

            # Disallowed tool name returns MCP isError=True cleanly
            bad_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 22,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_repo_tool",
                        "arguments": {"tool_name": "rm_rf_everything"},
                    },
                }
            )
            assert bad_resp is not None
            self.assertTrue(bad_resp["result"]["isError"])
            self.assertIn("Unsupported tool_name", bad_resp["result"]["content"][0]["text"])
            self.assertIn("list_dir", SAFE_MCP_REPO_TOOLS)

    def test_mcp_run_local_and_jsonrpc_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            server = AdtMcpServer(sessions_dir=Path(tmp) / "sessions", default_repo=repo)

            local_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 30,
                    "method": "tools/call",
                    "params": {
                        "name": "adt_run_local",
                        "arguments": {"goal": "分析这个项目的核心入口", "depth": "shallow"},
                    },
                }
            )
            assert local_resp is not None
            self.assertFalse(local_resp["result"]["isError"])
            local_data = json.loads(local_resp["result"]["content"][0]["text"])
            self.assertTrue(local_data["gatekeeper_passed"])

            # Malformed JSON & unknown method handling via serve_streams
            stdin = io.StringIO(
                "{not-valid-json\n"
                + json.dumps({"jsonrpc": "2.0", "id": 31, "method": "nonexistent/method"})
                + "\n"
            )
            stdout = io.StringIO()
            server.serve_streams(stdin, stdout)
            lines = [json.loads(l) for l in stdout.getvalue().strip().splitlines()]
            self.assertEqual(lines[0]["error"]["code"], -32700)
            self.assertEqual(lines[1]["error"]["code"], -32601)

    def test_init_workspace_and_default_tree_resolution_from_external_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res1 = init_workspace(tmp, force=False)
            self.assertEqual(len(res1["created"]), 2)
            self.assertEqual(res1["skipped"], [])
            self.assertTrue((Path(tmp) / ".adt" / "providers.yaml.example").is_file())
            self.assertTrue((Path(tmp) / ".adt" / ".env.example").is_file())
            self.assertIn("agent-decision-tree", res1["mcp_config"]["mcpServers"])

            # Second run without --force skips existing templates
            res2 = init_workspace(tmp, force=False)
            self.assertEqual(res2["created"], [])
            self.assertEqual(len(res2["skipped"]), 2)

            # Tree resolution still succeeds from an unrelated CWD
            old_cwd = Path.cwd()
            try:
                os.chdir(tmp)
                resolved = resolve_default_tree("config/tree.yaml")
                self.assertTrue(resolved.is_file())
                # CLI `adt init` runs cleanly
                rc = cli_main(["init", "--dir", tmp])
                self.assertEqual(rc, 0)
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
