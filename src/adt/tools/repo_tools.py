"""Deterministic repository inspection tools with zero LLM latency (multi-language)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    "target",
    "vendor",
}

MANIFEST_TO_LANG: dict[str, str] = {
    "go.mod": "Go",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "setup.py": "Python",
    "package.json": "Node/JS",
    "tsconfig.json": "TypeScript",
    "Cargo.toml": "Rust",
    "CMakeLists.txt": "C/C++",
    "pom.xml": "Java",
    "build.gradle": "Java",
}

MANIFEST_NAMES = set(MANIFEST_TO_LANG.keys()) | {
    "Makefile",
    "Dockerfile",
    "README.md",
    "go.work",
    "plugin.json",
    "mcp_config.json",
    "hooks.json",
    "sidecar.json",
}

EXT_TO_LANG: dict[str, str] = {
    ".go": "Go",
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".rs": "Rust",
    ".cpp": "C/C++",
    ".cc": "C/C++",
    ".cxx": "C/C++",
    ".hpp": "C/C++",
    ".c": "C/C++",
    ".h": "C/C++",
    ".java": "Java",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
}

MARKUP_OR_STYLE_LANGS = {"HTML", "CSS", "SQL"}

CODE_ENTRYPOINT_NAMES = {
    "main.go",
    "__main__.py",
    "main.py",
    "app.py",
    "cli.py",
    "server.py",
    "mcp_server.py",
    "wsgi.py",
    "asgi.py",
    "manage.py",
    "index.html",
    "index.ts",
    "index.js",
    "app.js",
    "app.ts",
    "main.js",
    "main.ts",
    "server.js",
    "server.ts",
    "main.rs",
    "lib.rs",
    "main.cpp",
    "main.c",
}

DOC_OR_CONFIG_ENTRYPOINTS = {"tree.yaml", "README.md"}

AUX_DIR_PREFIXES = (
    "tools/",
    "scripts/",
    "examples/",
    "example/",
    "tutorials/",
    "tutorial/",
    "demos/",
    "demo/",
    "samples/",
    "sample/",
    "docs/",
    "doc/",
    "docs_src/",
    "website/",
    "tests/",
    "test/",
    "e2e/",
    "benchmarks/",
    "benchmark/",
    "fixtures/",
)

AUX_DIR_NAMES = {
    "tools",
    "scripts",
    "examples",
    "example",
    "tutorials",
    "tutorial",
    "demos",
    "demo",
    "samples",
    "sample",
    "docs",
    "doc",
    "docs_src",
    "website",
    "site",
    "blog",
    "support",
    "tests",
    "test",
    "__tests__",
    "e2e",
    "benchmarks",
    "benchmark",
    "bench",
    "benches",
    "fixtures",
}

CORE_DIR_NAMES = {"src", "lib", "pkg", "packages", "include", "core", "internal", "server", "app", "cmd"}

BUNDLED_OR_GENERATED_PATTERNS = (
    "bundle.js",
    "bundle.mjs",
    "bundle.cjs",
    ".bundle.js",
    ".bundle.css",
    ".min.js",
    ".min.css",
    ".chunk.js",
    "_pb2.py",
    ".pb.go",
    ".generated.",
    ".gen.",
)

SECRET_EXACT_NAMES = {
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
}
SECRET_SAFE_TEMPLATES = {".env.example", ".env.sample", ".env.template", ".env.dist"}
SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")


def is_within_root(target: Path, root: Path) -> bool:
    """Strict path containment check immune to prefix collisions (e.g. /repo vs /repo_evil)."""
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _is_secret_file(rel: str) -> bool:
    name = Path(rel).name.lower()
    if name in SECRET_SAFE_TEMPLATES:
        return False
    if name in SECRET_EXACT_NAMES:
        return True
    if name.startswith(".env."):
        return True
    return name.endswith(SECRET_SUFFIXES)


INLINE_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
]


def _redact_inline_secrets(text: str) -> tuple[str, int]:
    """Defense-in-depth redaction for private keys or API tokens appearing inside diff lines."""
    count = 0
    lines_out: list[str] = []
    in_priv_key = False
    for line in text.splitlines():
        if "-----BEGIN " in line and "PRIVATE KEY-----" in line:
            in_priv_key = True
            count += 1
            lines_out.append("[REDACTED_PRIVATE_KEY_BLOCK]")
            continue
        if in_priv_key:
            if "-----END " in line and "PRIVATE KEY-----" in line:
                in_priv_key = False
            continue
        redacted = line
        for pat in INLINE_SECRET_PATTERNS[1:]:
            new_line, n = pat.subn("[REDACTED_SECRET]", redacted)
            if n:
                count += n
                redacted = new_line
        lines_out.append(redacted)
    return "\n".join(lines_out), count


def working_tree_fingerprint(repo_path: str | Path | None) -> str:
    """Fast deterministic fingerprint of HEAD + dirty/untracked file mtimes & sizes for safe test reuse."""
    if not repo_path:
        return "norepo"
    root = Path(repo_path).resolve()
    if not root.exists():
        return "missing"
    head = git_head_sha(root)
    hasher = hashlib.sha256()
    hasher.update(f"head:{head}\n".encode("utf-8"))
    if head not in ("norepo", "missing", "nogit"):
        try:
            st = subprocess.run(
                ["git", "status", "--porcelain", "-uall"],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            for raw_line in sorted(st.stdout.splitlines()):
                hasher.update((raw_line + "\n").encode("utf-8"))
                if len(raw_line) >= 4:
                    rel = raw_line[3:].strip()
                    if " -> " in rel:
                        rel = rel.split(" -> ", 1)[1].strip()
                    p = (root / rel).resolve()
                    if is_within_root(p, root) and p.is_file():
                        try:
                            stat = p.stat()
                            hasher.update(f"{rel}:{stat.st_size}:{stat.st_mtime_ns}\n".encode("utf-8"))
                        except OSError:
                            pass
            return hasher.hexdigest()[:16]
        except (OSError, subprocess.SubprocessError):
            pass
    # Non-git fallback: hash top-level + shallow file stats
    listing = list_dir(root, max_depth=4, max_files=200)
    for rel in listing.get("files", []):
        p = root / rel
        try:
            stat = p.stat()
            hasher.update(f"{rel}:{stat.st_size}:{stat.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            pass
    return hasher.hexdigest()[:16]

SYMBOL_PATTERNS = [
    re.compile(r"^\s*(?:func|type)\s+[A-Za-z0-9_\(\)\*\s]+"),
    re.compile(r"^\s*(?:async\s+def|def|class)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*export\s+(?:const|let|var)\s+[A-Za-z0-9_]+\s*[=:]"),
    re.compile(r"^\s*export\s+\{[^}]+\}\s+from\s+"),
    re.compile(r"^\s*(?:pub\s+)?(?:fn|struct|enum|trait)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*(?:public|protected)\s+(?:abstract\s+|final\s+|static\s+)*(?:class|interface|enum|record)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*(?:template\s*<[^>]*>\s*)?(?:class|struct)\s+[A-Za-z0-9_]+"),
    re.compile(r"HandleFunc\(|http\.Handle|FastAPI\(|Flask\("),
]


def git_head_sha(repo_path: str | Path | None) -> str:
    if not repo_path:
        return "norepo"
    root = Path(repo_path)
    if not root.exists():
        return "missing"
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "nogit"


def _dir_walk_priority(dirname: str, repo_name: str) -> tuple[int, str]:
    low = dirname.lower()
    if _is_aux_dir_name(low):
        return (2, low)
    if low in CORE_DIR_NAMES or low == repo_name.lower() or low.replace("-", "_") == repo_name.lower().replace("-", "_"):
        return (0, low)
    return (1, low)


def list_dir(repo_path: str | Path, max_depth: int = 8, max_files: int = 300) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    if not root.exists():
        return {"exists": False, "files": [], "dirs": [], "total_files": 0}

    repo_name = root.name
    files: list[str] = []
    dirs: list[str] = []
    for current, dirnames, filenames in os.walk(root):
        rel_cur = Path(current).relative_to(root)
        depth = 0 if str(rel_cur) == "." else len(rel_cur.parts)
        # Skip ignored & hidden dot-dirs (ISS-012) AND prioritize core source dirs ahead of docs/examples/tests
        # so large docs/docs_src/examples trees never starve max_files (ISS-017)
        dirnames[:] = sorted(
            (d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")),
            key=lambda d: _dir_walk_priority(d, repo_name),
        )
        if depth > 0:
            dirs.append(rel_cur.as_posix())
        if depth >= max_depth:
            dirnames[:] = []
        for fn in sorted(filenames):
            if fn == ".DS_Store":
                continue
            rel = (rel_cur / fn).as_posix() if depth > 0 else fn
            files.append(rel)
            if len(files) >= max_files:
                return {
                    "exists": True,
                    "root": str(root),
                    "files": files,
                    "dirs": dirs,
                    "total_files": len(files),
                    "truncated": True,
                }
    return {
        "exists": True,
        "root": str(root),
        "files": files,
        "dirs": dirs,
        "total_files": len(files),
        "truncated": False,
    }


def scan_manifests(repo_path: str | Path, listing: dict[str, Any] | None = None) -> dict[str, Any]:
    listing = listing or list_dir(repo_path, max_depth=8, max_files=300)
    files = listing["files"]
    found_manifests = [
        f
        for f in files
        if not _is_aux_path(f) and (Path(f).name in MANIFEST_NAMES or f.endswith((".yaml", ".yml")))
    ]
    if not found_manifests:
        found_manifests = [f for f in files if Path(f).name in MANIFEST_NAMES or f.endswith((".yaml", ".yml"))]

    # Count non-auxiliary source files first so tests/fixtures/* never pollute main repo stack (ISS-014)
    core_lang_counts: dict[str, int] = {}
    all_lang_counts: dict[str, int] = {}
    for rel in files:
        if _is_bundled_or_generated(rel):
            continue
        lang = EXT_TO_LANG.get(Path(rel).suffix.lower())
        if lang:
            all_lang_counts[lang] = all_lang_counts.get(lang, 0) + 1
            if not _is_aux_path(rel):
                core_lang_counts[lang] = core_lang_counts.get(lang, 0) + 1

    lang_counts = core_lang_counts if core_lang_counts else all_lang_counts

    root_manifest_langs: set[str] = set()
    for rel in found_manifests:
        name = Path(rel).name
        if name in MANIFEST_TO_LANG and "/" not in rel:
            lang = MANIFEST_TO_LANG[name]
            root_manifest_langs.add(lang)
            # Only seed a 0-count language from a root manifest when no equivalent language files exist (ISS-023)
            if lang == "Node/JS" and ("TypeScript" in lang_counts or "JavaScript" in lang_counts):
                continue
            if lang not in lang_counts:
                lang_counts[lang] = 0

    # Determine primary language: prefer real programming languages over markup/style, then by file count & root manifest
    primary_language: str | None = None
    if lang_counts:
        primary_language = max(
            lang_counts.keys(),
            key=lambda l: (
                0 if l in MARKUP_OR_STYLE_LANGS else 1,
                lang_counts[l],
                1 if l in root_manifest_langs else 0,
            ),
        )

    # Order detected_stack with primary/manifest languages first
    detected_stack = sorted(
        lang_counts.keys(),
        key=lambda l: (1 if l == primary_language else 0, lang_counts[l], 1 if l in root_manifest_langs else 0),
        reverse=True,
    )
    if any(f.endswith((".yaml", ".yml")) for f in files):
        detected_stack.append("YAML-Config")
    if any(f.endswith(".md") for f in files):
        detected_stack.append("Markdown-Docs")

    return {
        "manifests": found_manifests,
        "detected_stack": detected_stack,
        "primary_language": primary_language,
        "language_file_counts": lang_counts,
    }


def _is_aux_dir_name(segment: str) -> bool:
    low = segment.lower()
    if low in AUX_DIR_NAMES:
        return True
    if low.endswith(("-tests", "_tests", "-test", "_test", "-examples", "_examples", "-bench", "_bench")):
        return True
    if low.startswith(("docs-", "docs_", "bench-", "bench_", "example-", "example_", "test-", "test_")):
        return True
    return False


def _is_aux_path(rel: str) -> bool:
    parts = Path(rel).parts
    # Check directory segments (all parts except the filename itself, unless rel ends with '/')
    dir_parts = parts if rel.endswith("/") else parts[:-1]
    return any(_is_aux_dir_name(seg) for seg in dir_parts)


def _is_bundled_or_generated(rel: str) -> bool:
    name = Path(rel).name.lower()
    return any(name == pat or pat in name for pat in BUNDLED_OR_GENERATED_PATTERNS)


def _matches_repo_name(rel: str, repo_name: str) -> bool:
    norm_repo = repo_name.lower().replace("-", "").replace("_", "")
    if len(norm_repo) < 2:
        return False
    p = Path(rel)
    stem = p.stem.lower().replace("-", "").replace("_", "")
    if stem == norm_repo:
        return True
    return any(part.lower().replace("-", "").replace("_", "") == norm_repo for part in p.parts[:-1])


def detect_entrypoints(repo_path: str | Path, listing: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    repo_name = root.name
    listing = listing or list_dir(repo_path, max_depth=8, max_files=300)
    code_entries: list[str] = []
    doc_entries: list[str] = []
    for rel in listing["files"]:
        if _is_bundled_or_generated(rel):
            continue
        name = Path(rel).name
        if name in CODE_ENTRYPOINT_NAMES:
            code_entries.append(rel)
        elif name in DOC_OR_CONFIG_ENTRYPOINTS:
            doc_entries.append(rel)

    # Prioritize core non-auxiliary paths first, preferring repo-named primary package (e.g. packages/zod/src/index.ts),
    # then shallower paths (main.go -> server/main.go -> tools/*/main.go)
    code_entries.sort(
        key=lambda p: (
            1 if _is_aux_path(p) else 0,
            0 if _matches_repo_name(p, repo_name) else 1,
            p.count("/"),
            p,
        )
    )
    doc_entries.sort(key=lambda p: (1 if _is_aux_path(p) else 0, p.count("/"), p))
    return {
        "code_entrypoints": code_entries,
        "doc_entrypoints": doc_entries,
        "entrypoints": code_entries + doc_entries,
    }


def read_file_safe(
    repo_path: str | Path,
    rel_path: str,
    max_lines: int = 80,
    start_line: int = 1,
) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    target = (root / rel_path).resolve()
    if not is_within_root(target, root):
        return {
            "path": rel_path,
            "exists": False,
            "blocked": True,
            "reason": "outside_workspace",
            "content": "",
        }
    if not target.is_file():
        return {"path": rel_path, "exists": False, "content": ""}
    if _is_secret_file(rel_path):
        return {
            "path": rel_path,
            "exists": True,
            "blocked": True,
            "reason": "secret_file_redacted",
            "content": "",
        }
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    start_idx = max(0, start_line - 1)
    end_idx = min(total, start_idx + max_lines)
    shown_lines = lines[start_idx:end_idx]
    return {
        "path": rel_path,
        "exists": True,
        "total_lines": total,
        "lines_shown": f"{start_idx + 1}-{end_idx}" if shown_lines else "0-0",
        "truncated": end_idx < total,
        "content": "\n".join(shown_lines),
    }


def _is_boilerplate_or_private_source(rel: str) -> bool:
    name = Path(rel).name.lower()
    if name == "__init__.py":
        return True
    # Private underscore modules like _state.py / _internal.py (keep __main__.py!)
    if name.startswith("_") and name != "__main__.py":
        return True
    return False


_GOAL_CN_CONCEPT_MAP: dict[str, tuple[str, ...]] = {
    "网关": ("gateway", "router"),
    "路由": ("router", "gateway", "tree_engine"),
    "熔断": ("telemetry", "router", "gateway"),
    "定价": ("router", "gateway"),
    "成本": ("router", "gateway"),
    "行为树": ("tree_engine", "tree"),
    "引擎": ("tree_engine", "engine"),
    "闸门": ("gatekeeper",),
    "会话": ("session",),
    "断点": ("session",),
    "续跑": ("session",),
    "恢复": ("session",),
    "落盘": ("artifacts", "session"),
    "卸载": ("artifacts",),
    "密钥": ("repo_tools",),
    "脱敏": ("repo_tools",),
    "越界": ("repo_tools", "gatekeeper"),
    "指纹": ("repo_tools", "tree_engine"),
    "单测": ("repo_tools", "gatekeeper"),
    "护栏": ("host_bridge", "repo_tools", "evolver"),
    "写盘": ("host_bridge", "repo_tools"),
    "编码": ("host_bridge", "coder"),
    "执行器": ("openai_compat", "executors", "host_bridge"),
    "兼容": ("openai_compat",),
    "迭代": ("evolver", "reflector", "comparator", "experience"),
    "复盘": ("reflector", "experience"),
    "对比": ("comparator",),
    "命令行": ("__main__", "cli"),
    "入口": ("__main__", "cli", "main"),
    "子命令": ("__main__",),
    "记忆": ("memory", "store", "facets"),
}

_GOAL_EN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,}")
_GOAL_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "how", "what", "why",
    "when", "where", "which", "are", "does", "not", "all", "only", "using", "under",
    "code", "file", "files", "repo", "project", "llm", "api", "json", "host", "adt",
}


def _extract_goal_keywords(goal: str | None) -> list[str]:
    """Extract normalized domain/file keywords from user_goal for goal-targeted file selection."""
    if not goal:
        return []
    low = goal.lower()
    keywords: list[str] = []
    for cn_tok, en_targets in _GOAL_CN_CONCEPT_MAP.items():
        if cn_tok in goal:
            for t in en_targets:
                if t not in keywords:
                    keywords.append(t)
    for m in _GOAL_EN_TOKEN_RE.findall(low):
        # Split snake_case and keep both full token and parts >= 3 chars
        parts = [m] + [p for p in m.split("_") if len(p) >= 3]
        for tok in parts:
            if tok not in _GOAL_STOPWORDS and tok not in keywords:
                keywords.append(tok)
    return keywords


def _score_goal_relevance(rel: str, keywords: list[str]) -> int:
    if not keywords:
        return 0
    low_rel = rel.lower()
    stem = Path(rel).stem.lower()
    score = 0
    for kw in keywords:
        if kw == stem:
            score += 6
        elif kw in stem:
            score += 4
        elif kw in low_rel:
            score += 2
    return score


def read_entrypoints_bundle(
    repo_path: str | Path,
    candidate_paths: list[str] | None = None,
    max_files: int = 3,
    max_lines_per_file: int = 80,
    listing: dict[str, Any] | None = None,
    priority_paths: list[str] | None = None,
    exclude_paths: list[str] | None = None,
    explicit_paths: list[str] | None = None,
    goal: str | None = None,
    read_line_ranges: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Reads top verified core code files (supports goal-targeted ranking, chunk continuation, and unread progression)."""
    root = Path(repo_path).resolve()
    excluded = set(exclude_paths or [])
    line_progress = dict(read_line_ranges or {})
    paths = list(candidate_paths or [])
    if not paths:
        ep = detect_entrypoints(repo_path, listing=listing)
        paths = ep["code_entrypoints"] or ep["doc_entrypoints"]

    selected: list[str] = []

    # 0. Explicit user/host-requested files (--next-files) always take top priority even if read earlier
    for rel in explicit_paths or []:
        if len(selected) >= max_files:
            break
        if rel in selected or _is_secret_file(rel) or _is_bundled_or_generated(rel):
            continue
        target = (root / rel).resolve()
        if is_within_root(target, root) and target.is_file():
            selected.append(rel)

    # 0.5 Goal-targeted core source files (ISS-032: directly read modules relevant to user_goal!)
    goal_keywords = _extract_goal_keywords(goal)
    if len(selected) < max_files and goal_keywords and listing:
        scored_candidates: list[tuple[int, int, str]] = []
        for f in listing.get("files", []):
            if (
                f in selected
                or Path(f).suffix.lower() not in EXT_TO_LANG
                or _is_aux_path(f)
                or _is_bundled_or_generated(f)
                or _is_secret_file(f)
                or "test" in Path(f).name.lower()
                or _is_boilerplate_or_private_source(f)
            ):
                continue
            sc = _score_goal_relevance(f, goal_keywords)
            if sc > 0:
                # Prefer unread or continuable goal-relevant files
                already_fully_seen = f in excluded and f not in line_progress
                scored_candidates.append((0 if not already_fully_seen else 1, -sc, f))
        scored_candidates.sort()
        for _, _, rel in scored_candidates:
            if len(selected) >= max_files:
                break
            selected.append(rel)

    # 1. Upstream referenced_files (unread code files first)
    for rel in priority_paths or []:
        if len(selected) >= max_files:
            break
        if (
            rel in selected
            or rel in excluded
            or _is_secret_file(rel)
            or _is_bundled_or_generated(rel)
        ):
            continue
        target = (root / rel).resolve()
        if is_within_root(target, root) and target.is_file() and Path(rel).suffix.lower() in EXT_TO_LANG:
            selected.append(rel)

    # 2. Prefer handwritten CODE entrypoints first (unread first, never letting doc README.md displace real code)
    core_code_entries = [
        p
        for p in paths
        if Path(p).suffix.lower() in EXT_TO_LANG
        and not _is_aux_path(p)
        and not _is_bundled_or_generated(p)
        and not _is_secret_file(p)
    ]
    core_doc_entries = [
        p
        for p in paths
        if Path(p).suffix.lower() not in EXT_TO_LANG
        and not _is_aux_path(p)
        and not _is_bundled_or_generated(p)
        and not _is_secret_file(p)
    ]
    aux_entries = [
        p
        for p in paths
        if _is_aux_path(p) and not _is_bundled_or_generated(p) and not _is_secret_file(p)
    ]
    for p in core_code_entries:
        if len(selected) >= max_files:
            break
        if p not in selected and p not in excluded:
            selected.append(p)

    # 3. Fill remaining slots with unread core source files from listing
    if len(selected) < max_files and listing:
        core_sources = [
            f
            for f in listing.get("files", [])
            if Path(f).suffix.lower() in EXT_TO_LANG
            and not _is_aux_path(f)
            and not _is_bundled_or_generated(f)
            and not _is_secret_file(f)
            and "test" not in Path(f).name.lower()
            and f not in selected
            and f not in excluded
        ]
        # Rank real programming modules above non-entrypoint markup/HTML dumps & __init__.py/_private helpers (ISS-014),
        # and boost files matching the repository's own core package/class name (e.g. Gson.java, fmt.h, zod) (ISS-022)
        repo_name = root.name
        core_sources.sort(
            key=lambda p: (
                1 if EXT_TO_LANG.get(Path(p).suffix.lower()) in MARKUP_OR_STYLE_LANGS else 0,
                1 if _is_boilerplate_or_private_source(p) else 0,
                0 if _matches_repo_name(p, repo_name) else 1,
                p.count("/"),
                p,
            )
        )
        for src in core_sources:
            if len(selected) >= max_files:
                break
            selected.append(src)

    # 4. If excluded files exhausted all unread code files, allow fallback to remaining priority/core code entries
    if len(selected) < max_files and excluded:
        for p in list(priority_paths or []) + core_code_entries:
            if len(selected) >= max_files:
                break
            if p not in selected and not _is_secret_file(p) and not _is_bundled_or_generated(p):
                target = (root / p).resolve()
                if is_within_root(target, root) and target.is_file():
                    selected.append(p)

    for fallback_path in core_doc_entries + aux_entries:
        if len(selected) >= max_files:
            break
        if fallback_path not in selected:
            selected.append(fallback_path)

    files_out: list[dict[str, Any]] = []
    source_files_read: list[str] = []
    for rel in selected[:max_files]:
        prev_end = int(line_progress.get(rel, 0))
        start_line = prev_end + 1 if prev_end > 0 else 1
        res = read_file_safe(repo_path, rel, max_lines=max_lines_per_file, start_line=start_line)
        # If continuation ran past EOF, show from line 1 so caller still sees real code
        if res.get("exists") and not res.get("content") and start_line > 1:
            res = read_file_safe(repo_path, rel, max_lines=max_lines_per_file, start_line=1)
        if res.get("exists"):
            files_out.append(res)
            if Path(rel).suffix.lower() in EXT_TO_LANG:
                source_files_read.append(rel)

    return {
        "mode": "entrypoints_bundle",
        "files": files_out,
        "source_files_read": source_files_read,
    }


