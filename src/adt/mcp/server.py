"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 server over stdio.

Exposes agent-decision-tree's controlled behavior-tree sessions, deterministic
local pipeline, and secret-guarded repo tools directly to MCP-compatible IDEs
and agents (Cursor, Claude Code, Antigravity, etc.).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from adt import __version__
from adt.engine.session import HostSessionStore, build_resume_hint
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.tools.repo_tools import run_tool
from adt.utils.paths import resolve_default_tree

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

SAFE_MCP_REPO_TOOLS = (
    "list_dir",
    "scan_manifests",
    "detect_entrypoints",
    "read_file_safe",
    "read_entrypoints_bundle",
    "extract_key_symbols",
    "search_code",
    "git_diff_summary",
    "run_tests_safe",
)


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "adt_start_session",
            "description": (
                "Start a controlled behavior-tree host handoff session for repository analysis or "
                "bug-fix planning. Returns session_id, paused_at_node, specialist SOP prompt, "
                "artifact-offloaded context, and next-step instructions."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Task goal or question for the repo."},
                    "repo_path": {
                        "type": "string",
                        "description": "Target repository path (defaults to server --default-repo).",
                    },
                    "depth": {
                        "type": "string",
                        "enum": ["shallow", "medium", "deep"],
                        "default": "medium",
                    },
                    "code_changed": {"type": "boolean", "default": False},
                    "enable_test_runner": {"type": "boolean", "default": False},
                    "force_retest": {"type": "boolean", "default": False},
                },
                "required": ["goal"],
            },
        },
        {
            "name": "adt_resume_session",
            "description": (
                "Submit the current node's structured analysis/proposal to advance a paused "
                "agent-decision-tree session, optionally steering the next node with targeted "
                "files or search query."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Session ID from adt_start_session."},
                    "summary": {"type": "string", "description": "Structured summary for the paused node."},
                    "referenced_files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Repo-relative files referenced in the summary.",
                    },
                    "data": {
                        "type": "object",
                        "description": "Optional structured JSON payload for the node.",
                    },
                    "node_id": {
                        "type": "string",
                        "description": "Optional explicit node_id (defaults to paused_at_node).",
                    },
                    "next_files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Repo-relative priority files for the next node to read.",
                    },
                    "next_query": {
                        "type": "string",
                        "description": "Explicit code search query for the next node.",
                    },
                    "force_retest": {"type": "boolean", "default": False},
                },
                "required": ["session_id", "summary"],
            },
        },
        {
            "name": "adt_list_sessions",
            "description": "List persisted agent-decision-tree host handoff sessions and their statuses.",
            "inputSchema": {
                "type": "object",
                "properties": {},
            },
        },
        {
            "name": "adt_run_local",
            "description": (
                "Run the zero-API deterministic behavior-tree baseline on a repository for fast "
                "architecture mapping, entrypoint detection, and optional git diff / safe test gating."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Task goal or analysis prompt."},
                    "repo_path": {
                        "type": "string",
                        "description": "Target repository path (defaults to server --default-repo).",
                    },
                    "depth": {
                        "type": "string",
                        "enum": ["shallow", "medium", "deep"],
                        "default": "medium",
                    },
                    "code_changed": {"type": "boolean", "default": False},
                    "enable_test_runner": {"type": "boolean", "default": False},
                    "force_retest": {"type": "boolean", "default": False},
                },
                "required": ["goal"],
            },
        },
        {
            "name": "adt_repo_tool",
            "description": (
                "Invoke a single workspace-jailed, secret-guarded repository inspection tool "
                "(enforces is_within_root, .env/secret exclusion & redaction, and safe test allowlist)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_name": {
                        "type": "string",
                        "enum": list(SAFE_MCP_REPO_TOOLS),
                        "description": "Name of the safe repo tool to run.",
                    },
                    "repo_path": {
                        "type": "string",
                        "description": "Target repository path (defaults to server --default-repo).",
                    },
                    "params": {
                        "type": "object",
                        "description": "Optional tool-specific parameters (e.g., rel_path, query, max_lines).",
                    },
                },
                "required": ["tool_name"],
            },
        },
    ]


