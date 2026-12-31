"""Host-collaborative executor: step-by-step handoff & resume with specialist SOP prompts and proposal-only guard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from adt.executors.base import ExecutorResult
from adt.utils.prompts import load_node_prompt


def _summarize_blackboard(
    blackboard: dict[str, Any],
    *,
    current_tool_names: set[str] | None = None,
) -> dict[str, Any]:
    """Extracts compact upstream conclusions without duplicating current node's own tool_facts."""
    cur_tools = current_tool_names or set()
    summary: dict[str, Any] = {}
    for key, val in blackboard.items():
        if str(key).startswith("__"):
            continue
        if key in ("git_head_sha", "referenced_files_valid_rate", "code_changed"):
            summary[key] = val
        elif key == "latest_git_diff" and "git_diff" not in cur_tools and isinstance(val, dict):
            summary[key] = {
                "head_sha": val.get("head_sha"),
                "changed_files": val.get("changed_files", []),
                "has_code_changes": val.get("has_code_changes"),
                "diff_stat": val.get("diff_stat", ""),
                "diff_artifact_path": val.get("diff_artifact_path"),
            }
        elif key == "latest_run_tests" and "run_tests" not in cur_tools and isinstance(val, dict):
            summary[key] = {
                "executed": val.get("executed"),
                "passed": val.get("passed"),
                "returncode": val.get("returncode"),
                "duration_ms": val.get("duration_ms"),
                "reason": val.get("reason"),
                "log_artifact_path": val.get("log_artifact_path"),
            }
        elif isinstance(val, dict):
            if val.get("status") == "handoff_required":
                continue
            if "summary" in val:
                data_obj = val.get("data", {})
                if isinstance(data_obj, dict) and "handoff_packet" in data_obj:
                    data_obj = {k: v for k, v in data_obj.items() if k != "handoff_packet"}
                summary[key] = {
                    "summary": val.get("summary"),
                    "referenced_files": val.get("referenced_files", []),
                    "data": data_obj,
                }
            elif "scan_manifests" in val or "detect_entrypoints" in val:
                summary[key] = val
    return summary


class HostBridgeExecutor:
    """
    Decoupled host-brain adapter (primary daily workflow):
    - `step_mode=True` (default): pauses at the first node missing a host response so the host AI
      can reason on it (guided by `prompts/<node_id>.md` SOP), write back via `adt resume`,
      and seamlessly advance downstream nodes with upstream conclusions already in `blackboard`.
    - Enforces `write_policy="proposal_only"` by default (outputs patch proposals, never mutates repo files).
    """

    mode = "host_bridge"

    def __init__(
        self,
        host_responses: dict[str, dict[str, Any]] | None = None,
        step_mode: bool = True,
        prompts_dir: str | Path | None = None,
        write_policy: str = "proposal_only",
    ) -> None:
        self.host_responses = host_responses or {}
        self.step_mode = step_mode
        self.prompts_dir = prompts_dir
        self.write_policy = write_policy

    def has_response(self, node_id: str) -> bool:
        return node_id in self.host_responses

    async def execute(
        self,
        node_cfg: dict[str, Any],
        task_input: dict[str, Any],
        tool_facts: dict[str, Any],
        blackboard: dict[str, Any],
    ) -> ExecutorResult:
        node_id = str(node_cfg.get("id", "unknown"))
        if node_id in self.host_responses:
            resp = self.host_responses[node_id]
            return ExecutorResult(
                node_id=node_id,
                status=str(resp.get("status", "ok")),
                summary=str(resp.get("summary", "")),
                referenced_files=list(resp.get("referenced_files", [])),
                data=dict(resp.get("data", {})),
                llm_calls=1,
                tokens_used=resp.get("tokens_used"),
            )

        agent_name = str(node_cfg.get("agent", node_id))
        prompt_text, prompt_path = load_node_prompt(node_id, agent_name=agent_name, prompts_dir=self.prompts_dir)

        expected_schema: dict[str, Any] = {
            "summary": "string",
            "referenced_files": ["relative/path/in/repo"],
            "data": "object",
        }
        if node_id in ("coder", "debugger", "fast_path_debug") or agent_name in ("coder", "debugger"):
            expected_schema["data"] = {
                "patch_proposal": {
                    "target_files": ["relative/path/in/repo"],
                    "changes": ["file-by-file change steps or unified diff snippets (proposal_only, no disk edits)"],
                    "verification_tests": ["test commands to run after manual apply"],
                }
            }

        handoff_packet = {
            "node_id": node_id,
            "agent": agent_name,
            "role": node_cfg.get("role", node_id),
            "model_tier": node_cfg.get("model_tier", "strong"),
            "write_policy": self.write_policy,
            "node_prompt_path": prompt_path,
            "node_prompt": prompt_text,
            "user_goal": task_input.get("user_goal", ""),
            "verified_tool_facts": tool_facts,
            "upstream_blackboard": _summarize_blackboard(
                blackboard,
                current_tool_names=set(tool_facts.keys()),
            ),
            "expected_output_schema": expected_schema,
        }
        return ExecutorResult(
            node_id=node_id,
            status="handoff_required",
            summary=f"[{node_id}] 等待宿主强模型接管推理（已附带岗位 SOP、本地核实事实与上游黑板结论）",
            data={"handoff_packet": handoff_packet},
            llm_calls=0,
            tokens_used=None,
        )
