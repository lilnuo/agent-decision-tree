"""Regression tests for external open-source repo stress-test fixes ISS-017..020 (v0.5.0-rc3)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from adt.tools.repo_tools import (
    _detect_test_plan,
    detect_entrypoints,
    extract_key_symbols,
    list_dir,
    read_entrypoints_bundle,
)


class TestV05Rc3ExternalRepoFixes(unittest.TestCase):
    def test_iss017_core_first_list_dir_prevents_docs_starvation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "typer"
            root.mkdir()
            # Huge docs_src/ sorting alphabetically before typer/
            docs_src = root / "docs_src" / "samples"
            docs_src.mkdir(parents=True)
            for i in range(40):
                (docs_src / f"tutorial_{i}.py").write_text("print('doc')\n", encoding="utf-8")
            (root / "typer").mkdir()
            (root / "typer" / "main.py").write_text("class Typer: pass\n", encoding="utf-8")
            (root / "typer" / "core.py").write_text("def run(): pass\n", encoding="utf-8")

            listing = list_dir(root, max_files=15)
            # Even when max_files is small, core `typer/` directory MUST be scanned before `docs_src/`!
            self.assertIn("typer/main.py", listing["files"])
            self.assertIn("typer/core.py", listing["files"])

    def test_iss018_demotes_docs_tutorials_and_dash_tests_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "index.ts").write_text("export const app = 1\n", encoding="utf-8")
            (root / "runtime-tests" / "workerd").mkdir(parents=True)
            (root / "runtime-tests" / "workerd" / "index.ts").write_text("export const test = 1\n", encoding="utf-8")
            (root / "tutorials" / "basics").mkdir(parents=True)
            (root / "tutorials" / "basics" / "main.go").write_text("package main\n", encoding="utf-8")
            (root / "tea.go").write_text("package tea\ntype Program struct{}\n", encoding="utf-8")

            listing = list_dir(root)
            ep = detect_entrypoints(root, listing=listing)
            bundle = read_entrypoints_bundle(root, candidate_paths=ep["code_entrypoints"], max_files=2, listing=listing)
            self.assertEqual(bundle["source_files_read"], ["src/index.ts", "tea.go"])

    def test_iss019_typescript_export_const_type_and_barrel_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "index.ts").write_text(
                "export type Context = { req: Request }\n"
                "export const createApp = () => ({})\n"
                "export { Hono } from './hono'\n",
                encoding="utf-8",
            )
            res = extract_key_symbols(root, candidate_paths=["src/index.ts"])
            self.assertGreaterEqual(len(res["hits"]), 3)

    def test_iss020_package_json_test_script_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                json.dumps({"name": "demo", "scripts": {"test": "vitest run"}}),
                encoding="utf-8",
            )
            cmd, cwd = _detect_test_plan(root)
            self.assertEqual(cwd, root)
            self.assertIn(cmd, (["npm", "test"], ["pnpm", "test"], ["yarn", "test"], ["bun", "test"]))

            # Placeholder npm init script must be ignored
            root2 = Path(tmp) / "empty_pkg"
            root2.mkdir()
            (root2 / "package.json").write_text(
                json.dumps({"name": "empty", "scripts": {"test": 'echo "Error: no test specified" && exit 1'}}),
                encoding="utf-8",
            )
            cmd2, _ = _detect_test_plan(root2)
            self.assertIsNone(cmd2)


if __name__ == "__main__":
    unittest.main()
