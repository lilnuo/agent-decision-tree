"""Zero-dependency GitHub Pull Request reviewer powered by agent-decision-tree.

Provides Tech-Lead-grade Before-vs-After PR analysis:
1. Deterministic pre-flight security & diff gates (secret file detection, inline
   secret redaction on added lines, high-risk path flagging, anti-hallucination
   file-path verification).
2. Durable repository memory recall (.adt/memory/) anchored to git HEAD SHA so
   historical architectural decisions, system constraints, and rejected
   approaches automatically guard every PR.
3. Structured Before-vs-After Pros / Cons & Risks / Actionable Suggestions review:
   - In `api` mode (or `auto` when an API key is configured): calls an
     OpenAI-compatible LLM directly on the redacted unified diff + recalled
     architectural constraints and validates every cited file path.
   - In `local` mode (zero API key): runs deterministic structural heuristics
     (test coverage ratio, diff blast radius, high-risk paths, memory staleness)
     and clearly notes how to enable LLM deep review.
4. Idempotent GitHub PR comment posting via stdlib urllib (updates existing
   `<!-- adt-pr-review-bot -->` comment in place instead of spamming).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any
import urllib.error
import urllib.request

from adt.engine.memory import RepoMemoryStore
from adt.executors.base import NodeExecutor
from adt.tools.repo_tools import (
    _filter_secret_diff_hunks,
    _is_secret_file,
    _redact_inline_secrets,
    git_head_sha,
    is_within_root,
)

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

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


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


def _is_test_path(rel: str) -> bool:
    low = rel.lower().replace("\\", "/")
    name = Path(low).name
    return (
        low.startswith("tests/")
        or "/tests/" in low
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or ".spec." in name
        or ".test." in name
    )


def _is_code_path(rel: str) -> bool:
    suffix = Path(rel).suffix.lower()
    return suffix in {
        ".py", ".go", ".ts", ".tsx", ".js", ".jsx", ".rs", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".rb", ".php", ".cs", ".swift", ".sql",
    }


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
    max_diff_chars: int = 24000,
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


def _resolve_llm_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> tuple[str, str, str]:
    key = (
        api_key
        or os.environ.get("ADT_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY")
        or ""
    ).strip()
    url = (
        base_url
        or os.environ.get("ADT_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or os.environ.get("DEEPSEEK_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip().rstrip("/")
    mdl = (
        model
        or os.environ.get("ADT_MODEL_STRONG")
        or os.environ.get("OPENAI_MODEL")
        or os.environ.get("DEEPSEEK_MODEL")
        or "gpt-4o-mini"
    ).strip()
    return key, url, mdl


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    m = _JSON_FENCE_RE.search(text)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return {}


def _run_llm_diff_review(
    diff_info: dict[str, Any],
    recalled_memories: list[dict[str, Any]],
    *,
    pr_title: str,
    api_key: str,
    base_url: str,
    model: str,
    timeout: int = 90,
) -> tuple[dict[str, Any], int]:
    """Call an OpenAI-compatible LLM to produce Before-vs-After Pros, Cons & Risks, and Suggestions."""
    system_prompt = (
        "You are a pragmatic senior staff engineer reviewing a Pull Request.\n"
        "Your job is NOT to repeat file counts or praise vaguely. You must compare this PR "
        "against the codebase state BEFORE the PR and give a candid, concrete engineering trade-off analysis.\n"
        "Base every claim strictly on the provided diff and repo memories; only cite file paths that actually appear in the PR or repo.\n"
        "Write in Simplified Chinese (keep technical terms, file paths, and symbol names in English).\n"
        "Return ONLY valid JSON with this exact schema:\n"
        "{\n"
        '  "tldr": "一句话总结：相比之前，这次 PR 核心改了什么、值不值得合",\n'
        '  "pros": [\n'
        '    {"title": "简短标题", "detail": "相比之前的具体架构/代码/性能/安全好处", "files": ["path/to/file"]}\n'
        "  ],\n"
        '  "cons_and_risks": [\n'
        '    {"severity": "high|medium|low", "title": "简短标题", "detail": "相比之前引入的坏处、复杂度、边界风险或代价", "files": ["path/to/file"]}\n'
        "  ],\n"
        '  "suggestions": [\n'
        '    {"file": "path/to/file", "issue": "具体问题或隐患", "recommendation": "可落地的修改建议"}\n'
        "  ],\n"
        '  "memory_alignment": "与 .adt/memory/ 历史架构约束的核对结论（无历史记忆时留空字符串）"\n'
        "}\n"
        "Keep pros (1-4 items), cons_and_risks (1-4 items), and suggestions (1-4 items) sharp, concrete, and non-repetitive."
    )

    mem_block = [
        {
            "type": m.get("memory_type"),
            "title": m.get("title"),
            "content": m.get("content"),
            "protected": bool(m.get("protected")),
            "stale": bool(m.get("stale")),
            "source_doc": m.get("source_doc", ""),
        }
        for m in recalled_memories
    ]
    user_payload = {
        "pr_title": pr_title or "(untitled PR)",
        "diff_range": diff_info["range"],
        "changed_files": diff_info["changed_files"],
        "stats": {
            "files_changed": diff_info["files_changed_count"],
            "additions": diff_info["additions"],
            "deletions": diff_info["deletions"],
            "diff_truncated": diff_info["diff_truncated"],
        },
        "security_alerts": {
            "secret_files_touched": diff_info["secret_files_touched"],
            "inline_secrets_added": diff_info["inline_secrets_added"],
        },
        "high_risk_files": diff_info["high_risk_files"],
        "recalled_repo_memories": mem_block,
        "redacted_unified_diff": diff_info["redacted_diff"],
    }

    req_body = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
    }
    endpoint = f"{base_url}/chat/completions"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(req_body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "agent-decision-tree-pr-reviewer",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    content = ""
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "")
    usage = data.get("usage") or {}
    total_tokens = int(usage.get("total_tokens") or 0)
    parsed = _parse_json_object(content)
    return parsed, total_tokens


def _build_local_structural_review(
    diff_info: dict[str, Any],
    recalled_memories: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic structural Before-vs-After analysis when no LLM API key is configured."""
    changed = diff_info["changed_files"]
    code_files = [c["path"] for c in changed if _is_code_path(c["path"]) and not _is_test_path(c["path"])]
    test_files = [c["path"] for c in changed if _is_test_path(c["path"])]
    doc_files = [c["path"] for c in changed if Path(c["path"]).suffix.lower() in {".md", ".rst", ".txt"}]

    pros: list[dict[str, Any]] = []
    cons: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []

    if code_files and test_files:
        pros.append(
            {
                "title": "改动附带了对应测试",
                "detail": f"本次修改了 {len(code_files)} 个源码文件，同时补充/更新了 {len(test_files)} 个测试文件，有助于锁死回归行为。",
                "files": test_files[:4],
            }
        )
    if doc_files:
        pros.append(
            {
                "title": "同步更新了文档说明",
                "detail": f"同步维护了 {len(doc_files)} 份文档，降低代码与文档漂移风险。",
                "files": doc_files[:4],
            }
        )
    if not diff_info["secret_files_touched"] and diff_info["inline_secrets_added"] == 0:
        pros.append(
            {
                "title": "通过静态密钥与敏感文件闸门",
                "detail": "未检测到 `.env`、私钥文件或新增行内 API Token 泄露。",
                "files": [],
            }
        )

    if code_files and not test_files:
        cons.append(
            {
                "severity": "medium",
                "title": "源码改动缺少配套单测",
                "detail": f"本次改动涉及 {len(code_files)} 个源码文件（+{diff_info['additions']}/-{diff_info['deletions']}），但未见新增或更新的测试文件。",
                "files": code_files[:4],
            }
        )
        suggestions.append(
            {
                "file": code_files[0],
                "issue": "核心代码变更缺少回归测试保护",
                "recommendation": "建议针对本次核心逻辑和边界条件补充单元测试，防止后续演进引入隐性回归。",
            }
        )

    total_lines = diff_info["additions"] + diff_info["deletions"]
    if total_lines >= 500:
        cons.append(
            {
                "severity": "medium",
                "title": "单次 PR 变更面偏大",
                "detail": f"总变更行数为 {total_lines} 行（+{diff_info['additions']}/-{diff_info['deletions']}），人工 Review 成本和合入风险相对较高。",
                "files": [c["path"] for c in changed[:4]],
            }
        )
        suggestions.append(
            {
                "file": changed[0]["path"] if changed else "",
                "issue": "大 PR 容易掩盖边界缺陷",
                "recommendation": "后续建议将重构、文档与核心功能拆分为更小的独立 PR 以便逐项验证。",
            }
        )

    if diff_info["high_risk_files"]:
        cons.append(
            {
                "severity": "high",
                "title": "触及高风险路径（CI / 安全 / 架构配置）",
                "detail": "改动包含工作流、鉴权、迁移或安全敏感路径，出错影响面大于普通业务代码。",
                "files": diff_info["high_risk_files"][:4],
            }
        )
        suggestions.append(
            {
                "file": diff_info["high_risk_files"][0],
                "issue": "高风险路径需重点人工复核",
                "recommendation": "合入前请逐行核对权限最小化、异常处理及回滚方案。",
            }
        )

    stale_mems = [m for m in recalled_memories if m.get("stale")]
    mem_align = ""
    if stale_mems:
        mem_align = f"命中 {len(recalled_memories)} 条仓库历史记忆，其中 {len(stale_mems)} 条锚定于旧 commit（已标 `stale-rev`），请确认本次改动未违背既有约束并在合并后刷新记忆版本。"
    elif recalled_memories:
        mem_align = f"命中 {len(recalled_memories)} 条仓库历史架构约束，请对照下方列表核查。"

    tldr = (
        f"离线结构化预检完成（{diff_info['files_changed_count']} 个文件，+{diff_info['additions']}/-{diff_info['deletions']}）；"
        "如需逐行代码逻辑利弊分析，请在 GitHub Actions Secrets 配置 `ADT_API_KEY` 启用 LLM 深度评审。"
    )
    return {
        "tldr": tldr,
        "pros": pros,
        "cons_and_risks": cons,
        "suggestions": suggestions,
        "memory_alignment": mem_align,
    }


