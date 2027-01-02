"""Deterministic objective evaluator for examples/self_evolve_adt (zero external deps, no LLM judge)."""

from __future__ import annotations

from typing import Any

from adt.engine.state import TaskState


def _norm_path(raw: str) -> str:
    p = str(raw).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


def _collect_referenced_files(state: TaskState) -> set[str]:
    found: set[str] = set()
    for out in state.agent_outputs:
        if isinstance(out, dict) and out.get("node_type") == "agent":
            for fp in out.get("referenced_files") or []:
                norm = _norm_path(str(fp))
                if norm:
                    found.add(norm)
    return found


def evaluate(task: dict[str, Any], state: TaskState) -> dict[str, Any]:
    expected_branch = str(task.get("expected_branch", "")).strip()
    expected_files = {_norm_path(fp) for fp in (task.get("expected_files") or []) if _norm_path(fp)}
    actual_files = _collect_referenced_files(state)

    route_ok = state.route_target == expected_branch
    gk_ok = state.gatekeeper_passed is True

    if expected_files:
        hit = actual_files & expected_files
        precision = (len(hit) / len(actual_files)) if actual_files else 0.0
        recall = len(hit) / len(expected_files)
        f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    else:
        precision, recall, f1 = 1.0, 1.0, 1.0

    score = round(0.25 * float(route_ok) + 0.25 * float(gk_ok) + 0.50 * f1, 4)
    passed = bool(route_ok and gk_ok and recall >= 1.0 and f1 >= 0.66)

    issues: list[str] = []
    if not route_ok:
        issues.append(f"route mismatch: got={state.route_target!r}, want={expected_branch!r}")
    if not gk_ok:
        gk_detail = "; ".join(str(x) for x in (state.gatekeeper_issues or [])[:3]) or "gatekeeper_passed!=True"
        issues.append(f"gatekeeper failed: {gk_detail}")
    missing = sorted(expected_files - actual_files)
    extra = sorted(actual_files - expected_files)
    if missing:
        issues.append(f"missing expected_files: {missing}")
    if extra:
        issues.append(f"noisy extra files: {extra[:5]}")
    feedback = "Exact route, gatekeeper pass, and target files grounded." if passed and not issues else "; ".join(issues)

    return {
        "score": score,
        "passed": passed,
        "feedback": feedback,
        "details": {
            "route_ok": route_ok,
            "gatekeeper_ok": gk_ok,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "missing_files": missing,
            "extra_files": extra,
        },
    }
