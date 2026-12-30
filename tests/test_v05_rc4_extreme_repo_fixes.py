"""Regression tests for extreme cross-ecosystem OSS fixes ISS-021..023 (v0.5.0-rc4)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adt.tools.repo_tools import (
    _detect_test_plan,
    detect_entrypoints,
    extract_key_symbols,
    list_dir,
    read_entrypoints_bundle,
    scan_manifests,
)


class TestV05Rc4ExtremeRepoFixes(unittest.TestCase):
    def test_iss021_java_deep_maven_tree_symbols_and_mvn_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "gson"
            java_pkg = root / "gson" / "src" / "main" / "java" / "com" / "google" / "gson"
            java_pkg.mkdir(parents=True)
            (root / "pom.xml").write_text("<project></project>\n", encoding="utf-8")
            (root / "README.md").write_text("# Gson\n", encoding="utf-8")
            (root / "gson" / "README.md").write_text("# Module\n", encoding="utf-8")
            (java_pkg / "Gson.java").write_text(
                "package com.google.gson;\npublic final class Gson {\n  public String toJson(Object src) { return \"\"; }\n}\n",
                encoding="utf-8",
            )
            (java_pkg / "JsonElement.java").write_text(
                "package com.google.gson;\npublic abstract class JsonElement {}\n",
                encoding="utf-8",
            )

            listing = list_dir(root)
            self.assertIn("gson/src/main/java/com/google/gson/Gson.java", listing["files"])
            ep = detect_entrypoints(root, listing=listing)
            bundle = read_entrypoints_bundle(root, candidate_paths=ep["entrypoints"], listing=listing, max_files=2)
            self.assertIn("gson/src/main/java/com/google/gson/Gson.java", bundle["source_files_read"])

            syms = extract_key_symbols(root, listing=listing)
            self.assertGreaterEqual(len(syms["hits"]), 2)

            cmd, cwd = _detect_test_plan(root)
            self.assertEqual(cmd, ["mvn", "test"])
            self.assertEqual(cwd, root)

    def test_iss022_packages_monorepo_demotes_bench_and_docs_prefix_and_boosts_repo_pkg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "zod"
            (root / "packages" / "bench").mkdir(parents=True)
            (root / "packages" / "bench" / "index.ts").write_text("export const b = 1;\n", encoding="utf-8")
            (root / "packages" / "docs-v3").mkdir(parents=True)
            (root / "packages" / "docs-v3" / "index.html").write_text("<html>docs</html>\n", encoding="utf-8")
            (root / "packages" / "zod" / "src").mkdir(parents=True)
            (root / "packages" / "zod" / "src" / "index.ts").write_text("export const z = {};\n", encoding="utf-8")
            (root / "packages" / "mini" / "src").mkdir(parents=True)
            (root / "packages" / "mini" / "src" / "index.ts").write_text("export const m = {};\n", encoding="utf-8")

            listing = list_dir(root)
            ep = detect_entrypoints(root, listing=listing)
            self.assertEqual(ep["code_entrypoints"][0], "packages/zod/src/index.ts")
            bundle = read_entrypoints_bundle(root, candidate_paths=ep["code_entrypoints"], max_files=2, listing=listing)
            self.assertEqual(bundle["source_files_read"], ["packages/zod/src/index.ts", "packages/mini/src/index.ts"])

    def test_iss023_non_root_support_manifest_does_not_pollute_stack_and_cmake_ctest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "fmt"
            (root / "src").mkdir(parents=True)
            (root / "include" / "fmt").mkdir(parents=True)
            (root / "support").mkdir(parents=True)
            (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.10)\n", encoding="utf-8")
            (root / "src" / "format.cc").write_text("class Formatter {};\n", encoding="utf-8")
            (root / "include" / "fmt" / "core.h").write_text("template <typename T> struct Arg {};\n", encoding="utf-8")
            (root / "support" / "build.gradle").write_text("// helper\n", encoding="utf-8")

            manifests = scan_manifests(root)
            self.assertEqual(manifests["primary_language"], "C/C++")
            self.assertNotIn("Java", manifests["detected_stack"])

            cmd, cwd = _detect_test_plan(root)
            self.assertEqual(cmd, ["ctest", "--output-on-failure"])
            self.assertEqual(cwd, root)


if __name__ == "__main__":
    unittest.main()
