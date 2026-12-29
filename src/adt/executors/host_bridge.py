"""Host-collaborative executor: lets an IDE/Agent host (e.g. Antigravity, Cursor, Claude Code) be the brain."""

from __future__ import annotations

from typing import Any

from adt.executors.base import ExecutorResult


class HostBridgeExecutor:
    """
    Decoupled host-brain adapter:
    - If `host_responses[node_id]` is already supplied, consumes it directly.
    - Otherwise emits a structured handoff packet containing verified local tool facts,
      so the host AI can reason on this node without needing any external LLM API key.
    """

    mode = "host_bridge"

    def __init__(self, host_responses: dict[str, dict[str, Any]] | None = None) -> None:
        self.host_responses = host_responses or {}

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
            "blackboard_keys": sorted(blackboard.keys()),
            "expected_output_schema": {
                "summary": "string",
                "referenced_files": ["relative/path/in/repo"],
                "data": "object",
            },
        }
        return ExecutorResult(
            node_id=node_id,
            status="handoff_required",
            summary=f"[{node_id}] 等待宿主强模型接管推理（已附带本地核实事实）",
            data={"handoff_packet": handoff_packet},
            llm_calls=0,
            tokens_used=None,
        )
