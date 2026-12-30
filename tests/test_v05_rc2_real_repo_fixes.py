"""Regression tests for real-repo stress-test fixes ISS-012..016 (v0.5.0-rc2)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from adt.tools.repo_tools import (
    _detect_test_plan,
    detect_entrypoints,
    list_dir,
    read_entrypoints_bundle,
    read_file_safe,
    run_tests_safe,
    scan_manifests,
    search_code,
)


class TestV05Rc2RealRepoFixes(unittest.TestCase):
    def test_iss012_hidden_dot_dirs_do_not_starve_list_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Simulate a huge hidden browser profile / cache directory sorting before 'a-z'
            cache_dir = root / ".chrome-profile" / "Default"
            cache_dir.mkdir(parents=True)
            for i in range(40):
                (cache_dir / f"blob_{i}.dat").write_text("junk", encoding="utf-8")
            (root / "ai").mkdir()
            (root / "ai" / "solver.go").write_text("package ai\nfunc Solve(){}\n", encoding="utf-8")
            (root / "main.go").write_text("package main\nfunc main(){}\n", encoding="utf-8")

            listing = list_dir(root, max_files=20)
            self.assertFalse(listing["truncated"])
            self.assertIn("ai/solver.go", listing["files"])
            self.assertIn("main.go", listing["files"])
            self.assertFalse(any(f.startswith(".chrome-profile") for f in listing["files"]))

    def test_iss013_per_repo_recursion_guard_allows_isolated_fixture_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_a = root / "repo_a"
            repo_b = root / "repo_b"
            (repo_a / "tests").mkdir(parents=True)
            (repo_b / "tests").mkdir(parents=True)
            (repo_b / "tests" / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertEqual(1, 1)\n",
                encoding="utf-8",
            )

            prev = os.environ.get("ADT_TESTING_REPOS")
            os.environ["ADT_TESTING_REPOS"] = str(repo_a.resolve())
            try:
                # Same repo_a must be blocked by recursion guard
                blocked = run_tests_safe(repo_a)
                self.assertFalse(blocked["executed"])
                self.assertEqual(blocked["reason"], "nested_test_guard")

                # Different isolated repo_b must NOT be falsely blocked!
                ok = run_tests_safe(repo_b)
                self.assertTrue(ok["executed"])
                self.assertTrue(ok["passed"])
            finally:
                if prev is None:
                    os.environ.pop("ADT_TESTING_REPOS", None)
                else:
                    os.environ["ADT_TESTING_REPOS"] = prev

    def test_iss014_demote_init_private_markup_dumps_and_exclude_fixture_stack_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__main__.py").write_text("def main(): pass\n", encoding="utf-8")
            (root / "src" / "pkg" / "__init__.py").write_text("__version__='0.1'\n", encoding="utf-8")
            (root / "src" / "pkg" / "_private.py").write_text("x = 1\n", encoding="utf-8")
            (root / "src" / "pkg" / "engine.py").write_text("class Engine: pass\n", encoding="utf-8")
            (root / "src" / "pkg" / "router.py").write_text("class Router: pass\n", encoding="utf-8")
            # Captured debug HTML dump should NOT steal slots from real Python code
            (root / "page.html").write_text("<html>dump</html>\n", encoding="utf-8")
            # Test fixture in Go/JS should NOT pollute main repo stack
            (root / "tests" / "fixtures" / "fake_go").mkdir(parents=True)
            (root / "tests" / "fixtures" / "fake_go" / "main.go").write_text("package main\n", encoding="utf-8")

            listing = list_dir(root)
            manifests = scan_manifests(root, listing=listing)
            self.assertEqual(manifests["primary_language"], "Python")
            self.assertNotIn("Go", manifests["detected_stack"])

            ep = detect_entrypoints(root, listing=listing)
            bundle = read_entrypoints_bundle(root, candidate_paths=ep["code_entrypoints"], max_files=3, listing=listing)
            top = bundle["source_files_read"]
            self.assertEqual(top[0], "src/pkg/__main__.py")
            self.assertIn("src/pkg/engine.py", top)
            self.assertIn("src/pkg/router.py", top)
            self.assertNotIn("src/pkg/__init__.py", top)
            self.assertNotIn("src/pkg/_private.py", top)
            self.assertNotIn("page.html", top)

    def test_iss015_monorepo_subdir_test_detection_and_plugin_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mac").mkdir()
            (root / "mac" / "go.mod").write_text("module demo\ngo 1.22\n", encoding="utf-8")
            (root / "windows").mkdir()
            (root / "windows" / "go.mod").write_text("module demo\ngo 1.22\n", encoding="utf-8")
            (root / "plugin.json").write_text('{"name":"mv"}', encoding="utf-8")
            (root / "mcp_config.json").write_text("{}", encoding="utf-8")
            (root / "server").mkdir()
            (root / "server" / "mcp_server.py").write_text("def run(): pass\n", encoding="utf-8")

            cmd, cwd = _detect_test_plan(root)
            self.assertEqual(cmd, ["go", "test", "./..."])
            self.assertIn(cwd.name, ("mac", "windows"))

            manifests = scan_manifests(root)
            self.assertIn("plugin.json", manifests["manifests"])
            self.assertIn("mcp_config.json", manifests["manifests"])

            ep = detect_entrypoints(root)
            self.assertIn("server/mcp_server.py", ep["code_entrypoints"])

    def test_iss016_secret_files_blocked_from_read_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("API_KEY=super_secret_token_12345\n", encoding="utf-8")
            (root / ".env.example").write_text("API_KEY=placeholder\n", encoding="utf-8")
            (root / "server.key").write_text("PRIVATE KEY DATA\n", encoding="utf-8")
            (root / "app.py").write_text("TOKEN_NAME = 'API_KEY'\n", encoding="utf-8")

            env_res = read_file_safe(root, ".env")
            self.assertTrue(env_res.get("blocked"))
            self.assertEqual(env_res["reason"], "secret_file_redacted")
            self.assertEqual(env_res["content"], "")

            key_res = read_file_safe(root, "server.key")
            self.assertTrue(key_res.get("blocked"))

            # .env.example template remains readable
            ex_res = read_file_safe(root, ".env.example")
            self.assertFalse(ex_res.get("blocked", False))
            self.assertIn("placeholder", ex_res["content"])

            # search_code must NEVER leak secret content from .env
            hits = search_code(root, "super_secret_token_12345")
            self.assertEqual(hits["hits"], [])


if __name__ == "__main__":
    unittest.main()
