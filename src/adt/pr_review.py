"""Zero-dependency GitHub Pull Request reviewer powered by agent-decision-tree.

Combines:
1. Deterministic pre-flight security & diff gates (secret file detection, inline
   secret redaction on added lines, high-risk path flagging, anti-hallucination
   file-path verification).
2. Durable repository memory recall (.adt/memory/) anchored to git HEAD SHA so
   historical architectural decisions, system constraints, and rejected
   approaches automatically guard every PR.
3. BehaviorTreeEngine analysis (local deterministic or OpenAI-compatible API).
4. Idempotent GitHub PR comment posting via stdlib urllib (updates existing
   `<!-- adt-pr-review-bot -->` comment in place instead of spamming).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any
import urllib.error
import urllib.request

from adt.engine.memory import RepoMemoryStore
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.base import NodeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.tools.repo_tools import (
    _filter_secret_diff_hunks,
    _is_secret_file,
    _redact_inline_secrets,
    git_head_sha,
    is_within_root,
)
from adt.utils.paths import resolve_default_tree

PR_COMMENT_MARKER = "<!-- adt-pr-review-bot -->"

HIGH_RISK_PATH_TOKENS = (
    ".github/workflows/",
    "auth",
    "security",
    "secret",
    "credential",
    "permission",
    "migration",
    "schema",
    "dockerfile",
)


def _run_git(root: Path, args: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _is_high_risk_path(rel: str) -> bool:
    low = rel.lower().replace("\\", "/")
    return any(tok in low for tok in HIGH_RISK_PATH_TOKENS)


def _parse_name_status(stdout: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        # For renames/copies (e.g. R100\told\tnew), track the destination path.
        path = parts[-1].strip()
        if path:
            items.append({"status": status, "path": path})
    return items


def _resolve_diff_range(root: Path, base_ref: str | None, head_ref: str) -> tuple[list[str], str]:
    """Resolve the best git diff range arguments for a PR or local branch."""
    candidates: list[tuple[list[str], str]] = []
    if base_ref:
        candidates.append(([f"{base_ref}...{head_ref}"], f"{base_ref}...{head_ref}"))
        candidates.append(([f"{base_ref}..{head_ref}"], f"{base_ref}..{head_ref}"))
    else:
        candidates.extend(
            [
                ([f"origin/main...{head_ref}"], f"origin/main...{head_ref}"),
                ([f"main...{head_ref}"], f"main...{head_ref}"),
                ([f"{head_ref}~1..{head_ref}"], f"{head_ref}~1..{head_ref}"),
            ]
        )

    for diff_args, label in candidates:
        probe = _run_git(root, ["diff", "--name-status", *diff_args])
        if probe.returncode == 0:
            return diff_args, label
    return [], "working_tree"


def collect_pr_diff(
    repo_path: str | Path,
    *,
    base_ref: str | None = None,
    head_ref: str = "HEAD",
    max_diff_chars: int = 18000,
) -> dict[str, Any]:
    """Collect changed files, stats, security alerts, and a fully redacted unified diff."""
    root = Path(repo_path).resolve()
    diff_args, range_label = _resolve_diff_range(root, base_ref, head_ref)

    ns_proc = _run_git(root, ["diff", "--name-status", *diff_args])
    changed_files = _parse_name_status(ns_proc.stdout) if ns_proc.returncode == 0 else []

    diff_proc = _run_git(root, ["diff", "--unified=3", *diff_args])
    raw_diff = diff_proc.stdout if diff_proc.returncode == 0 else ""

    additions = 0
    deletions = 0
    added_lines_for_secret_scan: list[str] = []
    for line in raw_diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            additions += 1
            added_lines_for_secret_scan.append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            deletions += 1

    secret_files_touched = [
        item["path"]
        for item in changed_files
        if not item["status"].startswith("D") and _is_secret_file(item["path"])
    ]
    high_risk_files = [
        item["path"]
        for item in changed_files
        if _is_high_risk_path(item["path"]) and item["path"] not in secret_files_touched
    ]

    # Filter out secret file hunks first, then scan added lines & redact entire diff.
    filtered_diff, filtered_secret_hunks = _filter_secret_diff_hunks(raw_diff)
    for path in filtered_secret_hunks:
        if path not in secret_files_touched:
            secret_files_touched.append(path)

    _, inline_secrets_added = _redact_inline_secrets("\n".join(added_lines_for_secret_scan))
    redacted_diff, total_inline_redactions = _redact_inline_secrets(filtered_diff)

    truncated = len(redacted_diff) > max_diff_chars
    if truncated:
        redacted_diff = redacted_diff[:max_diff_chars] + "\n... [diff truncated for context budget]"

    return {
        "repo_root": str(root),
        "range": range_label,
        "head_sha": git_head_sha(root),
        "changed_files": changed_files,
        "files_changed_count": len(changed_files),
        "additions": additions,
        "deletions": deletions,
        "secret_files_touched": secret_files_touched,
        "inline_secrets_added": inline_secrets_added,
        "total_inline_redactions": total_inline_redactions,
        "high_risk_files": high_risk_files,
        "diff_truncated": truncated,
        "redacted_diff": redacted_diff,
    }


def recall_pr_memories(
    repo_path: str | Path,
    changed_files: list[dict[str, str]],
    *,
    memory_dir: str | Path = ".adt/memory",
    namespace: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Recall relevant durable repo memories and protected architectural redlines for a PR."""
    mem_path = Path(memory_dir)
    if not mem_path.exists():
        return []

    store = RepoMemoryStore(mem_path)
    ns = namespace or RepoMemoryStore.derive_namespace(repo_path)
    cur_rev = git_head_sha(repo_path)

    query_tokens: list[str] = []
    for item in changed_files[:25]:
        p = item["path"]
        query_tokens.append(p)
        stem = Path(p).stem
        if stem and stem not in query_tokens:
            query_tokens.append(stem)
    query = " ".join(query_tokens) or "architecture constraint decision"

    recalled = store.recall(
        query,
        namespace=ns,
        current_revision=cur_rev,
        limit=limit,
        include_stale=True,
    )
    seen_ids = {m.get("id") for m in recalled}

    # Always surface up to 3 protected system_constraint / architectural_decision redlines
    # so PR reviewers never miss repo-wide invariants even when filenames differ.
    protected_all = store.list_memories(namespace=ns, protected_only=True)
    added_protected = 0
    for rec in protected_all:
        if rec.get("id") in seen_ids:
            continue
        if rec.get("memory_type") not in ("system_constraint", "architectural_decision"):
            continue
        rec_copy = dict(rec)
        rec_rev = str(rec_copy.get("revision") or "")
        rec_copy["stale"] = bool(cur_rev and rec_rev and rec_rev != cur_rev)
        rec_copy["score"] = 0.0
        recalled.append(rec_copy)
        seen_ids.add(rec_copy.get("id"))
        added_protected += 1
        if added_protected >= 3 or len(recalled) >= limit:
            break

    return recalled[:limit]


