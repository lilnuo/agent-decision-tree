"""Deterministic ground-truth evaluator for examples/issue_triage (zero external deps)."""

from __future__ import annotations

from typing import Any

from adt.engine.state import TaskState


def _extract_final_data(state: TaskState) -> dict[str, Any]:
    for out in reversed(state.agent_outputs):
        if isinstance(out, dict) and out.get("node_type") == "agent":
            data = out.get("data")
            if isinstance(data, dict) and data:
                return data
    return {}


def evaluate(task: dict[str, Any], state: TaskState) -> dict[str, Any]:
    expected = task.get("expected") or {}
    actual = _extract_final_data(state)
    checks = {
        "category": str(actual.get("category", "")).strip().lower() == str(expected.get("category", "")).strip().lower(),
        "severity": str(actual.get("severity", "")).strip().upper() == str(expected.get("severity", "")).strip().upper(),
        "owner_team": str(actual.get("owner_team", "")).strip().lower() == str(expected.get("owner_team", "")).strip().lower(),
        "needs_immediate_page": actual.get("needs_immediate_page") is bool(expected.get("needs_immediate_page")),
    }
    score = sum(0.25 for ok in checks.values() if ok)
    misses = []
    for field, ok in checks.items():
        if not ok:
            misses.append(f"{field}: got={actual.get(field)!r}, want={expected.get(field)!r}")
    feedback = "All 4 triage fields exact match." if not misses else "; ".join(misses)
    return {
        "score": round(score, 4),
        "passed": len(misses) == 0,
        "feedback": feedback,
        "details": checks,
    }
