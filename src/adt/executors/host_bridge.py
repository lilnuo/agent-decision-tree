"""Host-collaborative executor: supports step-by-step handoff & resume with upstream blackboard propagation."""

from __future__ import annotations

from typing import Any

from adt.executors.base import ExecutorResult


def _summarize_blackboard(blackboard: dict[str, Any]) -> dict[str, Any]:
    """Extracts compact upstream conclusions so downstream host nodes inherit prior reasoning."""
    summary: dict[str, Any] = {}
    for key, val in blackboard.items():
        if key in ("git_head_sha", "referenced_files_valid_rate"):
            summary[key] = val
        elif isinstance(val, dict):
            if "summary" in val:
                summary[key] = {
                    "summary": val.get("summary"),
                    "referenced_files": val.get("referenced_files", []),
                    "data": val.get("data", {}),
                }
            elif "scan_manifests" in val or "detect_entrypoints" in val:
                summary[key] = val
    return summary


class HostBridgeExecutor:
    """
    Decoupled host-brain adapter:
    - `step_mode=True` (default): pauses at the first node missing a host response so the host AI
      can reason on it, write back to `host_responses`, and resume downstream nodes with the
      upstream conclusions already present in `blackboard`.
    - `step_mode=False` (batch mode): collects all nodes' tool-backed handoff packets in one pass.
    """

    mode = "host_bridge"

    def __init__(
        self,
        host_responses: dict[str, dict[str, Any]] | None = None,
        step_mode: bool = True,
    ) -> None:
        self.host_responses = host_responses or {}
        self.step_mode = step_mode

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

        handoff_packet = {
            "node_id": node_id,
            "role": node_cfg.get("role", node_id),
            "model_tier": node_cfg.get("model_tier", "strong"),
            "user_goal": task_input.get("user_goal", ""),
            "verified_tool_facts": tool_facts,
            "upstream_blackboard": _summarize_blackboard(blackboard),
            "expected_output_schema": {
                "summary": "string",
                "referenced_files": ["relative/path/in/repo"],
                "data": "object",
            },
        }
        return ExecutorResult(
            node_id=node_id,
            status="handoff_required",
            summary=f"[{node_id}] 等待宿主强模型接管推理（已附带本地核实事实与上游黑板结论）",
            data={"handoff_packet": handoff_packet},
            llm_calls=0,
            tokens_used=None,
        )