async def review_pr(
    repo_path: str | Path,
    *,
    base_ref: str | None = None,
    head_ref: str = "HEAD",
    tree_path: str | Path | None = None,
    executor: NodeExecutor | None = None,
    memory_dir: str | Path = ".adt/memory",
    namespace: str | None = None,
    pr_title: str = "",
) -> dict[str, Any]:
    """Run deterministic security gates, repo-memory recall, and BehaviorTreeEngine PR review."""
    root = Path(repo_path).resolve()
    diff_info = collect_pr_diff(root, base_ref=base_ref, head_ref=head_ref)
    recalled_memories = recall_pr_memories(
        root,
        diff_info["changed_files"],
        memory_dir=memory_dir,
        namespace=namespace,
    )

    changed_paths = [item["path"] for item in diff_info["changed_files"]]
    title_hint = f"PR title: {pr_title}. " if pr_title.strip() else ""
    files_hint = ", ".join(changed_paths[:12]) if changed_paths else "(no changed files)"
    goal = (
        f"Review pull request changes ({diff_info['range']}). {title_hint}"
        f"Inspect changed files [{files_hint}], check against architectural constraints and "
        "system invariants, and identify concrete risks or regressions."
    )

    resolved_tree = resolve_default_tree(tree_path)
    eng = BehaviorTreeEngine.from_yaml(
        resolved_tree,
        executor=executor or LocalDeterministicExecutor(),
        memory_dir=memory_dir,
    )
    state = await eng.run(
        {
            "user_goal": goal,
            "repo_path": str(root),
            "depth": "shallow",
            "proposal_only": True,
            "code_changed": False,
        },
        initial_blackboard={
            "pr_review_mode": True,
            "pr_range": diff_info["range"],
            "pr_changed_files": changed_paths,
            "pr_secret_alerts": {
                "secret_files_touched": diff_info["secret_files_touched"],
                "inline_secrets_added": diff_info["inline_secrets_added"],
            },
            "pr_high_risk_files": diff_info["high_risk_files"],
            "pr_diff_redacted": diff_info["redacted_diff"],
        },
    )

    # Anti-hallucination check on agent-referenced file paths.
    raw_refs: list[str] = []
    summaries: list[str] = []
    for out in state.agent_outputs:
        if not isinstance(out, dict):
            continue
        if out.get("summary"):
            summaries.append(str(out["summary"]))
        for ref in out.get("referenced_files") or []:
            if isinstance(ref, str) and ref and ref not in raw_refs:
                raw_refs.append(ref)

    verified_refs: list[str] = []
    hallucinated_refs: list[str] = []
    for ref in raw_refs:
        candidate = (root / ref).resolve()
        if is_within_root(candidate, root) and candidate.exists():
            verified_refs.append(ref)
        else:
            hallucinated_refs.append(ref)

    security_blocked = bool(diff_info["secret_files_touched"] or diff_info["inline_secrets_added"] > 0)
    if security_blocked:
        verdict = "blocked_security"
    elif (not state.gatekeeper_passed) or hallucinated_refs or diff_info["high_risk_files"]:
        verdict = "needs_attention"
    else:
        verdict = "pass"

    result: dict[str, Any] = {
        "verdict": verdict,
        "security_blocked": security_blocked,
        "range": diff_info["range"],
        "head_sha": diff_info["head_sha"],
        "files_changed_count": diff_info["files_changed_count"],
        "additions": diff_info["additions"],
        "deletions": diff_info["deletions"],
        "changed_files": diff_info["changed_files"],
        "secret_files_touched": diff_info["secret_files_touched"],
        "inline_secrets_added": diff_info["inline_secrets_added"],
        "high_risk_files": diff_info["high_risk_files"],
        "recalled_memories": recalled_memories,
        "route_target": state.route_target,
        "gatekeeper_passed": bool(state.gatekeeper_passed),
        "gatekeeper_issues": list(state.gatekeeper_issues),
        "verified_referenced_files": verified_refs,
        "hallucinated_referenced_files": hallucinated_refs,
        "agent_summaries": summaries,
        "total_tokens": getattr(state, "total_tokens_used", 0) or 0,
    }
    result["markdown"] = format_pr_review_markdown(result)
    return result