def extract_key_symbols(
    repo_path: str | Path,
    candidate_paths: list[str] | None = None,
    max_files: int = 8,
    max_hits: int = 25,
    listing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fallback structural symbol scan when no explicit search_query is supplied."""
    root = Path(repo_path).resolve()
    if not root.exists():
        return {"mode": "key_symbols", "query": "", "hits": []}

    listing = listing or list_dir(root, max_depth=8, max_files=300)
    code_files = [f for f in listing["files"] if Path(f).suffix.lower() in EXT_TO_LANG]

    # Put handwritten core candidate entrypoints first, demoting aux dirs, tests, and bundled/minified files
    ordered: list[str] = []
    for p in candidate_paths or []:
        if p in code_files and not _is_aux_path(p) and not _is_bundled_or_generated(p) and p not in ordered:
            ordered.append(p)
    for p in sorted(
        code_files,
        key=lambda x: (
            1 if _is_bundled_or_generated(x) else 0,
            1 if _is_aux_path(x) else 0,
            1 if "test" in x.lower() else 0,
            x.count("/"),
            x,
        ),
    ):
        if p not in ordered:
            ordered.append(p)

    hits: list[dict[str, Any]] = []
    for rel in ordered[:max_files]:
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if any(pat.search(line) for pat in SYMBOL_PATTERNS):
                hits.append({"path": rel, "line": lineno, "snippet": line.strip()[:120]})
                if len(hits) >= max_hits:
                    return {"mode": "key_symbols", "query": "", "hits": hits}
    return {"mode": "key_symbols", "query": "", "hits": hits}


def search_code(
    repo_path: str | Path,
    query: str,
    max_hits: int = 12,
    candidate_paths: list[str] | None = None,
    listing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    if not root.exists():
        return {"query": query, "hits": []}
    if not query.strip():
        return extract_key_symbols(root, candidate_paths=candidate_paths, max_hits=max_hits, listing=listing)

    needle = query.lower()
    listing = listing or list_dir(root, max_depth=8, max_files=300)
    hits: list[dict[str, Any]] = []
    for rel in listing["files"]:
        if _is_secret_file(rel):
            continue
        target = root / rel
        if target.suffix in {".png", ".jpg", ".pyc", ".pdf", ".zip"}:
            continue
        try:
            text = target.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if needle in line.lower():
                hits.append({"path": rel, "line": lineno, "snippet": line.strip()[:120]})
                if len(hits) >= max_hits:
                    return {"query": query, "hits": hits}
    return {"query": query, "hits": hits}


ALLOWED_TEST_BINARIES = {
    "python",
    "python3",
    "pytest",
    "go",
    "cargo",
    "npm",
    "pnpm",
    "yarn",
    "bun",
    "node",
    "mvn",
    "gradle",
    "ctest",
}
SHELL_META_CHARS = {";", "|", "&", "`", "$", ">", "<", "\n", "\r"}


def _filter_secret_diff_hunks(raw_diff: str) -> tuple[str, list[str]]:
    """Strip any git diff hunk belonging to a secret file (defense-in-depth for ISS-024)."""
    kept_blocks: list[str] = []
    redacted_paths: list[str] = []
    current_lines: list[str] = []
    current_secret = False

    def _flush() -> None:
        if current_lines and not current_secret:
            kept_blocks.extend(current_lines)

    for line in raw_diff.splitlines():
        if line.startswith("diff --git "):
            _flush()
            current_lines = [line]
            parts = line.split()
            paths_in_hdr = [p[2:] for p in parts[2:4] if p.startswith(("a/", "b/"))]
            current_secret = any(_is_secret_file(p) for p in paths_in_hdr)
            if current_secret:
                for p in paths_in_hdr:
                    if _is_secret_file(p) and p not in redacted_paths:
                        redacted_paths.append(p)
        else:
            current_lines.append(line)
    _flush()
    return "\n".join(kept_blocks), redacted_paths


def git_diff_summary(
    repo_path: str | Path,
    max_diff_lines: int = 120,
    include_full_diff: bool = False,
) -> dict[str, Any]:
    """Deterministic git working-tree & diff summary with secret-file exclusion & safe fallback."""
    root = Path(repo_path).resolve()
    head_sha = git_head_sha(root)
    if head_sha in ("norepo", "missing", "nogit"):
        return {
            "is_git_repo": False,
            "head_sha": head_sha,
            "changed_files": [],
            "has_code_changes": False,
            "diff_stat": "",
            "diff_excerpt": "",
        }
    try:
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        changed: list[str] = []
        redacted_secret_files: list[str] = []
        for raw_line in st.stdout.splitlines():
            if len(raw_line) >= 4:
                path_part = raw_line[3:].strip().strip('"')
                if " -> " in path_part:
                    path_part = path_part.split(" -> ", 1)[1].strip().strip('"')
                if not path_part:
                    continue
                if _is_secret_file(path_part):
                    if path_part not in redacted_secret_files:
                        redacted_secret_files.append(path_part)
                    continue
                changed.append(path_part)

        exclude_specs = [f":(exclude){p}" for p in redacted_secret_files]
        stat_cmd = ["git", "diff", "--stat"] + (["--", "."] + exclude_specs if exclude_specs else [])
        diff_cmd = ["git", "diff", "--unified=2"] + (["--", "."] + exclude_specs if exclude_specs else [])

        stat_proc = subprocess.run(
            stat_cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        diff_proc = subprocess.run(
            diff_cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        filtered_diff, hunk_redacted = _filter_secret_diff_hunks(diff_proc.stdout)
        for p in hunk_redacted:
            if p not in redacted_secret_files:
                redacted_secret_files.append(p)
        sanitized_diff, inline_redactions = _redact_inline_secrets(filtered_diff)

        # Also filter any secret file lines from --stat output
        stat_lines = [
            ln
            for ln in stat_proc.stdout.splitlines()
            if not any(
                ln.strip().startswith(sec + " ") or ln.strip().startswith(sec + "|")
                for sec in redacted_secret_files
            )
        ]

        diff_lines = sanitized_diff.splitlines()
        has_code = any(Path(p).suffix.lower() in EXT_TO_LANG for p in changed)
        payload: dict[str, Any] = {
            "is_git_repo": True,
            "head_sha": head_sha,
            "changed_files": changed,
            "has_code_changes": has_code,
            "diff_stat": "\n".join(stat_lines).strip(),
            "diff_excerpt": "\n".join(diff_lines[:max_diff_lines]),
            "diff_total_lines": len(diff_lines),
            "diff_truncated": len(diff_lines) > max_diff_lines,
        }
        if redacted_secret_files:
            payload["redacted_secret_files"] = redacted_secret_files
        if inline_redactions:
            payload["inline_secrets_redacted"] = inline_redactions
        if include_full_diff:
            payload["_full_diff"] = sanitized_diff
        return payload
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "is_git_repo": True,
            "head_sha": head_sha,
            "changed_files": [],
            "has_code_changes": False,
            "diff_stat": "",
            "diff_excerpt": "",
            "error": str(exc),
        }


def _prefers_pytest(root: Path) -> bool:
    if not shutil.which("pytest"):
        return False
    if (root / "pytest.ini").is_file() or (root / "conftest.py").is_file():
        return True
    pyproj = root / "pyproject.toml"
    if pyproj.is_file():
        try:
            text = pyproj.read_text(encoding="utf-8", errors="ignore")
            if "[tool.pytest" in text or "pytest" in text:
                return True
        except OSError:
            pass
    return False


def _detect_js_test_cmd(target_dir: Path) -> list[str] | None:
    pkg_json = target_dir / "package.json"
    if not pkg_json.is_file():
        return None
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return None
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return None
    test_script = str(scripts.get("test", "")).strip()
    if not test_script or "no test specified" in test_script.lower():
        return None
    if (target_dir / "pnpm-lock.yaml").is_file() and shutil.which("pnpm"):
        return ["pnpm", "test"]
    if ((target_dir / "bun.lockb").is_file() or (target_dir / "bun.lock").is_file()) and shutil.which("bun"):
        return ["bun", "test"]
    if (target_dir / "yarn.lock").is_file() and shutil.which("yarn"):
        return ["yarn", "test"]
    return ["npm", "test"]


def _detect_test_plan_in_dir(target_dir: Path) -> list[str] | None:
    if (target_dir / "go.mod").is_file():
        return ["go", "test", "./..."]
    if (target_dir / "Cargo.toml").is_file():
        return ["cargo", "test"]
    if (target_dir / "pom.xml").is_file():
        return ["mvn", "test"]
    if (target_dir / "build.gradle").is_file() or (target_dir / "build.gradle.kts").is_file():
        return ["gradle", "test"]
    if (target_dir / "CMakeLists.txt").is_file():
        return ["ctest", "--output-on-failure"]
    js_cmd = _detect_js_test_cmd(target_dir)
    if js_cmd is not None:
        return js_cmd
    has_py_tests = (target_dir / "tests").is_dir() or any(target_dir.glob("test_*.py"))
    if has_py_tests:
        if _prefers_pytest(target_dir):
            return ["pytest", "-q"]
        if (target_dir / "tests").is_dir():
            return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
        return [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py", "-v"]
    return None


def _detect_test_plan(root: Path) -> tuple[list[str] | None, Path]:
    direct = _detect_test_plan_in_dir(root)
    if direct is not None:
        return direct, root

    # 1-level monorepo / multi-platform subdir fallback (e.g. mac/go.mod + windows/go.mod) (ISS-015)
    preferred_os = "mac" if sys.platform == "darwin" else ("windows" if sys.platform.startswith("win") else "linux")
    subdirs = [
        d
        for d in root.iterdir()
        if d.is_dir()
        and d.name not in IGNORE_DIRS
        and not d.name.startswith(".")
        and not _is_aux_path(f"{d.name}/")
    ]
    subdirs.sort(key=lambda d: (0 if d.name.lower() == preferred_os else 1, d.name))
    for sub in subdirs:
        cmd = _detect_test_plan_in_dir(sub)
        if cmd is not None:
            return cmd, sub
    return None, root


def _is_safe_test_cmd(cmd: list[str]) -> bool:
    if not cmd:
        return False
    exe_name = Path(cmd[0]).name.lower()
    if exe_name.startswith("python"):
        exe_name = "python3"
    if exe_name not in ALLOWED_TEST_BINARIES:
        return False
    for tok in cmd:
        if any(ch in tok for ch in SHELL_META_CHARS):
            return False
    args = cmd[1:]
    # Fail-closed subcommand/flag constraints for general-purpose runtimes
    if exe_name == "python3":
        if len(args) < 2 or args[0] != "-m" or args[1] not in {"unittest", "pytest"}:
            return False
    elif exe_name == "node":
        if not args or args[0] != "--test":
            return False
    elif exe_name in {"go", "cargo"}:
        if not args or args[0] != "test":
            return False
    elif exe_name in {"npm", "pnpm", "yarn", "bun"}:
        if not args:
            return False
        if args[0] == "test":
            pass
        elif args[0] == "run" and len(args) >= 2 and args[1].startswith("test"):
            pass
        else:
            return False
    elif exe_name in {"mvn", "gradle"}:
        if "test" not in args:
            return False
    return True


def run_tests_safe(
    repo_path: str | Path,
    test_cmd: list[str] | None = None,
    timeout_s: float = 15.0,
    include_full_output: bool = False,
) -> dict[str, Any]:
    """
    Controlled, shell-free test runner with per-repo recursion guard and allowlisted binaries.
    Returns passed=None when tests were not executed (never fabricates True).
    """
    root = Path(repo_path).resolve()
    root_str = str(root)
    active_repos = {p for p in os.environ.get("ADT_TESTING_REPOS", "").split(os.pathsep) if p}
    if os.environ.get("ADT_INSIDE_RUN_TESTS") == "1" or root_str in active_repos:
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "cwd": root_str,
            "duration_ms": 0.0,
            "reason": "nested_test_guard",
            "stdout_tail": "",
            "stderr_tail": "",
        }

    if not root.exists():
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "cwd": root_str,
            "duration_ms": 0.0,
            "reason": "repo_missing",
            "stdout_tail": "",
            "stderr_tail": "",
        }

    if test_cmd:
        cmd, test_cwd = list(test_cmd), root
    else:
        cmd, test_cwd = _detect_test_plan(root)

    if not cmd:
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "cwd": str(test_cwd),
            "duration_ms": 0.0,
            "reason": "no_test_suite_detected",
            "stdout_tail": "",
            "stderr_tail": "",
        }

    if not _is_safe_test_cmd(cmd):
        return {
            "executed": False,
            "passed": False,
            "returncode": None,
            "command": cmd,
            "cwd": str(test_cwd),
            "duration_ms": 0.0,
            "reason": "disallowed_command",
            "stdout_tail": "",
            "stderr_tail": f"Disallowed test command: {cmd}",
        }

    env = dict(os.environ)
    next_active = active_repos | {root_str, str(test_cwd.resolve())}
    env["ADT_TESTING_REPOS"] = os.pathsep.join(sorted(next_active))
    if (test_cwd / "src").is_dir():
        prev_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{test_cwd / 'src'}:{prev_pp}" if prev_pp else str(test_cwd / "src")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(test_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        passed = proc.returncode == 0
        payload: dict[str, Any] = {
            "executed": True,
            "passed": passed,
            "returncode": proc.returncode,
            "command": cmd,
            "cwd": str(test_cwd),
            "duration_ms": elapsed_ms,
            "reason": "ok" if passed else "test_failed",
            "stdout_tail": "\n".join(proc.stdout.splitlines()[-20:]),
            "stderr_tail": "\n".join(proc.stderr.splitlines()[-20:]),
        }
        if include_full_output:
            payload["_full_stdout"] = proc.stdout
            payload["_full_stderr"] = proc.stderr
        return payload
    except subprocess.TimeoutExpired:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "executed": True,
            "passed": False,
            "returncode": None,
            "command": cmd,
            "cwd": str(test_cwd),
            "duration_ms": elapsed_ms,
            "reason": "timeout",
            "stdout_tail": "",
            "stderr_tail": f"Test command timed out after {timeout_s}s",
        }
    except OSError as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "executed": False,
            "passed": False,
            "returncode": None,
            "command": cmd,
            "cwd": str(test_cwd),
            "duration_ms": elapsed_ms,
            "reason": "exec_error",
            "stdout_tail": "",
            "stderr_tail": str(exc),
        }


def run_tool(tool_name: str, repo_path: str | Path | None, params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    if not repo_path:
        return {"tool": tool_name, "skipped": True, "reason": "no_repo_path"}
    cached_listing = params.get("cached_listing")
    if tool_name == "list_dir":
        return cached_listing if cached_listing is not None else list_dir(repo_path)
    if tool_name == "scan_manifests":
        return scan_manifests(repo_path, listing=cached_listing)
    if tool_name == "detect_entrypoints":
        return detect_entrypoints(repo_path, listing=cached_listing)
    if tool_name == "search_code":
        return search_code(
            repo_path,
            str(params.get("query", "")),
            candidate_paths=params.get("candidate_paths"),
            listing=cached_listing,
        )
    if tool_name == "read_file":
        rel = params.get("path")
        if rel:
            res = read_file_safe(
                repo_path,
                str(rel),
                max_lines=int(params.get("max_lines", 80)),
                start_line=int(params.get("start_line", 1)),
            )
            if res.get("exists") and not res.get("blocked") and Path(str(rel)).suffix.lower() in EXT_TO_LANG:
                res["source_files_read"] = [str(rel)]
            return res
        return read_entrypoints_bundle(
            repo_path,
            candidate_paths=params.get("candidate_paths"),
            listing=cached_listing,
            priority_paths=params.get("priority_paths"),
            exclude_paths=params.get("exclude_paths"),
            explicit_paths=params.get("explicit_paths"),
            goal=params.get("user_goal"),
            read_line_ranges=params.get("read_line_ranges"),
        )
    if tool_name == "git_diff":
        return git_diff_summary(repo_path, include_full_diff=bool(params.get("include_full_diff", False)))
    if tool_name == "run_tests":
        if params.get("enable_test_runner") or params.get("code_changed") or params.get("test_cmd"):
            return run_tests_safe(
                repo_path,
                test_cmd=params.get("test_cmd"),
                timeout_s=float(params.get("test_timeout_s", 15.0)),
                include_full_output=bool(params.get("include_full_output", False)),
            )
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "duration_ms": 0.0,
            "reason": "no_code_change_or_runner_disabled",
        }
    if tool_name in ("edit_file", "write_file"):
        return {
            "tool": tool_name,
            "mode": "proposal_only",
            "executed": False,
            "note": "自动写盘已关闭（proposal_only）：仅产出精确修改方案与补丁建议，不自动修改目标仓库文件。",
        }
    return {"tool": tool_name, "unsupported": True}
