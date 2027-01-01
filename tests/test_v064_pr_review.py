"""Unit tests for automated PR review entry point (`adt review-pr`) with Before-vs-After Pros/Cons analysis."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from adt.__main__ import main
from adt.engine.memory import RepoMemoryStore
from adt.pr_review import (
    PR_COMMENT_MARKER,
    post_github_pr_comment,
    resolve_github_pr_number,
    review_pr,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_sample_repo(root: Path) -> None:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "dev@example.com")
    _git(root, "config", "user.name", "ADT Test")
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "app.py").write_text("def greet() -> str:\n    return 'hello'\n", encoding="utf-8")
    (root / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial commit")


class _FakeHTTPResponse:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class TestV064PrReview(unittest.TestCase):
    def test_pr_review_collects_diff_recalls_repo_memory_and_renders_structural_pros_cons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo_repo"
            repo.mkdir()
            _init_sample_repo(repo)
            base_sha = _git(repo, "rev-parse", "HEAD")

            mem_dir = repo / ".adt" / "memory"
            store = RepoMemoryStore(mem_dir)
            ns = RepoMemoryStore.derive_namespace(repo)
            store.upsert(
                namespace=ns,
                memory_type="system_constraint",
                title="Use WAL mode for SQLite",
                content="All database connections in src/app.py must enable WAL mode.",
                key="constraint.sqlite_wal",
                protected=True,
                source_doc="docs/adr/001-sqlite.md",
                revision=base_sha,
            )

            _git(repo, "checkout", "-b", "feat/improve-greet")
            (repo / "src" / "app.py").write_text(
                "def greet(name: str = 'world') -> str:\n    return f'hello {name}'\n",
                encoding="utf-8",
            )
            _git(repo, "add", "src/app.py")
            _git(repo, "commit", "-m", "feat: add name parameter to greet")

            res = asyncio.run(
                review_pr(
                    repo,
                    base_ref="main",
                    head_ref="HEAD",
                    executor_mode="local",
                    memory_dir=mem_dir,
                    pr_title="Add name parameter to greet",
                )
            )
            self.assertEqual(res["verdict"], "pass")
            self.assertFalse(res["security_blocked"])
            self.assertEqual(res["files_changed_count"], 1)
            self.assertEqual(res["changed_files"][0]["path"], "src/app.py")
            self.assertGreaterEqual(len(res["recalled_memories"]), 1)
            self.assertEqual(res["recalled_memories"][0]["title"], "Use WAL mode for SQLite")
            self.assertTrue(res["recalled_memories"][0]["stale"])
            # Local structural review flags missing unit test for source change
            self.assertTrue(res["cons_and_risks"])
            self.assertTrue(res["suggestions"])
            self.assertIn(PR_COMMENT_MARKER, res["markdown"])
            self.assertIn("相比之前的好处", res["markdown"])
            self.assertIn("引入的坏处与风险", res["markdown"])
            self.assertIn("具体修改建议", res["markdown"])

    def test_pr_review_llm_mode_renders_pros_cons_suggestions_and_filters_hallucinated_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "llm_repo"
            repo.mkdir()
            _init_sample_repo(repo)
            _git(repo, "checkout", "-b", "feat/refactor-greet")
            (repo / "src" / "app.py").write_text(
                "def greet(name: str) -> str:\n    return f'hi {name.strip()}'\n",
                encoding="utf-8",
            )
            _git(repo, "add", "src/app.py")
            _git(repo, "commit", "-m", "refactor: require name parameter")

            fake_llm_reply = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "tldr": "函数签名收紧为必填参数，逻辑更清晰但破坏旧调用方兼容。",
                                    "pros": [
                                        {
                                            "title": "显式清洗输入空格",
                                            "detail": "相比之前固定返回字面量，现在支持动态称呼并自动 strip。",
                                            "files": ["src/app.py"],
                                        }
                                    ],
                                    "cons_and_risks": [
                                        {
                                            "severity": "high",
                                            "title": "破坏无参调用向后兼容",
                                            "detail": "去掉默认值后，所有 `greet()` 无参调用都会抛出 TypeError。",
                                            "files": ["src/app.py", "src/nonexistent_hallucinated.py"],
                                        }
                                    ],
                                    "suggestions": [
                                        {
                                            "file": "src/app.py",
                                            "issue": "缺少默认参数导致破坏性变更",
                                            "recommendation": "将签名改为 `def greet(name: str = 'world') -> str:` 保持向后兼容。",
                                        }
                                    ],
                                    "memory_alignment": "",
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
                "usage": {"total_tokens": 420},
            }

            with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_llm_reply)):
                res = asyncio.run(
                    review_pr(
                        repo,
                        base_ref="main",
                        head_ref="HEAD",
                        executor_mode="api",
                        api_key="test-key",
                        base_url="https://api.example.com/v1",
                        model="gpt-test",
                        pr_title="Refactor greet",
                    )
                )

            self.assertEqual(res["analysis_mode"], "llm (gpt-test)")
            self.assertEqual(res["total_tokens"], 420)
            self.assertEqual(res["verdict"], "needs_attention")
            self.assertIn("src/app.py", res["verified_referenced_files"])
            self.assertIn("src/nonexistent_hallucinated.py", res["hallucinated_referenced_files"])
            self.assertIn("破坏无参调用向后兼容", res["markdown"])
            self.assertIn("保持向后兼容", res["markdown"])
            self.assertIn("Gatekeeper 已拦截不存在的幻觉路径", res["markdown"])

    def test_pr_review_blocks_and_redacts_secret_files_and_inline_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "secret_repo"
            repo.mkdir()
            _init_sample_repo(repo)

            _git(repo, "checkout", "-b", "feat/oops-secret")
            fake_key = "sk-proj-1234567890ABCDEFGHIJKLMN"
            (repo / ".env").write_text(f"API_KEY={fake_key}\n", encoding="utf-8")
            (repo / "src" / "app.py").write_text(
                f"TOKEN = '{fake_key}'\ndef greet() -> str:\n    return 'hi'\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "oops committed secrets")

            res = asyncio.run(review_pr(repo, base_ref="main", head_ref="HEAD", executor_mode="local"))
            self.assertEqual(res["verdict"], "blocked_security")
            self.assertTrue(res["security_blocked"])
            self.assertIn(".env", res["secret_files_touched"])
            self.assertGreaterEqual(res["inline_secrets_added"], 1)
            self.assertNotIn(fake_key, res["markdown"])
            self.assertIn("BLOCKED (Security Gate)", res["markdown"])

            md_out = Path(td) / "review.md"
            json_out = Path(td) / "review.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(
                    [
                        "review-pr",
                        "--repo",
                        str(repo),
                        "--base",
                        "main",
                        "--head",
                        "HEAD",
                        "--executor",
                        "local",
                        "--out",
                        str(md_out),
                        "--json-out",
                        str(json_out),
                        "--fail-on-secrets",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertTrue(md_out.is_file())
            self.assertTrue(json_out.is_file())
            self.assertNotIn(fake_key, md_out.read_text(encoding="utf-8"))

    def test_post_github_pr_comment_creates_then_updates_idempotently(self) -> None:
        calls: list[tuple[str, str]] = []

        def _fake_urlopen(req, timeout=20):
            calls.append((req.get_method(), req.full_url))
            if req.get_method() == "GET":
                if len(calls) == 1:
                    return _FakeHTTPResponse([])
                return _FakeHTTPResponse([{"id": 777, "body": f"{PR_COMMENT_MARKER}\nold review"}])
            if req.get_method() == "POST":
                return _FakeHTTPResponse({"id": 777, "html_url": "https://github.com/o/r/pull/1#issuecomment-777"})
            if req.get_method() == "PATCH":
                return _FakeHTTPResponse({"id": 777, "html_url": "https://github.com/o/r/pull/1#issuecomment-777"})
            raise AssertionError(f"Unexpected method {req.get_method()}")

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            r1 = post_github_pr_comment("o/r", 1, f"{PR_COMMENT_MARKER}\nfirst", "ghp_testtoken")
            r2 = post_github_pr_comment("o/r", 1, f"{PR_COMMENT_MARKER}\nsecond", "ghp_testtoken")

        self.assertEqual(r1["action"], "created")
        self.assertEqual(r2["action"], "updated")
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[3][0], "PATCH")
        self.assertTrue(calls[3][1].endswith("/issues/comments/777"))

    def test_resolve_github_pr_number_from_event_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "event.json"
            ev.write_text(json.dumps({"pull_request": {"number": 42}}), encoding="utf-8")
            self.assertEqual(resolve_github_pr_number(event_path=ev), 42)
            self.assertEqual(resolve_github_pr_number(explicit_pr_number=9, event_path=ev), 9)


if __name__ == "__main__":
    unittest.main()