def format_pr_review_markdown(result: dict[str, Any]) -> str:
    """Render a scannable, idempotent GitHub PR review comment in Markdown."""
    verdict = result.get("verdict", "pass")
    badge_map = {
        "pass": "✅ **PASS** — No security or guardrail violations detected",
        "needs_attention": "⚠️ **NEEDS ATTENTION** — Review flagged risks before merging",
        "blocked_security": "❌ **BLOCKED (Security Gate)** — Secret exposure detected in PR diff",
    }
    badge = badge_map.get(verdict, verdict)

    secret_count = len(result.get("secret_files_touched") or []) + int(result.get("inline_secrets_added") or 0)
    memories = result.get("recalled_memories") or []
    gate_label = "Passed" if result.get("gatekeeper_passed") else "Failed"

    lines: list[str] = [
        PR_COMMENT_MARKER,
        "## Agent Decision Tree (`adt`) — Automated PR Review",
        "",
        badge,
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| **Diff Range** | `{result.get('range', 'HEAD')}` (`{str(result.get('head_sha', ''))[:8] or 'n/a'}`) |",
        f"| **Files Changed** | `{result.get('files_changed_count', 0)}` (`+{result.get('additions', 0)}` / `-{result.get('deletions', 0)}`) |",
        f"| **Security Alerts** | `{secret_count}` |",
        f"| **Matched Repo Memories** | `{len(memories)}` |",
        f"| **Gatekeeper** | `{gate_label}` (route: `{result.get('route_target', 'n/a')}`) |",
    ]

    if secret_count > 0:
        lines.extend(["", "### 🚨 Security Gate Findings"])
        for path in result.get("secret_files_touched") or []:
            lines.append(f"- **Secret file modified/added**: `{path}` (never commit `.env`, private keys, or credential files)")
        inline_n = int(result.get("inline_secrets_added") or 0)
        if inline_n > 0:
            lines.append(
                f"- **Inline secret token(s) detected in added lines**: `{inline_n}` hit(s) "
                "(values were automatically redacted before analysis and output)"
            )

    high_risk = result.get("high_risk_files") or []
    if high_risk:
        lines.extend(["", "### ⚠️ High-Risk Paths Touched"])
        for path in high_risk:
            lines.append(f"- `{path}`")

    if memories:
        lines.extend(["", "### 🧠 Applicable Repo Memories & Architectural Constraints"])
        for mem in memories:
            flags: list[str] = []
            if mem.get("protected"):
                flags.append("protected")
            if mem.get("stale"):
                flags.append("stale-rev")
            flag_str = f" _({', '.join(flags)})_" if flags else ""
            src = f" · source: `{mem['source_doc']}`" if mem.get("source_doc") else ""
            lines.append(
                f"- **[{mem.get('memory_type', 'fact')}] {mem.get('title', '')}**{flag_str}: "
                f"{mem.get('content', '')}{src}"
            )

    summaries = result.get("agent_summaries") or []
    if summaries:
        lines.extend(["", "### 🔍 Review Summary"])
        lines.append(summaries[-1])

    verified_refs = result.get("verified_referenced_files") or []
    hallucinated_refs = result.get("hallucinated_referenced_files") or []
    if verified_refs:
        lines.extend(["", "**Verified Referenced Files**: " + ", ".join(f"`{p}`" for p in verified_refs[:10])])
    if hallucinated_refs:
        lines.append(
            "**⚠️ Unverified/Non-existent Paths Filtered by Gatekeeper**: "
            + ", ".join(f"`{p}`" for p in hallucinated_refs[:10])
        )

    gate_issues = result.get("gatekeeper_issues") or []
    if gate_issues:
        lines.extend(["", "### Gatekeeper Notes"])
        for iss in gate_issues:
            lines.append(f"- {iss}")

    changed = result.get("changed_files") or []
    if changed:
        lines.extend(
            [
                "",
                f"<details><summary>Changed Files ({len(changed)})</summary>",
                "",
            ]
        )
        for item in changed[:50]:
            lines.append(f"- `{item['status']}` `{item['path']}`")
        if len(changed) > 50:
            lines.append(f"- ... and {len(changed) - 50} more files")
        lines.extend(["", "</details>"])

    return "\n".join(lines) + "\n"


