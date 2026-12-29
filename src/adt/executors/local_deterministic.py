"""Local deterministic executor (0 external API keys, 100% factual tool-backed baseline)."""

from __future__ import annotations

from typing import Any

from adt.executors.base import ExecutorResult


class LocalDeterministicExecutor:
    """Runs tree nodes deterministically from verified local tool facts (no LLM API calls)."""

    mode = "local_deterministic"

    async def execute(
        self,
        node_cfg: dict[str, Any],
        task_input: dict[str, Any],
        tool_facts: dict[str, Any],
        blackboard: dict[str, Any],
    ) -> ExecutorResult:
        node_id = str(node_cfg.get("id", "unknown"))
        role = str(node_cfg.get("role", node_id))

        fail_nodes = set(task_input.get("simulate_fail_nodes", []))
        if node_id in fail_nodes:
            return ExecutorResult(
                node_id=node_id,
                status="failed",
                error=f"Simulated failure on node {node_id}",
                llm_calls=0,
                tokens_used=None,
            )

        referenced: list[str] = []
        source_files_read: list[str] = []
        symbol_hits = 0

        if "list_dir" in tool_facts and isinstance(tool_facts["list_dir"], dict):
            referenced.extend(tool_facts["list_dir"].get("files", [])[:5])
        if "detect_entrypoints" in tool_facts and isinstance(tool_facts["detect_entrypoints"], dict):
            referenced.extend(tool_facts["detect_entrypoints"].get("entrypoints", [])[:5])
        if "scan_manifests" in tool_facts and isinstance(tool_facts["scan_manifests"], dict):
            referenced.extend(tool_facts["scan_manifests"].get("manifests", [])[:5])
        if "search_code" in tool_facts and isinstance(tool_facts["search_code"], dict):
            hits = tool_facts["search_code"].get("hits", [])
            symbol_hits = len(hits)
            for hit in hits[:6]:
                if isinstance(hit, dict) and hit.get("path"):
                    referenced.append(str(hit["path"]))
        if "read_file" in tool_facts and isinstance(tool_facts["read_file"], dict):
            rf = tool_facts["read_file"]
            if rf.get("exists") and rf.get("path"):
                referenced.append(str(rf["path"]))
            for sf in rf.get("source_files_read", []):
                if sf not in source_files_read:
                    source_files_read.append(sf)
            for item in rf.get("files", []):
                if isinstance(item, dict) and item.get("path"):
                    referenced.append(str(item["path"]))

        seen: set[str] = set()
        unique_refs: list[str] = []
        for path in referenced:
            if path not in seen:
                seen.add(path)
                unique_refs.append(path)

        goal = str(task_input.get("user_goal", ""))
        summary_parts = [f"[{role}] 已基于本地工具事实完成节点处理"]
        if unique_refs:
            summary_parts.append(f"核实文件: {', '.join(unique_refs[:4])}")
        elif goal:
            summary_parts.append(f"目标: {goal[:60]}")

        return ExecutorResult(
            node_id=node_id,
            status="ok",
            summary=" | ".join(summary_parts),
            referenced_files=unique_refs,
            data={
                "tool_facts_keys": sorted(tool_facts.keys()),
                "role": role,
                "source_files_read": source_files_read,
                "symbol_hits": symbol_hits,
            },
            llm_calls=0,
            tokens_used=None,
        )
