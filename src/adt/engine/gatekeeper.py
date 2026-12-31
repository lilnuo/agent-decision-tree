"""Deterministic gatekeeper: zero-LLM hard verification of outputs, file references, and tests on code changes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from adt.engine.state import TaskState
from adt.tools.repo_tools import is_within_root, run_tests_safe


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
                if is_within_root(target, root) and target.exists():
                    valid += 1
                else:
                    issues.append(f"referenced_files_exist: missing path '{rel}'")
            valid_rate = round(valid / len(all_refs), 4)

    if "tests_pass_if_code_changed" in checks:
        code_changed = bool(state.blackboard.get("code_changed"))
        if not code_changed and state.blackboard.get("enforce_git_diff_tests"):
            latest_diff = state.blackboard.get("latest_git_diff")
            if isinstance(latest_diff, dict) and latest_diff.get("has_code_changes"):
                code_changed = True

        if code_changed:
            test_res: dict[str, Any] | None = state.blackboard.get("latest_run_tests")
            if (not isinstance(test_res, dict) or not test_res.get("executed")) and state.repo_path:
                test_res = run_tests_safe(
                    state.repo_path,
                    test_cmd=state.blackboard.get("test_cmd"),
                )
                state.blackboard["latest_run_tests"] = test_res

            if not isinstance(test_res, dict) or not test_res.get("executed"):
                reason = test_res.get("reason", "not_executed") if isinstance(test_res, dict) else "not_executed"
                issues.append(f"tests_pass_if_code_changed: code changed but tests did not run ({reason})")
            elif test_res.get("passed") is not True:
                rc = test_res.get("returncode")
                reason = test_res.get("reason", "failed")
                issues.append(f"tests_pass_if_code_changed: tests failed (reason={reason}, returncode={rc})")

    return (len(issues) == 0), issues, valid_rate
