"""Persistent Host Session Store for effortless step-by-step `adt run --executor host` -> `adt resume <session_id>`."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt.engine.state import TaskState
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.host_bridge import HostBridgeExecutor


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _new_session_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = secrets.token_hex(2)
    return f"sess-{stamp}-{suffix}"


class HostSessionStore:
    """Stores and resumes HostBridge step-by-step handoff sessions locally (default: .adt/sessions/)."""

    def __init__(self, sessions_dir: str | Path = ".adt/sessions") -> None:
        self.sessions_dir = Path(sessions_dir)

    def _session_path(self, session_id: str) -> Path:
        safe_id = Path(session_id).name
        if not safe_id.endswith(".json"):
            safe_id = f"{safe_id}.json"
        return self.sessions_dir / safe_id

    def save_from_state(
        self,
        tree_path: str | Path,
        task_input: dict[str, Any],
        host_responses: dict[str, dict[str, Any]],
        state: TaskState,
        session_id: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or _new_session_id()
        now = _now_iso()
        if state.paused_at_node is not None:
            status = "paused"
        elif state.gatekeeper_passed:
            status = "completed"
        else:
            status = "failed"

        record = {
            "session_id": sid,
            "created_at": created_at or now,
            "updated_at": now,
            "status": status,
            "tree_path": str(tree_path),
            "task_input": dict(task_input),
            "host_responses": dict(host_responses),
            "route_target": state.route_target,
            "paused_at_node": state.paused_at_node,
            "completed_nodes": sorted(host_responses.keys()),
            "gatekeeper_passed": state.gatekeeper_passed,
            "gatekeeper_issues": list(state.gatekeeper_issues),
        }
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        path = self._session_path(sid)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    def load(self, session_id: str) -> dict[str, Any]:
        path = self._session_path(session_id)
        if not path.is_file():
            raise FileNotFoundError(f"Host session not found: {session_id} ({path})")
        return json.loads(path.read_text(encoding="utf-8"))

    def list_sessions(self) -> list[dict[str, Any]]:
        if not self.sessions_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in sorted(self.sessions_dir.glob("*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            items.append(
                {
                    "session_id": rec.get("session_id", path.stem),
                    "status": rec.get("status", "unknown"),
                    "paused_at_node": rec.get("paused_at_node"),
                    "completed_nodes": rec.get("completed_nodes", []),
                    "route_target": rec.get("route_target", ""),
                    "repo_path": (rec.get("task_input") or {}).get("repo_path"),
                    "user_goal": str((rec.get("task_input") or {}).get("user_goal", ""))[:80],
                    "updated_at": rec.get("updated_at", ""),
                }
            )
        items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
        return items

    async def resume(
        self,
        session_id: str,
        node_response: dict[str, Any] | None = None,
        node_id: str | None = None,
        prompts_dir: str | Path | None = None,
    ) -> tuple[dict[str, Any], TaskState]:
        """
        Merges a host response for the currently paused node (or explicit `node_id`),
        advances the BehaviorTreeEngine, persists updated session state, and returns (session_record, TaskState).
        """
        rec = self.load(session_id)
        responses: dict[str, dict[str, Any]] = dict(rec.get("host_responses") or {})
        target_node = node_id or rec.get("paused_at_node")

        if node_response is not None:
            # Support either single-node payload ({"summary": ...}) or multi-node mapping ({node_id: {...}})
            if "summary" in node_response or "status" in node_response or "referenced_files" in node_response:
                if not target_node:
                    raise ValueError(
                        f"Session '{session_id}' has no paused_at_node; pass --node <node_id> to overwrite a node."
                    )
                responses[str(target_node)] = dict(node_response)
            else:
                for k, v in node_response.items():
                    if isinstance(v, dict):
                        responses[str(k)] = dict(v)

        executor = HostBridgeExecutor(
            host_responses=responses,
            step_mode=True,
            prompts_dir=prompts_dir,
        )
        engine = BehaviorTreeEngine.from_yaml(rec["tree_path"], executor=executor)
        state = await engine.run(dict(rec["task_input"]))
        updated = self.save_from_state(
            tree_path=rec["tree_path"],
            task_input=rec["task_input"],
            host_responses=responses,
            state=state,
            session_id=rec["session_id"],
            created_at=rec.get("created_at"),
        )
        return updated, state


def build_resume_hint(session_id: str, paused_at_node: str | None) -> str:
    if not paused_at_node:
        return f"会话 {session_id} 已执行完毕。"
    return (
        f"等待宿主接管节点 '{paused_at_node}'。完成后执行一键续跑：\n"
        f"  PYTHONPATH=src python3 -m adt resume {session_id} --summary \"<你的分析结论>\" --refs \"file1,file2\""
    )
