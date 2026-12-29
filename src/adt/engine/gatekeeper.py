"""Deterministic gatekeeper: zero-LLM hard verification of outputs and file references."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from adt.engine.state import TaskState


def run_deterministic_gatekeeper(state: TaskState, checks: list[str]) -> tuple[bool, list[str], float | None]:
    """
    Returns (passed, issues, referenced_files_valid_rate).
    referenced_files_valid_rate is None when no files were referenced (never fabricate 1.0).
    """
    issues: list[str] = []
    valid_rate: float | None = None

    if "output_schema_valid" in checks:
        if not state.agent_outputs:
            issues.append("output_schema_valid: no node output produced")
        else:
            for out in state.agent_outputs:
                if "summary" not in out or not isinstance(out["summary"], str):
                    issues.append(f"output_schema_valid: node {out.get('node_id')} missing string summary")

    if "referenced_files_exist" in checks:
        all_refs: list[str] = []
        for out in state.agent_outputs:
            for rel in out.get("referenced_files", []):
                if isinstance(rel, str) and rel.strip():
                    all_refs.append(rel.strip())
        if all_refs and state.repo_path:
            root = Path(state.repo_path).resolve()
            valid = 0
            for rel in all_refs:
                target = (root / rel).resolve()
                if str(target).startswith(str(root)) and target.exists():
                    valid += 1
                else:
                    issues.append(f"referenced_files_exist: missing path '{rel}'")
            valid_rate = round(valid / len(all_refs), 4)

    return (len(issues) == 0), issues, valid_rate
