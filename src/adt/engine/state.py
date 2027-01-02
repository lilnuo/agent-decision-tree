"""Blackboard state, node trace, and repo-level cache."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class NodeTrace:
    node_id: str
    node_type: str
    status: str  # "ok" | "skipped" | "failed" | "fallback_recovered" | "handoff_required"
    latency_ms: float
    llm_calls: int = 0
    tokens_used: int | None = None
    prompt_tokens: int | None = None
    cached_tokens: int | None = None
    completion_tokens: int | None = None
    provider_id: str | None = None
    model_tier: str | None = None
    estimated_cost_usd: float | None = None
    gateway_trace: dict[str, Any] | None = None
    cache_hit: bool = False
    detail: str = ""


@dataclass
class TaskState:
    task_id: str
    tree_version: str
    executor_mode: str
    user_goal: str
    repo_path: str | None = None
    route_source: str = ""  # "fast_rule" | "branch_rule" | "fallback_default"
    route_target: str = ""
    route_path: list[str] = field(default_factory=list)
    blackboard: dict[str, Any] = field(default_factory=dict)
    agent_outputs: list[dict[str, Any]] = field(default_factory=list)
    traces: list[NodeTrace] = field(default_factory=list)
    paused_at_node: str | None = None
    pending_handoff: dict[str, Any] | None = None
    gatekeeper_passed: bool | None = None
    gatekeeper_issues: list[str] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    retries: int = 0
    total_latency_ms: float = 0.0
    total_llm_calls: int = 0
    total_tokens_used: int | None = None
    total_estimated_cost_usd: float | None = None
    cache_hits: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["traces"] = [asdict(t) for t in self.traces]
        # Never leak internal __* engine scratchpad keys (e.g. __cached_listing__) into serialized output
        if isinstance(payload.get("blackboard"), dict):
            payload["blackboard"] = {
                k: v for k, v in payload["blackboard"].items() if not str(k).startswith("__")
            }
        return payload


class RepoCache:
    """In-memory repository analysis cache keyed by (repo_path, git_head_sha, node_id)."""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str, str], dict[str, Any]] = {}

    def get(self, repo_path: str, head_sha: str, node_id: str) -> dict[str, Any] | None:
        return self._store.get((repo_path, head_sha, node_id))

    def set(self, repo_path: str, head_sha: str, node_id: str, value: dict[str, Any]) -> None:
        self._store[(repo_path, head_sha, node_id)] = value

    def invalidate_agent_nodes(self, repo_path: str | None, head_sha: str) -> None:
        """Evict cached agent outputs for a repo commit on gatekeeper failure so retries never replay poisoned output."""
        if not repo_path:
            return
        to_delete = [
            key
            for key in self._store
            if key[0] == str(repo_path)
            and key[1] == head_sha
            and key[2] != "__list_dir__"
            and not key[2].startswith("tool:")
        ]
        for key in to_delete:
            self._store.pop(key, None)
