"""Deterministic repository inspection tools with zero LLM latency (multi-language)."""

from __future__ import annotations

import os
import re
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

MANIFEST_NAMES = set(MANIFEST_TO_LANG.keys()) | {"Makefile", "Dockerfile", "README.md"}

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

AUX_DIR_PREFIXES = ("tools/", "scripts/", "examples/", "tests/", "test/", "benchmarks/", "fixtures/")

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

SYMBOL_PATTERNS = [
    re.compile(r"^\s*(?:func|type)\s+[A-Za-z0-9_\(\)\*\s]+"),
    re.compile(r"^\s*(?:async\s+def|def|class)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|interface)\s+[A-Za-z0-9_]+"),
    re.compile(r"^\s*(?:pub\s+)?(?:fn|struct|enum|trait)\s+[A-Za-z0-9_]+"),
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


def list_dir(repo_path: str | Path, max_depth: int = 4, max_files: int = 240) -> dict[str, Any]:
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


def scan_manifests(repo_path: str | Path, listing: dict[str, Any] | None = None) -> dict[str, Any]:
    listing = listing or list_dir(repo_path, max_depth=4, max_files=300)
    files = listing["files"]
    found_manifests = [f for f in files if Path(f).name in MANIFEST_NAMES or f.endswith((".yaml", ".yml"))]

    lang_counts: dict[str, int] = {}
    for rel in files:
        lang = EXT_TO_LANG.get(Path(rel).suffix.lower())
        if lang:
            lang_counts[lang] = lang_counts.get(lang, 0) + 1

    root_manifest_langs: set[str] = set()
    for rel in found_manifests:
        name = Path(rel).name
        if name in MANIFEST_TO_LANG:
            lang = MANIFEST_TO_LANG[name]
            if "/" not in rel:
                root_manifest_langs.add(lang)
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


def _is_aux_path(rel: str) -> bool:
    low = rel.lower()
    return any(low.startswith(prefix) or f"/{prefix}" in low for prefix in AUX_DIR_PREFIXES)


def _is_bundled_or_generated(rel: str) -> bool:
    name = Path(rel).name.lower()
    return any(name == pat or pat in name for pat in BUNDLED_OR_GENERATED_PATTERNS)


def detect_entrypoints(repo_path: str | Path, listing: dict[str, Any] | None = None) -> dict[str, Any]:
    listing = listing or list_dir(repo_path, max_depth=4, max_files=300)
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

    # Prioritize core non-auxiliary paths first, then shallower paths (main.go -> server/main.go -> tools/*/main.go)
    code_entries.sort(key=lambda p: (1 if _is_aux_path(p) else 0, p.count("/"), p))
    doc_entries.sort(key=lambda p: (1 if _is_aux_path(p) else 0, p.count("/"), p))
    return {
        "code_entrypoints": code_entries,
        "doc_entrypoints": doc_entries,
        "entrypoints": code_entries + doc_entries,
    }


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


def read_entrypoints_bundle(
    repo_path: str | Path,
    candidate_paths: list[str] | None = None,
    max_files: int = 3,
    max_lines_per_file: int = 50,
    listing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reads top verified core code entrypoints (demoting tools/examples) so downstream nodes get rich source code."""
    paths = list(candidate_paths or [])
    if not paths:
        ep = detect_entrypoints(repo_path, listing=listing)
        paths = ep["code_entrypoints"] or ep["doc_entrypoints"]

    # Prefer handwritten core entrypoints first; demote auxiliary dirs and bundled/minified artifacts
    core_entries = [p for p in paths if not _is_aux_path(p) and not _is_bundled_or_generated(p)]
    aux_entries = [p for p in paths if _is_aux_path(p) and not _is_bundled_or_generated(p)]
    selected: list[str] = list(core_entries[:max_files])

    if len(selected) < max_files and listing:
        core_sources = [
            f
            for f in listing.get("files", [])
            if Path(f).suffix.lower() in EXT_TO_LANG
            and not _is_aux_path(f)
            and not _is_bundled_or_generated(f)
            and "test" not in Path(f).name.lower()
            and f not in selected
        ]
        core_sources.sort(key=lambda p: (p.count("/"), p))
        for src in core_sources:
            if len(selected) >= max_files:
                break
            selected.append(src)

    for aux in aux_entries:
        if len(selected) >= max_files:
            break
        if aux not in selected:
            selected.append(aux)

    files_out: list[dict[str, Any]] = []
    source_files_read: list[str] = []
    for rel in selected[:max_files]:
        res = read_file_safe(repo_path, rel, max_lines=max_lines_per_file)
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

    listing = listing or list_dir(root, max_depth=4, max_files=240)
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
    listing = listing or list_dir(root, max_depth=4, max_files=240)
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


ALLOWED_TEST_BINARIES = {"python", "python3", "pytest", "go", "cargo", "npm", "node"}
SHELL_META_CHARS = {";", "|", "&", "`", "$", ">", "<", "\n", "\r"}


def git_diff_summary(repo_path: str | Path, max_diff_lines: int = 120) -> dict[str, Any]:
    """Deterministic git working-tree & diff summary with safe fallback for non-git dirs."""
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
        for raw_line in st.stdout.splitlines():
            if len(raw_line) >= 4:
                path_part = raw_line[3:].strip()
                if " -> " in path_part:
                    path_part = path_part.split(" -> ", 1)[1].strip()
                if path_part:
                    changed.append(path_part)

        stat_proc = subprocess.run(
            ["git", "diff", "--stat"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        diff_proc = subprocess.run(
            ["git", "diff", "--unified=2"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        diff_lines = diff_proc.stdout.splitlines()
        has_code = any(Path(p).suffix.lower() in EXT_TO_LANG for p in changed)
        return {
            "is_git_repo": True,
            "head_sha": head_sha,
            "changed_files": changed,
            "has_code_changes": has_code,
            "diff_stat": stat_proc.stdout.strip(),
            "diff_excerpt": "\n".join(diff_lines[:max_diff_lines]),
            "diff_truncated": len(diff_lines) > max_diff_lines,
        }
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


def _detect_default_test_cmd(root: Path) -> list[str] | None:
    if (root / "go.mod").is_file():
        return ["go", "test", "./..."]
    if (root / "tests").is_dir():
        return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    if any(root.glob("test_*.py")):
        return [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py", "-v"]
    return None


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
    return True


def run_tests_safe(
    repo_path: str | Path,
    test_cmd: list[str] | None = None,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """
    Controlled, shell-free test runner with recursion guard and allowlisted binaries.
    Returns passed=None when tests were not executed (never fabricates True).
    """
    if os.environ.get("ADT_INSIDE_RUN_TESTS") == "1":
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "duration_ms": 0.0,
            "reason": "nested_test_guard",
            "stdout_tail": "",
            "stderr_tail": "",
        }

    root = Path(repo_path).resolve()
    if not root.exists():
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
            "duration_ms": 0.0,
            "reason": "repo_missing",
            "stdout_tail": "",
            "stderr_tail": "",
        }

    cmd = list(test_cmd) if test_cmd else _detect_default_test_cmd(root)
    if not cmd:
        return {
            "executed": False,
            "passed": None,
            "returncode": None,
            "command": [],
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
            "duration_ms": 0.0,
            "reason": "disallowed_command",
            "stdout_tail": "",
            "stderr_tail": f"Disallowed test command: {cmd}",
        }

    env = dict(os.environ)
    env["ADT_INSIDE_RUN_TESTS"] = "1"
    if (root / "src").is_dir():
        prev_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{root / 'src'}:{prev_pp}" if prev_pp else str(root / "src")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        passed = proc.returncode == 0
        return {
            "executed": True,
            "passed": passed,
            "returncode": proc.returncode,
            "command": cmd,
            "duration_ms": elapsed_ms,
            "reason": "ok" if passed else "test_failed",
            "stdout_tail": "\n".join(proc.stdout.splitlines()[-20:]),
            "stderr_tail": "\n".join(proc.stderr.splitlines()[-20:]),
        }
    except subprocess.TimeoutExpired:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "executed": True,
            "passed": False,
            "returncode": None,
            "command": cmd,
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
            res = read_file_safe(repo_path, str(rel))
            if res.get("exists") and Path(str(rel)).suffix.lower() in EXT_TO_LANG:
                res["source_files_read"] = [str(rel)]
            return res
        return read_entrypoints_bundle(
            repo_path,
            candidate_paths=params.get("candidate_paths"),
            listing=cached_listing,
        )
    if tool_name == "git_diff":
        return git_diff_summary(repo_path)
    if tool_name == "run_tests":
        if params.get("enable_test_runner") or params.get("code_changed") or params.get("test_cmd"):
            return run_tests_safe(
                repo_path,
                test_cmd=params.get("test_cmd"),
                timeout_s=float(params.get("test_timeout_s", 15.0)),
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