class AdtMcpServer:
    """Stateless JSON-RPC 2.0 dispatcher implementing MCP stdio tools for ADT."""

    def __init__(
        self,
        tree_path: str | Path = "config/tree.yaml",
        sessions_dir: str | Path = ".adt/sessions",
        default_repo: str | Path = ".",
    ) -> None:
        self.tree_path = resolve_default_tree(tree_path)
        self.sessions_dir = Path(sessions_dir)
        self.default_repo = str(Path(default_repo).resolve())

    def _resolve_repo(self, repo_arg: str | None) -> str | None:
        if repo_arg is None:
            return self.default_repo
        if isinstance(repo_arg, str) and repo_arg.lower() == "none":
            return None
        return repo_arg

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "adt_start_session":
            goal = arguments.get("goal")
            if not isinstance(goal, str) or not goal.strip():
                raise ValueError("`goal` must be a non-empty string")
            task_input = {
                "user_goal": goal,
                "repo_path": self._resolve_repo(arguments.get("repo_path")),
                "depth": str(arguments.get("depth", "medium")),
                "code_changed": bool(arguments.get("code_changed", False)),
                "enable_test_runner": bool(arguments.get("enable_test_runner", False)),
                "force_retest": bool(arguments.get("force_retest", False)),
            }
            store = HostSessionStore(self.sessions_dir)
            rec, state = asyncio.run(store.start(self.tree_path, task_input))
            payload = state.to_dict()
            payload["session_id"] = rec["session_id"]
            payload["session_status"] = rec["status"]
            payload["artifacts_dir"] = rec["artifacts_dir"]
            payload["resume_hint"] = build_resume_hint(rec["session_id"], state.paused_at_node)
            return payload

        if name == "adt_resume_session":
            session_id = arguments.get("session_id")
            summary = arguments.get("summary")
            if not isinstance(session_id, str) or not session_id.strip():
                raise ValueError("`session_id` must be a non-empty string")
            if not isinstance(summary, str) or not summary.strip():
                raise ValueError("`summary` must be a non-empty string")
            refs = arguments.get("referenced_files") or []
            if not isinstance(refs, list):
                raise ValueError("`referenced_files` must be a list of strings")
            data_obj = arguments.get("data") or {}
            if not isinstance(data_obj, dict):
                raise ValueError("`data` must be a JSON object")
            next_files = arguments.get("next_files")
            if next_files is not None and not isinstance(next_files, list):
                raise ValueError("`next_files` must be a list of strings")
            store = HostSessionStore(self.sessions_dir)
            node_resp = {
                "summary": summary,
                "referenced_files": [str(r) for r in refs if str(r).strip()],
                "data": data_obj,
            }
            rec, state = asyncio.run(
                store.resume(
                    session_id,
                    node_response=node_resp,
                    node_id=arguments.get("node_id"),
                    next_files=[str(f) for f in next_files if str(f).strip()] if next_files else None,
                    next_query=arguments.get("next_query"),
                    force_retest=bool(arguments.get("force_retest", False)),
                )
            )
            payload = state.to_dict()
            payload["session_id"] = rec["session_id"]
            payload["session_status"] = rec["status"]
            payload["completed_nodes"] = rec["completed_nodes"]
            payload["artifacts_dir"] = rec["artifacts_dir"]
            payload["resume_hint"] = build_resume_hint(rec["session_id"], state.paused_at_node)
            return payload

        if name == "adt_list_sessions":
            store = HostSessionStore(self.sessions_dir)
            return {"sessions": store.list_sessions()}

        if name == "adt_run_local":
            goal = arguments.get("goal")
            if not isinstance(goal, str) or not goal.strip():
                raise ValueError("`goal` must be a non-empty string")
            task_input = {
                "user_goal": goal,
                "repo_path": self._resolve_repo(arguments.get("repo_path")),
                "depth": str(arguments.get("depth", "medium")),
                "code_changed": bool(arguments.get("code_changed", False)),
                "enable_test_runner": bool(arguments.get("enable_test_runner", False)),
                "force_retest": bool(arguments.get("force_retest", False)),
            }
            engine = BehaviorTreeEngine.from_yaml(
                self.tree_path, executor=LocalDeterministicExecutor()
            )
            state = asyncio.run(engine.run(task_input))
            return state.to_dict()

        if name == "adt_repo_tool":
            tool_name = arguments.get("tool_name")
            if tool_name not in SAFE_MCP_REPO_TOOLS:
                raise ValueError(
                    f"Unsupported tool_name: {tool_name!r}. Allowed: {list(SAFE_MCP_REPO_TOOLS)}"
                )
            params = arguments.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("`params` must be a JSON object")
            repo = self._resolve_repo(arguments.get("repo_path"))
            return run_tool(str(tool_name), repo, params)

        raise KeyError(f"Unknown tool: {name}")

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 request/notification dict."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
            }

        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # Notifications have no `id` and expect no reply.
        if req_id is None:
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") if isinstance(params, dict) else None
            negotiated = (
                client_version
                if client_version in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "agent-decision-tree",
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": _tool_definitions()},
            }

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Missing tool `name` in tools/call"},
                }
            tool_name = params["name"]
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "`arguments` must be a JSON object"},
                }
            try:
                result_obj = self._call_tool(tool_name, arguments)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result_obj, ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001 - isolate tool errors per MCP spec
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"error": f"{type(exc).__name__}: {exc}"},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_streams(self, stdin: TextIO, stdout: TextIO) -> int:
        """Read newline-delimited JSON-RPC 2.0 messages from stdin and write replies to stdout."""
        for raw_line in stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                stdout.flush()
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                stdout.flush()
        return 0


def run_stdio_server(
    tree_path: str | Path = "config/tree.yaml",
    sessions_dir: str | Path = ".adt/sessions",
    default_repo: str | Path = ".",
) -> int:
    server = AdtMcpServer(
        tree_path=tree_path,
        sessions_dir=sessions_dir,
        default_repo=default_repo,
    )
    return server.serve_streams(sys.stdin, sys.stdout)