def resolve_github_pr_number(
    explicit_pr_number: int | None = None,
    event_path: str | Path | None = None,
) -> int | None:
    """Resolve PR number from CLI arg, PR_NUMBER env var, or GITHUB_EVENT_PATH JSON."""
    if explicit_pr_number is not None:
        return int(explicit_pr_number)
    env_pr = os.environ.get("PR_NUMBER", "").strip()
    if env_pr.isdigit():
        return int(env_pr)
    ev_path = event_path or os.environ.get("GITHUB_EVENT_PATH")
    if ev_path and Path(ev_path).is_file():
        try:
            payload = json.loads(Path(ev_path).read_text(encoding="utf-8"))
            pr_obj = payload.get("pull_request") or {}
            num = pr_obj.get("number") or payload.get("number")
            if num is not None:
                return int(num)
        except (OSError, ValueError, TypeError):
            return None
    return None


def post_github_pr_comment(
    repo_slug: str,
    pr_number: int,
    body: str,
    token: str,
    *,
    api_base: str = "https://api.github.com",
    timeout: int = 20,
) -> dict[str, Any]:
    """Post or idempotently update the `<!-- adt-pr-review-bot -->` PR comment via GitHub REST API."""
    if not repo_slug or "/" not in repo_slug:
        raise ValueError(f"Invalid GitHub repository slug: {repo_slug!r} (expected 'owner/repo')")
    if not token:
        raise ValueError("Missing GitHub token (set GITHUB_TOKEN)")

    base = api_base.rstrip("/")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "agent-decision-tree-pr-reviewer",
        "Content-Type": "application/json",
    }

    list_url = f"{base}/repos/{repo_slug}/issues/{pr_number}/comments?per_page=100"
    list_req = urllib.request.Request(list_url, headers=headers, method="GET")
    existing_comment_id: int | None = None
    with urllib.request.urlopen(list_req, timeout=timeout) as resp:
        comments = json.loads(resp.read().decode("utf-8"))
        if isinstance(comments, list):
            for c in comments:
                if isinstance(c, dict) and PR_COMMENT_MARKER in str(c.get("body") or ""):
                    existing_comment_id = int(c["id"])
                    break

    payload_bytes = json.dumps({"body": body}, ensure_ascii=False).encode("utf-8")
    if existing_comment_id is not None:
        patch_url = f"{base}/repos/{repo_slug}/issues/comments/{existing_comment_id}"
        req = urllib.request.Request(patch_url, data=payload_bytes, headers=headers, method="PATCH")
        action = "updated"
    else:
        post_url = f"{base}/repos/{repo_slug}/issues/{pr_number}/comments"
        req = urllib.request.Request(post_url, data=payload_bytes, headers=headers, method="POST")
        action = "created"

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return {
        "action": action,
        "comment_id": data.get("id"),
        "html_url": data.get("html_url", ""),
    }