def _verify_cited_paths(
    root: Path,
    changed_paths: set[str],
    review_obj: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Verify every file path cited in pros/cons/suggestions exists in repo or PR diff."""
    raw_refs: list[str] = []

    def _collect(path_val: Any) -> None:
        if isinstance(path_val, str):
            p = path_val.strip()
            if p and p not in raw_refs:
                raw_refs.append(p)

    for item in review_obj.get("pros") or []:
        if isinstance(item, dict):
            for f in item.get("files") or []:
                _collect(f)
    for item in review_obj.get("cons_and_risks") or []:
        if isinstance(item, dict):
            for f in item.get("files") or []:
                _collect(f)
    for item in review_obj.get("suggestions") or []:
        if isinstance(item, dict):
            _collect(item.get("file"))

    verified: list[str] = []
    hallucinated: list[str] = []
    for ref in raw_refs:
        candidate = (root / ref).resolve()
        if ref in changed_paths or (is_within_root(candidate, root) and candidate.exists()):
            verified.append(ref)
        else:
            hallucinated.append(ref)
    return verified, hallucinated


async def review_pr(
    repo_path: str | Path,
    *,
    base_ref: str | None = None,
    head_ref: str = "HEAD",
    tree_path: str | Path | None = None,
    executor: NodeExecutor | None = None,
    executor_mode: str = "auto",
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    memory_dir: str | Path = ".adt/memory",
    namespace: str | None = None,
    pr_title: str = "",
) -> dict[str, Any]:
    """Run deterministic security gates, repo-memory recall, and Before-vs-After PR review."""
    _ = (tree_path, executor)  # Preserved for backward signature compatibility.
    root = Path(repo_path).resolve()
    diff_info = collect_pr_diff(root, base_ref=base_ref, head_ref=head_ref)
    recalled_memories = recall_pr_memories(
        root,
        diff_info["changed_files"],
        memory_dir=memory_dir,
        namespace=namespace,
    )

    resolved_key, resolved_url, resolved_model = _resolve_llm_config(
        api_key=api_key,
        base_url=base_url,
        model=model,
    )
    mode = (executor_mode or "auto").strip().lower()
    use_llm = (mode == "api") or (mode == "auto" and bool(resolved_key))

    llm_error = ""
    total_tokens = 0
    analysis_mode = "local_deterministic"
    if use_llm and resolved_key:
        try:
            review_obj, total_tokens = _run_llm_diff_review(
                diff_info,
                recalled_memories,
                pr_title=pr_title,
                api_key=resolved_key,
                base_url=resolved_url,
                model=resolved_model,
            )
            if review_obj and (review_obj.get("pros") or review_obj.get("cons_and_risks") or review_obj.get("tldr")):
                analysis_mode = f"llm ({resolved_model})"
            else:
                llm_error = "LLM returned empty or unparseable JSON; fell back to deterministic structural review."
                review_obj = _build_local_structural_review(diff_info, recalled_memories)
        except Exception as exc:  # pragma: no cover - defensive network fallback
            llm_error = f"LLM call failed ({exc}); fell back to deterministic structural review."
            review_obj = _build_local_structural_review(diff_info, recalled_memories)
    else:
        if mode == "api" and not resolved_key:
            llm_error = "Requested `--executor api` without ADT_API_KEY/OPENAI_API_KEY; fell back to local structural review."
        review_obj = _build_local_structural_review(diff_info, recalled_memories)

    changed_paths = {item["path"] for item in diff_info["changed_files"]}
    verified_refs, hallucinated_refs = _verify_cited_paths(root, changed_paths, review_obj)

    security_blocked = bool(diff_info["secret_files_touched"] or diff_info["inline_secrets_added"] > 0)
    has_high_risk_cons = any(
        isinstance(c, dict) and str(c.get("severity", "")).lower() == "high"
        for c in (review_obj.get("cons_and_risks") or [])
    )
    gatekeeper_issues: list[str] = []
    if hallucinated_refs:
        gatekeeper_issues.append(f"Filtered {len(hallucinated_refs)} unverified path(s): {', '.join(hallucinated_refs)}")
    if llm_error:
        gatekeeper_issues.append(llm_error)

    gatekeeper_passed = not security_blocked and not hallucinated_refs
    if security_blocked:
        verdict = "blocked_security"
    elif has_high_risk_cons or hallucinated_refs or diff_info["high_risk_files"]:
        verdict = "needs_attention"
    else:
        verdict = "pass"

    result: dict[str, Any] = {
        "verdict": verdict,
        "security_blocked": security_blocked,
        "analysis_mode": analysis_mode,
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
        "tldr": str(review_obj.get("tldr") or ""),
        "pros": list(review_obj.get("pros") or []),
        "cons_and_risks": list(review_obj.get("cons_and_risks") or []),
        "suggestions": list(review_obj.get("suggestions") or []),
        "memory_alignment": str(review_obj.get("memory_alignment") or ""),
        "gatekeeper_passed": gatekeeper_passed,
        "gatekeeper_issues": gatekeeper_issues,
        "verified_referenced_files": verified_refs,
        "hallucinated_referenced_files": hallucinated_refs,
        "total_tokens": total_tokens,
    }
    result["markdown"] = format_pr_review_markdown(result)
    return result


def format_pr_review_markdown(result: dict[str, Any]) -> str:
    """Render a concise, Tech-Lead-grade Before-vs-After GitHub PR review comment."""
    verdict = result.get("verdict", "pass")
    badge_map = {
        "pass": "✅ **PASS**",
        "needs_attention": "⚠️ **NEEDS ATTENTION**",
        "blocked_security": "❌ **BLOCKED (Security Gate)**",
    }
    badge = badge_map.get(verdict, verdict)
    secret_count = len(result.get("secret_files_touched") or []) + int(result.get("inline_secrets_added") or 0)
    memories = result.get("recalled_memories") or []
    head_short = str(result.get("head_sha", ""))[:8] or "n/a"
    mode_label = result.get("analysis_mode", "local_deterministic")

    lines: list[str] = [
        PR_COMMENT_MARKER,
        f"## ADT PR Review · {badge}",
        "",
    ]

    tldr = str(result.get("tldr") or "").strip()
    if tldr:
        lines.append(f"> **结论**：{tldr}")
        lines.append("")

    lines.append(
        f"`{result.get('range', 'HEAD')}` (`{head_short}`) · "
        f"改动 `{result.get('files_changed_count', 0)}` 文件 (`+{result.get('additions', 0)}` / `-{result.get('deletions', 0)}`) · "
        f"密钥告警 `{secret_count}` · 历史记忆 `{len(memories)}` · 模式 `{mode_label}`"
    )

    if secret_count > 0:
        lines.extend(["", "### 🚨 安全闸门拦截（Security Gate）"])
        for path in result.get("secret_files_touched") or []:
            lines.append(f"- **敏感文件被提交**：`{path}`（禁止将 `.env`、私钥或凭据文件提交到仓库）")
        inline_n = int(result.get("inline_secrets_added") or 0)
        if inline_n > 0:
            lines.append(
                f"- **新增代码行检测到明文密钥**：`{inline_n}` 处（已在送审和输出前自动脱敏）"
            )

    pros = result.get("pros") or []
    if pros:
        lines.extend(["", "### ✅ 相比之前的好处（Pros vs Before）"])
        for item in pros:
            if not isinstance(item, dict):
                continue
            files = [f"`{f}`" for f in (item.get("files") or []) if isinstance(f, str) and f]
            f_str = f"（{', '.join(files[:4])}）" if files else ""
            lines.append(f"- **{item.get('title', '改进')}**：{item.get('detail', '')}{f_str}")

    cons = result.get("cons_and_risks") or []
    if cons:
        lines.extend(["", "### ⚠️ 引入的坏处与风险（Cons & Trade-offs vs Before）"])
        for item in cons:
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity", "medium")).upper()
            files = [f"`{f}`" for f in (item.get("files") or []) if isinstance(f, str) and f]
            f_str = f"（{', '.join(files[:4])}）" if files else ""
            lines.append(f"- **[{sev}] {item.get('title', '风险')}**：{item.get('detail', '')}{f_str}")

    suggestions = result.get("suggestions") or []
    if suggestions:
        lines.extend(["", "### 🛠️ 具体修改建议（Actionable Suggestions）"])
        for item in suggestions:
            if not isinstance(item, dict):
                continue
            f = str(item.get("file") or "").strip()
            prefix = f"`{f}` — " if f else ""
            lines.append(f"- {prefix}**{item.get('issue', '')}**：{item.get('recommendation', '')}")

    mem_align = str(result.get("memory_alignment") or "").strip()
    if memories or mem_align:
        lines.extend(["", "### 🧠 仓库历史红线核对（`.adt/memory/`）"])
        if mem_align:
            lines.append(mem_align)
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

    hallucinated_refs = result.get("hallucinated_referenced_files") or []
    if hallucinated_refs:
        lines.extend(
            [
                "",
                "**⚠️ Gatekeeper 已拦截不存在的幻觉路径**：" + ", ".join(f"`{p}`" for p in hallucinated_refs[:10]),
            ]
        )

    changed = result.get("changed_files") or []
    if changed:
        lines.extend(
            [
                "",
                f"<details><summary>改动文件清单 ({len(changed)})</summary>",
                "",
            ]
        )
        for item in changed[:50]:
            lines.append(f"- `{item['status']}` `{item['path']}`")
        if len(changed) > 50:
            lines.append(f"- ... 其余 {len(changed) - 50} 个文件已省略")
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
