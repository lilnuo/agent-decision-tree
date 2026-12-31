import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adt.engine.tree_engine import BehaviorTreeEngine, infer_signals  # noqa: E402
from adt.executors.base import ExecutorResult  # noqa: E402

TREE_PATH = ROOT / "config" / "tree.yaml"


class _MockFallbackRouterExecutor:
    """Simulates an API executor whose fast tier classifies low-confidence prompts."""

    mode = "mock_api"

    def __init__(self, classified_intent: str = "refactor") -> None:
        self.classified_intent = classified_intent
        self.router_calls: list[dict] = []

    async def execute(self, node_cfg, task_input, tool_facts, blackboard):
        if node_cfg.get("id") == "hybrid_router_fallback":
            self.router_calls.append(dict(node_cfg))
            return ExecutorResult(
                node_id="hybrid_router_fallback",
                status="ok",
                summary=f"classified as {self.classified_intent}",
                data={"intent": self.classified_intent, "needs_code_change": True},
                llm_calls=1,
                tokens_used=85,
            )
        return ExecutorResult(
            node_id=node_cfg.get("id", "node"),
            status="ok",
            summary="mock ok",
            referenced_files=[],
            data={},
            llm_calls=1,
            tokens_used=120,
        )


class TestV05Rc6HybridRouterAndBlind(unittest.TestCase):
    def test_negated_code_change_stays_readonly_analyze(self) -> None:
        sig = infer_signals({"user_goal": "先别改代码，只帮我看看内存泄漏可能出在哪几个文件", "repo_path": "."})
        self.assertEqual(sig["intent"], "audit_arch")
        self.assertFalse(sig["needs_code_change"])
        self.assertEqual(sig["route_confidence"], "high")

    def test_concept_question_without_repo_is_not_hijacked_by_fix_keyword(self) -> None:
        sig = infer_signals(
            {"user_goal": "请用通俗例子解释为什么分布式锁不能靠简单 setnx 修复脑裂问题", "repo_path": None}
        )
        self.assertEqual(sig["intent"], "learn_concept")
        self.assertFalse(sig["needs_code_change"])
        self.assertEqual(sig["route_confidence"], "high")

    def test_low_confidence_invokes_fallback_model_tier_when_llm_available(self) -> None:
        exec_mock = _MockFallbackRouterExecutor(classified_intent="refactor")
        engine = BehaviorTreeEngine.from_yaml(TREE_PATH, executor=exec_mock)
        # Ambiguous phrasing with zero rule keywords
        state = asyncio.run(engine.run({"user_goal": "这块状态机看着太乱了，帮我整一整", "repo_path": str(ROOT)}))
        self.assertEqual(len(exec_mock.router_calls), 1)
        self.assertEqual(exec_mock.router_calls[0]["model_tier"], "fast")
        self.assertEqual(state.route_source, "fallback_llm_router")
        self.assertEqual(state.route_target, "branch_build_fix")

    def test_low_confidence_offline_with_repo_falls_back_to_analyze_not_learn(self) -> None:
        engine = BehaviorTreeEngine.from_yaml(TREE_PATH)
        state = asyncio.run(engine.run({"user_goal": "帮我瞅瞅这个东西靠不靠谱", "repo_path": str(ROOT)}))
        self.assertEqual(state.route_source, "fallback_low_confidence")
        self.assertEqual(state.route_target, "branch_analyze")


if __name__ == "__main__":
    unittest.main()
