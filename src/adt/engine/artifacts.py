"""Large tool output offloading & context budget management for production runs.

When git diffs, test logs, directory listings, or file reads exceed inline context budgets,
the full sanitized payload is atomically written to `<artifacts_dir>/` and only a compact
structured summary + artifact path pointer is injected into the LLM / host context.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Atomically write text via sibling temp file + os.replace so crashes never corrupt files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        with open(tmp, "w", encoding=encoding) as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


class ArtifactManager:
    """Spills oversized tool outputs to disk and returns budgeted summaries + file pointers."""

    def __init__(
        self,
        artifacts_dir: str | Path | None = None,
        *,
        max_inline_diff_chars: int = 3500,
        max_inline_test_log_chars: int = 2500,
        max_inline_list_files: int = 80,
        max_inline_file_chars: int = 4000,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir is not None else None
        self.max_inline_diff_chars = max_inline_diff_chars
        self.max_inline_test_log_chars = max_inline_test_log_chars
        self.max_inline_list_files = max_inline_list_files
        self.max_inline_file_chars = max_inline_file_chars

    def _write_artifact(self, filename: str, content: str, kind: str, node_id: str) -> dict[str, Any] | None:
        if self.artifacts_dir is None:
            return None
        safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in filename)
        target = self.artifacts_dir / safe_name
        atomic_write_text(target, content)
        return {
            "node_id": node_id,
            "kind": kind,
            "path": str(target),
            "bytes": len(content.encode("utf-8")),
            "lines": len(content.splitlines()),
        }

    def offload_tool_result(
        self,
        node_id: str,
        tool_name: str,
        result: Any,
    ) -> tuple[Any, list[dict[str, Any]]]:
        """Sanitize private _full_* keys, spill oversized outputs to artifacts_dir, and enforce budgets."""
        if not isinstance(result, dict):
            return result, []

        out = dict(result)
        artifacts: list[dict[str, Any]] = []

        if tool_name == "git_diff":
            full_diff = out.pop("_full_diff", None)
            excerpt = str(out.get("diff_excerpt", ""))
            source_diff = full_diff if isinstance(full_diff, str) else excerpt
            total_lines = len(source_diff.splitlines()) if source_diff else 0
            needs_offload = bool(out.get("diff_truncated")) or len(source_diff) > self.max_inline_diff_chars
            if needs_offload and source_diff:
                art = self._write_artifact(f"{node_id}-git_diff.patch", source_diff + "\n", "git_diff", node_id)
                if art is not None:
                    artifacts.append(art)
                    out["diff_artifact_path"] = art["path"]
                out["diff_total_lines"] = total_lines
                out["diff_truncated"] = True
                if len(excerpt) > self.max_inline_diff_chars:
                    out["diff_excerpt"] = excerpt[: self.max_inline_diff_chars].rstrip() + "\n... [truncated; see diff_artifact_path]"
            return out, artifacts

        if tool_name == "run_tests":
            full_stdout = out.pop("_full_stdout", None)
            full_stderr = out.pop("_full_stderr", None)
            stdout_tail = str(out.get("stdout_tail", ""))
            stderr_tail = str(out.get("stderr_tail", ""))
            raw_stdout = full_stdout if isinstance(full_stdout, str) else stdout_tail
            raw_stderr = full_stderr if isinstance(full_stderr, str) else stderr_tail
            combined = ""
            if raw_stdout:
                combined += "=== STDOUT ===\n" + raw_stdout.rstrip() + "\n"
            if raw_stderr:
                combined += "=== STDERR ===\n" + raw_stderr.rstrip() + "\n"
            out["stdout_total_lines"] = len(raw_stdout.splitlines()) if raw_stdout else 0
            out["stderr_total_lines"] = len(raw_stderr.splitlines()) if raw_stderr else 0

            needs_offload = (
                len(combined) > self.max_inline_test_log_chars
                or (isinstance(full_stdout, str) and len(full_stdout) > len(stdout_tail))
                or (isinstance(full_stderr, str) and len(full_stderr) > len(stderr_tail))
            )
            if needs_offload and combined:
                art = self._write_artifact(f"{node_id}-run_tests.log", combined, "run_tests", node_id)
                if art is not None:
                    artifacts.append(art)
                    out["log_artifact_path"] = art["path"]
                out["log_truncated"] = True
                if len(stdout_tail) > self.max_inline_test_log_chars // 2:
                    out["stdout_tail"] = "... [truncated; see log_artifact_path]\n" + stdout_tail[-(self.max_inline_test_log_chars // 2) :]
                if len(stderr_tail) > self.max_inline_test_log_chars:
                    out["stderr_tail"] = "... [truncated; see log_artifact_path]\n" + stderr_tail[-self.max_inline_test_log_chars :]
            return out, artifacts

        if tool_name == "list_dir":
            files = out.get("files")
            if isinstance(files, list) and len(files) > self.max_inline_list_files:
                art = self._write_artifact(
                    f"{node_id}-list_dir.json",
                    json.dumps(out, ensure_ascii=False, indent=2) + "\n",
                    "list_dir",
                    node_id,
                )
                if art is not None:
                    artifacts.append(art)
                    out["artifact_path"] = art["path"]
                out["files"] = files[: self.max_inline_list_files]
                out["inline_files_truncated"] = True
            return out, artifacts

        if tool_name == "read_file":
            if "files" in out and isinstance(out["files"], list):
                new_files: list[dict[str, Any]] = []
                for idx, item in enumerate(out["files"]):
                    if isinstance(item, dict):
                        content = str(item.get("content", ""))
                        if len(content) > self.max_inline_file_chars:
                            rel = str(item.get("path", f"file_{idx}"))
                            art = self._write_artifact(
                                f"{node_id}-read-{idx}-{Path(rel).name}.txt",
                                content,
                                "read_file",
                                node_id,
                            )
                            item_copy = dict(item)
                            if art is not None:
                                artifacts.append(art)
                                item_copy["artifact_path"] = art["path"]
                            item_copy["content"] = content[: self.max_inline_file_chars].rstrip() + "\n... [truncated; see artifact_path]"
                            item_copy["truncated"] = True
                            new_files.append(item_copy)
                        else:
                            new_files.append(item)
                    else:
                        new_files.append(item)
                out["files"] = new_files
            elif isinstance(out.get("content"), str) and len(out["content"]) > self.max_inline_file_chars:
                rel = str(out.get("path", "file"))
                art = self._write_artifact(
                    f"{node_id}-read-{Path(rel).name}.txt",
                    out["content"],
                    "read_file",
                    node_id,
                )
                if art is not None:
                    artifacts.append(art)
                    out["artifact_path"] = art["path"]
                out["content"] = out["content"][: self.max_inline_file_chars].rstrip() + "\n... [truncated; see artifact_path]"
                out["truncated"] = True
            return out, artifacts

        # Strip any private _full_* keys on other tools just in case
        for key in [k for k in out if k.startswith("_full_")]:
            out.pop(key, None)
        return out, artifacts
