"""Decoupled brain abstraction: the behavior tree engine only talks to NodeExecutor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ExecutorResult:
    node_id: str
    status: str = "ok"  # "ok" | "failed" | "handoff_required"
    summary: str = ""
    referenced_files: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    llm_calls: int = 0
    tokens_used: int | None = None  # None means no LLM API was called (do not fabricate)
    prompt_tokens: int | None = None
    cached_tokens: int | None = None
    completion_tokens: int | None = None
    provider_id: str | None = None
    estimated_cost_usd: float | None = None
    gateway_trace: dict[str, Any] | None = None
    error: str | None = None


class NodeExecutor(Protocol):
    mode: str

    async def execute(
        self,
        node_cfg: dict[str, Any],
        task_input: dict[str, Any],
        tool_facts: dict[str, Any],
        blackboard: dict[str, Any],
    ) -> ExecutorResult:
        ...
