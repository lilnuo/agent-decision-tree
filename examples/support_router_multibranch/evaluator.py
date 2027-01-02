"""Deterministic ground-truth evaluator for examples/support_router_multibranch (zero external deps)."""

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
        "route_domain": str(actual.get("route_domain", "")).strip().lower() == str(expected.get("route_domain", "")).strip().lower(),
        "priority": str(actual.get("priority", "")).strip().upper() == str(expected.get("priority", "")).strip().upper(),
        "action": str(actual.get("action", "")).strip().lower() == str(expected.get("action", "")).strip().lower(),
        "owner_team": str(actual.get("owner_team", "")).strip().lower() == str(expected.get("owner_team", "")).strip().lower(),
        "requires_human_approval": actual.get("requires_human_approval") is bool(expected.get("requires_human_approval")),
    }
    score = sum(0.20 for ok in checks.values() if ok)
    misses = [
        f"{field}: got={actual.get(field)!r}, want={expected.get(field)!r}"
        for field, ok in checks.items()
        if not ok
    ]
    feedback = "All 5 support routing fields exact match." if not misses else "; ".join(misses)
    return {
        "score": round(score, 4),
        "passed": len(misses) == 0,
        "feedback": feedback,
        "details": checks,
    }
