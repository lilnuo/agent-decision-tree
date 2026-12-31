"""Persistent, crash-safe Host Session Store for `adt run --executor host` -> `adt resume <session_id>`.

Features:
- Atomic JSON writes (temp file + os.replace) so mid-write crashes never corrupt session state.
- Per-session artifacts directory (`.adt/sessions/<sid>/artifacts/`) for offloaded diffs & test logs.
- Mid-run checkpointing and consistent `interrupted` persistence on timeout/crash/cancel so `adt resume`
  restarts idempotently from the last committed node without repeating committed host steps.
- Persists `read_files` progression and fingerprint-keyed `cached_run_tests` across steps.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt.engine.artifacts import atomic_write_text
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

    def artifacts_dir_for(self, session_id: str) -> Path:
        safe_id = Path(session_id).stem
        return self.sessions_dir / safe_id / "artifacts"

    def save_from_state(
        self,
        tree_path: str | Path,
        task_input: dict[str, Any],
        host_responses: dict[str, dict[str, Any]],
        state: TaskState,
        session_id: str | None = None,
        created_at: str | None = None,
        prior_artifacts: list[dict[str, Any]] | None = None,
        status_override: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or _new_session_id()
        now = _now_iso()
        if status_override:
            status = status_override
        elif state.error:
            status = "interrupted"
        elif state.paused_at_node is not None:
            status = "paused"
        elif state.gatekeeper_passed is True:
            status = "completed"
        elif state.gatekeeper_passed is False:
            status = "failed"
        else:
            status = "interrupted"

        merged_artifacts: list[dict[str, Any]] = []
        seen_art_paths: set[str] = set()
        for art in list(prior_artifacts or []) + list(state.artifacts or []):
            if isinstance(art, dict):
                p = str(art.get("path", ""))
                if p and p not in seen_art_paths:
                    seen_art_paths.add(p)
                    merged_artifacts.append(art)

        read_files = list(state.blackboard.get("__read_files__") or [])
        cached_tests = state.blackboard.get("__cached_run_tests__")
        interrupted_node = None
        if status == "interrupted":
            for tr in reversed(state.traces):
                if tr.status in ("interrupted", "failed"):
                    interrupted_node = tr.node_id
                    break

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
            "interrupted_at_node": interrupted_node,
            "completed_nodes": sorted(host_responses.keys()),
            "gatekeeper_passed": state.gatekeeper_passed,
            "gatekeeper_issues": list(state.gatekeeper_issues),
            "last_error": state.error,
            "artifacts_dir": str(self.artifacts_dir_for(sid)),
            "artifacts": merged_artifacts,
            "read_files": read_files,
            "cached_run_tests": cached_tests if isinstance(cached_tests, dict) else None,
        }
        path = self._session_path(sid)
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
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
                    "interrupted_at_node": rec.get("interrupted_at_node"),
                    "completed_nodes": rec.get("completed_nodes", []),
                    "route_target": rec.get("route_target", ""),
                    "repo_path": (rec.get("task_input") or {}).get("repo_path"),
                    "user_goal": str((rec.get("task_input") or {}).get("user_goal", ""))[:80],
                    "artifacts_count": len(rec.get("artifacts") or []),
                    "updated_at": rec.get("updated_at", ""),
                }
            )
        items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
        return items

    async def start(
        self,
        tree_path: str | Path,
        task_input: dict[str, Any],
        *,
        host_responses: dict[str, dict[str, Any]] | None = None,
        prompts_dir: str | Path | None = None,
        session_id: str | None = None,
    ) -> tuple[dict[str, Any], TaskState]:
        """Starts a new host step session with atomic mid-run checkpointing and per-session artifacts."""
        sid = session_id or _new_session_id()
        created_at = _now_iso()
        responses = dict(host_responses or {})
        executor = HostBridgeExecutor(
            host_responses=responses,
            step_mode=True,
            prompts_dir=prompts_dir,
        )
        engine = BehaviorTreeEngine.from_yaml(tree_path, executor=executor)
        art_dir = self.artifacts_dir_for(sid)

        def _checkpoint(st: TaskState) -> None:
            self.save_from_state(
                tree_path=tree_path,
                task_input=task_input,
                host_responses=responses,
                state=st,
                session_id=sid,
                created_at=created_at,
                status_override="interrupted" if st.error else ("paused" if st.paused_at_node else None),
            )

        state = await engine.run(
            dict(task_input),
            artifacts_dir=art_dir,
            on_checkpoint=_checkpoint,
        )
        rec = self.save_from_state(
            tree_path=tree_path,
            task_input=task_input,
            host_responses=responses,
            state=state,
            session_id=sid,
            created_at=created_at,
        )
        return rec, state

    async def resume(
        self,
        session_id: str,
        node_response: dict[str, Any] | None = None,
        node_id: str | None = None,
        prompts_dir: str | Path | None = None,
        next_files: list[str] | None = None,
        next_query: str | None = None,
        force_retest: bool = False,
    ) -> tuple[dict[str, Any], TaskState]:
        """
        Merges a host response for the currently paused (or interrupted) node, advances the
        BehaviorTreeEngine idempotently from the last committed node, persists updated state
        atomically, and returns (session_record, TaskState).
        """
        rec = self.load(session_id)
        responses: dict[str, dict[str, Any]] = dict(rec.get("host_responses") or {})
        target_node = node_id or rec.get("paused_at_node") or rec.get("interrupted_at_node")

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

        run_input = dict(rec["task_input"])
        if next_files:
            run_input["next_files"] = list(next_files)
        else:
            run_input.pop("next_files", None)
        if next_query:
            run_input["next_query"] = next_query
        else:
            run_input.pop("next_query", None)
        if force_retest:
            run_input["force_retest"] = True

        initial_bb: dict[str, Any] = {}
        if rec.get("read_files"):
            initial_bb["__read_files__"] = list(rec["read_files"])
        if not force_retest and isinstance(rec.get("cached_run_tests"), dict):
            initial_bb["__cached_run_tests__"] = rec["cached_run_tests"]

        art_dir = self.artifacts_dir_for(rec["session_id"])
        prior_artifacts = list(rec.get("artifacts") or [])

        def _checkpoint(st: TaskState) -> None:
            self.save_from_state(
                tree_path=rec["tree_path"],
                task_input=rec["task_input"],
                host_responses=responses,
                state=st,
                session_id=rec["session_id"],
                created_at=rec.get("created_at"),
                prior_artifacts=prior_artifacts,
                status_override="interrupted" if st.error else ("paused" if st.paused_at_node else None),
            )

        state = await engine.run(
            run_input,
            artifacts_dir=art_dir,
            initial_blackboard=initial_bb,
            on_checkpoint=_checkpoint,
        )
        updated = self.save_from_state(
            tree_path=rec["tree_path"],
            task_input=rec["task_input"],
            host_responses=responses,
            state=state,
            session_id=rec["session_id"],
            created_at=rec.get("created_at"),
            prior_artifacts=prior_artifacts,
        )
        return updated, state


def build_resume_hint(session_id: str, paused_at_node: str | None) -> str:
    if not paused_at_node:
        return f"会话 {session_id} 已执行完毕。"
    return (
        f"等待宿主接管节点 '{paused_at_node}'。完成后执行一键续跑：\n"
        f"  PYTHONPATH=src python3 -m adt resume {session_id} --summary \"<你的分析结论>\" --refs \"file1,file2\""
    )
