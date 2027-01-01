"""Unit tests for v0.6.2 durable repo memory (namespace, write-protection, provenance, idempotency, recall)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from adt.__main__ import main as cli_main
from adt.engine.memory import MemoryProtectionError, RepoMemoryStore
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.local_deterministic import LocalDeterministicExecutor


ROOT = Path(__file__).resolve().parents[1]
TREE_PATH = ROOT / "config" / "tree.yaml"


class TestRepoDurableMemory(unittest.TestCase):
    def test_namespace_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RepoMemoryStore(Path(tmp) / "memory")
            store.upsert(
                namespace="repo-alpha",
                memory_type="architectural_decision",
                key="arch.zero_deps",
                title="Zero runtime dependencies",
                content="Keep core runtime strictly Python 3.10+ stdlib only.",
            )
            store.upsert(
                namespace="repo-beta",
                memory_type="system_constraint",
                key="sys.redis_cluster",
                title="Redis cluster mode required",
                content="All cache keys must use hash tags for slot alignment.",
            )

            alpha_list = store.list_memories(namespace="repo-alpha")
            beta_list = store.list_memories(namespace="repo-beta")
            self.assertEqual(len(alpha_list), 1)
            self.assertEqual(alpha_list[0]["key"], "arch.zero_deps")
            self.assertEqual(len(beta_list), 1)
            self.assertEqual(beta_list[0]["key"], "sys.redis_cluster")

            # Recall in repo-alpha must never leak repo-beta memories
            recalled = store.recall("Redis cluster hash tags", namespace="repo-alpha")
            self.assertEqual(recalled, [])

    def test_write_protection_and_revision_bump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RepoMemoryStore(Path(tmp) / "memory")
            rec, action = store.upsert(
                namespace="adt",
                memory_type="architectural_decision",
                key="arch.no_external_deps",
                title="Zero external runtime dependencies",
                content="Do not add third-party packages to pyproject.toml dependencies.",
                protected=True,
                source_doc="docs/adr/001-zero-deps.md",
                revision="rev-1",
            )
            self.assertEqual(action, "created")
            self.assertTrue(rec["protected"])

            # Ordinary update without a new revision must be rejected
            with self.assertRaises(MemoryProtectionError):
                store.upsert(
                    namespace="adt",
                    memory_type="architectural_decision",
                    key="arch.no_external_deps",
                    title="Zero external runtime dependencies",
                    content="Maybe add pydantic later.",
                )

            # Block mode returns structured blocked_protected instead of raising
            blocked, b_action = store.upsert(
                namespace="adt",
                memory_type="architectural_decision",
                key="arch.no_external_deps",
                title="Zero external runtime dependencies",
                content="Same revision overwrite attempt.",
                revision="rev-1",
                on_protected="block",
            )
            self.assertEqual(b_action, "blocked_protected")
            self.assertTrue(blocked["blocked"])

            # Deleting protected memory without force=True must fail
            with self.assertRaises(MemoryProtectionError):
                store.delete(namespace="adt", key="arch.no_external_deps")

            # Explicit new revision from the same source_doc succeeds
            updated, u_action = store.upsert(
                namespace="adt",
                memory_type="architectural_decision",
                key="arch.no_external_deps",
                title="Zero external runtime dependencies",
                content="Strictly stdlib only; optional dev extras allowed.",
                source_doc="docs/adr/001-zero-deps.md",
                revision="rev-2",
            )
            self.assertEqual(u_action, "updated")
            self.assertEqual(updated["revision"], "rev-2")
            self.assertTrue(updated["protected"])
            self.assertEqual(updated["memory_id"], rec["memory_id"])

    def test_idempotency_key_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RepoMemoryStore(Path(tmp) / "memory")
            first, act1 = store.upsert(
                namespace="adt",
                memory_type="rejected_approach",
                key="rej.langchain_runtime",
                title="Rejected heavy agent framework",
                content="Avoid heavyweight orchestration wrappers to keep cold-start <50ms.",
                protected=True,
                source_doc="docs/adr/002-runtime.md",
                revision="sha-abc123",
                idempotency_key="ingest:adr002:sha-abc123:0",
            )
            second, act2 = store.upsert(
                namespace="adt",
                memory_type="rejected_approach",
                key="rej.langchain_runtime",
                title="Rejected heavy agent framework",
                content="Retry payload with same idempotency key.",
                protected=True,
                source_doc="docs/adr/002-runtime.md",
                revision="sha-abc123",
                idempotency_key="ingest:adr002:sha-abc123:0",
            )
            self.assertEqual(act1, "created")
            self.assertEqual(act2, "idempotent_hit")
            self.assertEqual(first["memory_id"], second["memory_id"])
            self.assertEqual(second["content"], first["content"])
            self.assertEqual(len(store.list_memories(namespace="adt")), 1)

    def test_bidirectional_provenance_and_staleness_recall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RepoMemoryStore(Path(tmp) / "memory")
            store.upsert(
                namespace="adt",
                memory_type="system_constraint",
                key="sys.gatekeeper_refs",
                title="Gatekeeper checks referenced files",
                content="Every referenced_files path must exist in the target repository.",
                tags=["gatekeeper", "validation"],
                protected=True,
                source_doc="docs/architecture.md",
                revision="commit-aaa",
            )
            store.upsert(
                namespace="adt",
                memory_type="verified_fact",
                key="fact.hybrid_router",
                title="Hybrid router fast rules run under 1ms",
                content="Deterministic fast_rules execute before any LLM fallback.",
                tags=["router", "latency"],
                source_doc="docs/architecture.md",
                revision="commit-bbb",
            )

            by_doc = store.query_by_source("docs/architecture.md")
            self.assertEqual(len(by_doc), 2)
            by_doc_rev = store.query_by_source("docs/architecture.md", revision="commit-aaa")
            self.assertEqual(len(by_doc_rev), 1)
            self.assertEqual(by_doc_rev[0]["key"], "sys.gatekeeper_refs")

            # Recall anchored to commit-bbb marks commit-aaa as stale
            recalled = store.recall(
                "gatekeeper referenced files router",
                namespace="adt",
                current_revision="commit-bbb",
                include_stale=True,
            )
            by_key = {item["key"]: item for item in recalled}
            self.assertIn("sys.gatekeeper_refs", by_key)
            self.assertTrue(by_key["sys.gatekeeper_refs"]["stale"])
            self.assertIn("fact.hybrid_router", by_key)
            self.assertFalse(by_key["fact.hybrid_router"]["stale"])

            # include_stale=False filters out commit-aaa
            fresh_only = store.recall(
                "gatekeeper referenced files router",
                namespace="adt",
                current_revision="commit-bbb",
                include_stale=False,
            )
            self.assertEqual([item["key"] for item in fresh_only], ["fact.hybrid_router"])

    def test_engine_memory_first_recall_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "sample_repo"
            repo_dir.mkdir()
            (repo_dir / "README.md").write_text("# Sample Repo\n", encoding="utf-8")

            mem_dir = repo_dir / ".adt" / "memory"
            store = RepoMemoryStore(mem_dir)
            ns = RepoMemoryStore.derive_namespace(repo_dir)
            store.upsert(
                namespace=ns,
                memory_type="architectural_decision",
                key="arch.stdlib_only",
                title="Stdlib only architecture constraint",
                content="Never introduce third-party runtime dependencies in this repo.",
                tags=["architecture", "dependencies"],
                protected=True,
                source_doc="docs/adr/001.md",
                revision="rev-1",
            )

            engine = BehaviorTreeEngine.from_yaml(TREE_PATH, executor=LocalDeterministicExecutor())
            state = asyncio.run(
                engine.run(
                    {
                        "user_goal": "Audit architecture dependencies in this repo",
                        "repo_path": str(repo_dir),
                        "depth": "shallow",
                    }
                )
            )
            recalled = state.blackboard.get("repo_memories")
            self.assertIsInstance(recalled, list)
            self.assertEqual(len(recalled), 1)
            self.assertEqual(recalled[0]["key"], "arch.stdlib_only")
            self.assertTrue(any(tr.node_id == "repo_memory_recall" for tr in state.traces))

    def test_cli_memory_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = str(Path(tmp) / "mem")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_main(
                    [
                        "memory",
                        "add",
                        "--namespace",
                        "demo-repo",
                        "--memory-dir",
                        mem_dir,
                        "--type",
                        "system_constraint",
                        "--key",
                        "sys.timeout",
                        "--title",
                        "Router timeout 5s",
                        "--content",
                        "Fallback router must timeout within 5000ms.",
                        "--source-doc",
                        "docs/sla.md",
                        "--revision",
                        "v1",
                        "--protected",
                        "--idempotency-key",
                        "sla:v1:timeout",
                    ]
                )
            self.assertEqual(rc, 0)
            added = json.loads(buf.getvalue())
            self.assertEqual(added["action"], "created")

            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = cli_main(
                    [
                        "memory",
                        "by-source",
                        "--memory-dir",
                        mem_dir,
                        "--source-doc",
                        "docs/sla.md",
                    ]
                )
            self.assertEqual(rc2, 0)
            by_src = json.loads(buf2.getvalue())
            self.assertEqual(by_src["count"], 1)
            self.assertEqual(by_src["memories"][0]["key"], "sys.timeout")


if __name__ == "__main__":
    unittest.main()
