"""Deterministic repository inspection tools with zero LLM latency."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

IGNORE_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".mypy_cache", ".pytest_cache"}
MANIFEST_NAMES = {
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "Makefile",
    "README.md",
}
ENTRYPOINT_CANDIDATES = {
    "__main__.py",
    "main.py",
    "app.py",
    "cli.py",
    "index.ts",
    "index.js",
    "tree.yaml",
    "README.md",
}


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


def list_dir(repo_path: str | Path, max_depth: int = 3, max_files: int = 120) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    if not root.exists():
        return {"exists": False, "files": [], "dirs": [], "total_files": 0}

    files: list[str] = []
    dirs: list[str] = []
    for current, dirnames, filenames in os.walk(root):
        rel_cur = Path(current).relative_to(root)
        depth = 0 if str(rel_cur) == "." else len(rel_cur.parts)
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS)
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


def scan_manifests(repo_path: str | Path) -> dict[str, Any]:
    listing = list_dir(repo_path, max_depth=3)
    found = [f for f in listing["files"] if Path(f).name in MANIFEST_NAMES or f.endswith(".yaml")]
    stack: list[str] = []
    if any(f.endswith(".py") or Path(f).name == "pyproject.toml" for f in listing["files"]):
        stack.append("Python")
    if any(Path(f).name == "package.json" for f in listing["files"]):
        stack.append("Node/JS")
    if any(f.endswith(".yaml") or f.endswith(".yml") for f in listing["files"]):
        stack.append("YAML-Config")
    if any(f.endswith(".md") for f in listing["files"]):
        stack.append("Markdown-Docs")
    return {"manifests": found, "detected_stack": stack}


def detect_entrypoints(repo_path: str | Path) -> dict[str, Any]:
    listing = list_dir(repo_path, max_depth=4)
    entrypoints = [f for f in listing["files"] if Path(f).name in ENTRYPOINT_CANDIDATES]
    return {"entrypoints": entrypoints}


def read_file_safe(repo_path: str | Path, rel_path: str, max_lines: int = 60) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    target = (root / rel_path).resolve()
    if not str(target).startswith(str(root)) or not target.is_file():
        return {"path": rel_path, "exists": False, "content": ""}
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    return {
        "path": rel_path,
        "exists": True,
        "total_lines": len(lines),
        "content": "\n".join(lines[:max_lines]),
    }


def search_code(repo_path: str | Path, query: str, max_hits: int = 10) -> dict[str, Any]:
    root = Path(repo_path).resolve()
    if not query or not root.exists():
        return {"query": query, "hits": []}
    needle = query.lower()
    listing = list_dir(root, max_depth=4, max_files=200)
    hits: list[dict[str, Any]] = []
    for rel in listing["files"]:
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


def run_tool(tool_name: str, repo_path: str | Path | None, params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    if not repo_path:
        return {"tool": tool_name, "skipped": True, "reason": "no_repo_path"}
    if tool_name == "list_dir":
        return list_dir(repo_path)
    if tool_name == "scan_manifests":
        return scan_manifests(repo_path)
    if tool_name == "detect_entrypoints":
        return detect_entrypoints(repo_path)
    if tool_name == "search_code":
        return search_code(repo_path, str(params.get("query", "")))
    if tool_name == "read_file":
        rel = params.get("path") or "README.md"
        return read_file_safe(repo_path, str(rel))
    if tool_name == "git_diff":
        return {"head_sha": git_head_sha(repo_path)}
    if tool_name == "run_tests":
        return {"tool": "run_tests", "note": "deferred_to_sandbox"}
    return {"tool": tool_name, "unsupported": True}
