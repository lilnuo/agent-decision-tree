"""Async Behavior-Decision-Tree Engine (hybrid router, fast paths, sequence, parallel, fallback, cache, gatekeeper)."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from adt.engine.artifacts import ArtifactManager
from adt.engine.gatekeeper import run_deterministic_gatekeeper
from adt.engine.memory import RepoMemoryStore
from adt.engine.state import NodeTrace, RepoCache, TaskState
from adt.executors.base import ExecutorResult, NodeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.tools.repo_tools import git_head_sha, list_dir, run_tool, working_tree_fingerprint
from adt.utils.expr import eval_condition
from adt.utils.yaml_loader import load_yaml_file


_READONLY_NEGATION_RE = re.compile(
    r"(?:先别|不要|别|不)(?:动|改|修改|写|碰)(?:代码|仓库|文件|源码)?|只看|只帮我看"
    r"|without\s+(?:changing|modifying|editing)|do\s+not\s+(?:modify|change|edit)|read[- ]only",
    re.IGNORECASE,
)
_CONCEPT_EXPLAIN_RE = re.compile(
    r"解释|讲清楚|讲一下|原理|概念|通俗|为什么.{0,12}(?:不能|会|要)|what\s+is\b|how\s+does\b|explain\b",
    re.IGNORECASE,
)
_TRACEBACK_RE = re.compile(
    r"\bTraceback\b|[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)\s*:|\b(?:Error|Exception):\s|报错\s*[:：]|异常堆栈|stack\s*trace",
    re.IGNORECASE,
)
_VALID_INTENTS = {
    "fix_bug",
    "refactor",
    "implement",
    "audit_arch",
    "trace_flow",
    "understand_repo",
    "learn_concept",
    "practice",
    "summarize_notes",
}


def infer_signals(task_input: dict[str, Any]) -> dict[str, Any]:
    """Deterministic <1ms signal extraction with negation guards and explicit confidence tagging."""
    goal = str(task_input.get("user_goal", ""))
    low = goal.lower()
    repo_path = task_input.get("repo_path")
    ctx = dict(task_input)
    ctx.setdefault("goal_lower", low)
    ctx.setdefault("has_repo_path", bool(repo_path))

    readonly_negated = bool(_READONLY_NEGATION_RE.search(goal))
    concept_without_repo = (not ctx["has_repo_path"]) and bool(_CONCEPT_EXPLAIN_RE.search(goal))
    # Explicit read-only audit/evaluation framing (e.g. "审计...的熔断实现") must not be hijacked by noun "实现"
    readonly_audit_framed = bool(
        re.match(r"^\s*(?:审计|评估|梳理|分析|追踪|排查并说明|检查.*护栏|audit\b|evaluate\b|trace\b|analyze\b)", low)
    ) and not any(
        tok in low
        for tok in ("修bug", "修复", "补丁", "重构", "写代码", "改代码", "新增功能", "加个", "补个", "fix ", "refactor", "patch")
    )

    ctx.setdefault(
        "has_traceback",
        bool(_TRACEBACK_RE.search(goal)) and not concept_without_repo,
    )
    ctx.setdefault("has_error_log", "error" in low or "stack" in low or "失败" in goal)
    ctx.setdefault("target_file_count", len(task_input.get("target_files", [])))
    ctx.setdefault("depth", "medium")
    ctx.setdefault("task_complexity", "medium")

    ctx.setdefault("needs_design", any(tok in low for tok in ("设计", "架构", "方案", "refactor")))
    ctx.setdefault(
        "needs_code_change",
        False
        if (readonly_negated or concept_without_repo or readonly_audit_framed)
        else any(
            tok in low
            for tok in (
                "实现",
                "修改",
                "修复",
                "写代码",
                "补丁",
                "补个",
                "加个",
                "抽干净",
                "fix",
                "implement",
                "patch",
                "clean up",
                "refactor",
            )
        ),
    )
    ctx.setdefault("wants_practice", any(tok in low for tok in ("练习", "出题", "测验", "quiz")))
    ctx.setdefault("wants_notes", any(tok in low for tok in ("笔记", "总结", "归档", "notes")))

    if "intent" not in ctx or not ctx["intent"]:
        matched_high_conf = True
        if ctx["has_traceback"]:
            ctx["intent"] = "fix_bug"
        elif concept_without_repo:
            ctx["intent"] = "learn_concept"
        elif readonly_negated:
            ctx["intent"] = "audit_arch" if ctx["has_repo_path"] else "learn_concept"
        elif readonly_audit_framed:
            if any(tok in low for tok in ("追踪", "调用链", "主链路", "流转", "trace")):
                ctx["intent"] = "trace_flow"
            elif any(tok in low for tok in ("审计", "评估", "隐患", "技术债", "检查", "audit", "evaluate")):
                ctx["intent"] = "audit_arch"
            else:
                ctx["intent"] = "understand_repo"
        elif any(tok in low for tok in ("修bug", "修复", "排错", "补丁", "fix", "debug", "bug", "patch", "502", "崩溃", "crash")):
            ctx["intent"] = "fix_bug" if ctx["has_repo_path"] else "learn_concept"
        elif any(tok in low for tok in ("重构", "抽干净", "整理重复", "refactor", "clean up", "dedup")):
            ctx["intent"] = "refactor"
        elif any(tok in low for tok in ("实现", "修改", "改代码", "写代码", "开发", "补个", "加个", "新增", "implement", "add a")):
            ctx["intent"] = "implement"
        elif any(tok in low for tok in ("审计", "隐患", "技术债", "锁竞争", "内存泄漏", "瓶颈", "audit", "bottleneck", "sluggish", "leak")):
            ctx["intent"] = "audit_arch"
        elif any(tok in low for tok in ("调用链", "源码", "精读", "主链路", "流转", "hot path", "walk me through", "trace")):
            ctx["intent"] = "trace_flow"
        elif any(tok in low for tok in ("分析", "项目", "结构", "仓库", "摸清", "repo", "analyze")):
            ctx["intent"] = "understand_repo"
        elif _CONCEPT_EXPLAIN_RE.search(goal) or any(tok in low for tok in ("学习", "教程", "learn", "tutorial")):
            ctx["intent"] = "learn_concept"
        else:
            matched_high_conf = False
            # Low confidence: never hijack a repo-scoped request into textbook learn_concept
            ctx["intent"] = "understand_repo" if ctx["has_repo_path"] else "learn_concept"
        ctx.setdefault("route_confidence", "high" if matched_high_conf else "low")
    else:
        ctx.setdefault("route_confidence", "high")
    return ctx


class BehaviorTreeEngine:
    def __init__(
        self,
        tree_config: dict[str, Any],
        executor: NodeExecutor | None = None,
        repo_cache: RepoCache | None = None,
        memory_dir: str | Path | None = None,
    ) -> None:
        self.config = tree_config
        self.executor: NodeExecutor = executor or LocalDeterministicExecutor()
        self.repo_cache = repo_cache if repo_cache is not None else RepoCache()
        self.memory_dir = Path(memory_dir) if memory_dir is not None else None
        self.settings = tree_config.get("settings", {})

    @classmethod
    def from_yaml(
        cls,
        path: str | Path,
        executor: NodeExecutor | None = None,
        repo_cache: RepoCache | None = None,
        memory_dir: str | Path | None = None,
    ) -> "BehaviorTreeEngine":
        return cls(
            load_yaml_file(path),
            executor=executor,
            repo_cache=repo_cache,
            memory_dir=memory_dir,
        )

    def _route(self, ctx: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
        root = self.config.get("root", {})
        fast_paths = self.config.get("fast_paths", {})
        branches = self.config.get("branches", {})

        for rule in root.get("fast_rules", []):
            if eval_condition(rule.get("match"), ctx):
                target = str(rule["target"])
                if target in fast_paths:
                    node = dict(fast_paths[target])
                    node.setdefault("id", target)
                    return "fast_rule", target, node

        for branch_rule in root.get("branches", []):
            if eval_condition(branch_rule.get("condition"), ctx):
                target = str(branch_rule["target"])
                if target in branches:
                    node = dict(branches[target])
                    node.setdefault("id", target)
                    return "branch_rule", target, node

        # Safe fallback to first declared branch
        first_key = next(iter(branches))
        node = dict(branches[first_key])
        node.setdefault("id", first_key)
        return "fallback_default", first_key, node

    async def _route_async(
        self,
        ctx: dict[str, Any],
        state: TaskState,
    ) -> tuple[str, str, dict[str, Any]]:
        """Hybrid router: <1ms deterministic rules first; falls back to fallback_model_tier when confidence is low."""
        root = self.config.get("root", {})
        if ctx.get("route_confidence") == "low":
            fallback_tier = root.get("fallback_model_tier")
            if fallback_tier and self.executor.mode not in ("local_deterministic", "host_bridge"):
                router_cfg = {
                    "id": "hybrid_router_fallback",
                    "type": "agent",
                    "role": "意图分类路由器",
                    "model_tier": str(fallback_tier),
                    "timeout_ms": 5000,
                    "tools": [],
                }
                router_ctx = dict(ctx)
                router_ctx["router_allowed_intents"] = sorted(_VALID_INTENTS)
                try:
                    res: ExecutorResult = await asyncio.wait_for(
                        self.executor.execute(router_cfg, router_ctx, {}, state.blackboard),
                        timeout=5.0,
                    )
                    state.total_llm_calls += res.llm_calls
                    self._accumulate_tokens(state, res.tokens_used)
                    self._accumulate_cost(state, res.estimated_cost_usd)
                    classified = (res.data or {}).get("intent") if res.status == "ok" else None
                    if isinstance(classified, str) and classified in _VALID_INTENTS:
                        ctx["intent"] = classified
                        if "needs_code_change" in (res.data or {}):
                            ctx["needs_code_change"] = bool(res.data["needs_code_change"])
                        if "needs_design" in (res.data or {}):
                            ctx["needs_design"] = bool(res.data["needs_design"])
                        _, target, node = self._route(ctx)
                        return "fallback_llm_router", target, node
                except (asyncio.TimeoutError, RuntimeError, ValueError, KeyError, TypeError, OSError):
                    pass

            _, target, node = self._route(ctx)
            return "fallback_low_confidence", target, node

        return self._route(ctx)

    def _accumulate_tokens(self, state: TaskState, tokens: int | None) -> None:
        if tokens is None:
            return
        state.total_tokens_used = (state.total_tokens_used or 0) + tokens

    def _accumulate_cost(self, state: TaskState, cost_usd: float | None) -> None:
        if cost_usd is None:
            return
        state.total_estimated_cost_usd = round((state.total_estimated_cost_usd or 0.0) + cost_usd, 8)

    def _get_cached_listing(self, repo_path: str | None, head_sha: str) -> dict[str, Any] | None:
        if not repo_path:
            return None
        enable_cache = bool(self.settings.get("enable_repo_cache", True))
        if enable_cache:
            hit = self.repo_cache.get(str(repo_path), head_sha, "__list_dir__")
            if hit is not None:
                return hit
        listing = list_dir(repo_path, max_depth=8, max_files=300)
        if enable_cache:
            self.repo_cache.set(str(repo_path), head_sha, "__list_dir__", listing)
        return listing

    def _get_wt_fingerprint(self, state: TaskState) -> str:
        cached = state.blackboard.get("__wt_fingerprint__")
        if isinstance(cached, str) and cached:
            return cached
        fp = working_tree_fingerprint(state.repo_path)
        state.blackboard["__wt_fingerprint__"] = fp
        return fp

    def _collect_upstream_priority_files(self, ctx: dict[str, Any], state: TaskState) -> list[str]:
        """Collect explicit next_files + upstream referenced_files so downstream nodes inspect unread core code."""
        priority: list[str] = []
        for rel in ctx.get("next_files") or []:
            if isinstance(rel, str) and rel.strip() and rel.strip() not in priority:
                priority.append(rel.strip())
        # Most recent completed agent outputs first
        for out in reversed(state.agent_outputs):
            if out.get("node_type") != "agent" or out.get("status") == "handoff_required":
                continue
            for rel in out.get("referenced_files") or []:
                if isinstance(rel, str) and rel.strip() and rel.strip() not in priority:
                    priority.append(rel.strip())
        return priority

    def _record_read_files(self, state: TaskState, res_tool: Any) -> None:
        if not isinstance(res_tool, dict):
            return
        seen: list[str] = state.blackboard.setdefault("__read_files__", [])
        ranges: dict[str, int] = state.blackboard.setdefault("__read_line_ranges__", {})

        def _track(item: dict[str, Any]) -> None:
            if not (item.get("exists") and not item.get("blocked")):
                return
            rel = item.get("path")
            if not (isinstance(rel, str) and rel):
                return
            if rel not in seen:
                seen.append(rel)
            shown = str(item.get("lines_shown", ""))
            total = int(item.get("total_lines") or 0)
            if "-" in shown:
                try:
                    end_ln = int(shown.split("-", 1)[1])
                    if total and end_ln < total:
                        ranges[rel] = max(ranges.get(rel, 0), end_ln)
                    else:
                        ranges.pop(rel, None)
                except ValueError:
                    pass

        if isinstance(res_tool.get("files"), list):
            for item in res_tool["files"]:
                if isinstance(item, dict):
                    _track(item)
        else:
            _track(res_tool)

    def _emit_checkpoint(self, on_checkpoint: Callable[[TaskState], None] | None, state: TaskState) -> None:
        if on_checkpoint is None:
            return
        try:
            on_checkpoint(state)
        except Exception:  # noqa: BLE001 - checkpoint callback must not break tree execution
            # Never mask primary execution error with checkpoint callback errors
            pass

    async def _run_tool_only(
        self,
        node_cfg: dict[str, Any],
        ctx: dict[str, Any],
        state: TaskState,
        artifact_mgr: ArtifactManager,
        on_checkpoint: Callable[[TaskState], None] | None = None,
    ) -> bool:
        t0 = time.perf_counter()
        node_id = str(node_cfg.get("id", "tool_node"))
        repo_path = ctx.get("repo_path")
        head_sha = str(state.blackboard.get("git_head_sha", "norepo"))
        enable_cache = bool(self.settings.get("enable_repo_cache", True))
        timeout_s = float(node_cfg.get("timeout_ms", self.settings.get("default_timeout_ms", 30000))) / 1000.0

        if enable_cache and repo_path:
            cached = self.repo_cache.get(str(repo_path), head_sha, f"tool:{node_id}")
            if cached is not None:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.cache_hits += 1
                state.route_path.append(f"{node_id}(cached)")
                state.blackboard[node_id] = cached["tool_results"]
                state.agent_outputs.append(dict(cached["output_record"]))
                state.traces.append(
                    NodeTrace(
                        node_id=node_id,
                        node_type="tool_only",
                        status="ok",
                        latency_ms=elapsed_ms,
                        llm_calls=0,
                        tokens_used=None,
                        cache_hit=True,
                        detail=f"repo_cache hit ({head_sha})",
                    )
                )
                return True

        tool_results: dict[str, Any] = {}
        referenced: list[str] = []
        base_params = dict(ctx.get("tool_params") or {})
        base_params["cached_listing"] = state.blackboard.get("__cached_listing__")

        state.blackboard["__in_flight_node__"] = node_id
        try:
            for tool_name in node_cfg.get("tools", []):
                res = await asyncio.wait_for(
                    asyncio.to_thread(run_tool, tool_name, repo_path, base_params),
                    timeout=timeout_s,
                )
                res, arts = artifact_mgr.offload_tool_result(node_id, tool_name, res)
                if arts:
                    state.artifacts.extend(arts)
                tool_results[tool_name] = res
                if isinstance(res, dict):
                    for key in ("manifests", "entrypoints"):
                        if isinstance(res.get(key), list):
                            referenced.extend(res[key][:5])
        except asyncio.TimeoutError:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.blackboard.pop("__in_flight_node__", None)
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type="tool_only",
                    status="failed",
                    latency_ms=elapsed_ms,
                    detail=f"Tool timeout after {timeout_s}s",
                )
            )
            self._emit_checkpoint(on_checkpoint, state)
            return False
        finally:
            state.blackboard.pop("__in_flight_node__", None)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        output_record = {
            "node_id": node_id,
            "node_type": "tool_only",
            "summary": f"[{node_cfg.get('role', node_id)}] 确定性工具扫描完成 ({', '.join(tool_results.keys())})",
            "referenced_files": list(dict.fromkeys(referenced)),
            "data": tool_results,
        }
        state.route_path.append(node_id)
        state.blackboard[node_id] = tool_results
        state.agent_outputs.append(output_record)
        if enable_cache and repo_path:
            self.repo_cache.set(
                str(repo_path),
                head_sha,
                f"tool:{node_id}",
                {"tool_results": tool_results, "output_record": output_record},
            )
        state.traces.append(
            NodeTrace(
                node_id=node_id,
                node_type="tool_only",
                status="ok",
                latency_ms=elapsed_ms,
                llm_calls=0,
                tokens_used=None,
            )
        )
        self._emit_checkpoint(on_checkpoint, state)
        return True

    async def _run_agent_node(
        self,
        node_cfg: dict[str, Any],
        ctx: dict[str, Any],
        state: TaskState,
        artifact_mgr: ArtifactManager,
        on_checkpoint: Callable[[TaskState], None] | None = None,
    ) -> bool:
        t0 = time.perf_counter()
        node_id = str(node_cfg.get("id", "agent_node"))
        repo_path = ctx.get("repo_path")
        enable_cache = bool(self.settings.get("enable_repo_cache", True)) and bool(node_cfg.get("use_cache", False))
        head_sha = str(state.blackboard.get("git_head_sha", "norepo"))
        timeout_ms = ctx.get("timeout_ms") or node_cfg.get("timeout_ms", self.settings.get("default_timeout_ms", 30000))
        timeout_s = float(timeout_ms) / 1000.0

        # Targeted gatekeeper retry reuse: replay already-valid upstream nodes without wasting LLM tokens
        preserved_map = state.blackboard.get("__retry_preserved_nodes__")
        if isinstance(preserved_map, dict) and node_id in preserved_map:
            reused_out = dict(preserved_map[node_id])
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.cache_hits += 1
            state.route_path.append(f"{node_id}(retry_reused)")
            state.blackboard[node_id] = reused_out
            state.agent_outputs.append(reused_out)
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type="agent",
                    status="ok",
                    latency_ms=elapsed_ms,
                    llm_calls=0,
                    tokens_used=None,
                    cache_hit=True,
                    detail="reused valid upstream node on targeted gatekeeper retry",
                )
            )
            return True

        if enable_cache and repo_path:
            cached = self.repo_cache.get(str(repo_path), head_sha, node_id)
            if cached is not None:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.cache_hits += 1
                state.route_path.append(f"{node_id}(cached)")
                state.blackboard[node_id] = cached
                state.agent_outputs.append(dict(cached))
                state.traces.append(
                    NodeTrace(
                        node_id=node_id,
                        node_type="agent",
                        status="ok",
                        latency_ms=elapsed_ms,
                        llm_calls=0,
                        tokens_used=None,
                        cache_hit=True,
                        detail=f"repo_cache hit ({head_sha})",
                    )
                )
                return True

        tool_facts: dict[str, Any] = {}
        node_artifacts: list[dict[str, Any]] = []
        # If the host bridge already has a completed response for this node during resume, skip redundant disk scans
        has_presupplied = callable(getattr(self.executor, "has_response", None)) and bool(
            self.executor.has_response(node_id)
        )
        state.blackboard["__in_flight_node__"] = node_id
        base_tier = str(node_cfg.get("model_tier", "strong"))
        effective_tier = base_tier
        escalated_from: str | None = None
        escalate_tier_raw = node_cfg.get("escalate_to_tier")
        escalate_tier = str(escalate_tier_raw).strip() if escalate_tier_raw else ""

        try:
            if not has_presupplied:
                tool_params = dict(ctx.get("tool_params") or {})
                tool_params["cached_listing"] = state.blackboard.get("__cached_listing__")
                tool_params["include_full_diff"] = artifact_mgr.artifacts_dir is not None
                tool_params["include_full_output"] = artifact_mgr.artifacts_dir is not None
                if ctx.get("user_goal") and "user_goal" not in tool_params:
                    tool_params["user_goal"] = ctx["user_goal"]
                line_ranges = state.blackboard.get("__read_line_ranges__")
                if isinstance(line_ranges, dict) and line_ranges and "read_line_ranges" not in tool_params:
                    tool_params["read_line_ranges"] = dict(line_ranges)
                if ctx.get("code_changed"):
                    tool_params.setdefault("code_changed", True)
                if ctx.get("enable_test_runner"):
                    tool_params.setdefault("enable_test_runner", True)
                if ctx.get("test_cmd"):
                    tool_params.setdefault("test_cmd", ctx["test_cmd"])
                if ctx.get("target_files") and "path" not in tool_params:
                    tool_params["path"] = ctx["target_files"][0]
                if ctx.get("next_query") and "query" not in tool_params:
                    tool_params["query"] = ctx["next_query"]
                elif ctx.get("search_query") and "query" not in tool_params:
                    tool_params["query"] = ctx["search_query"]

                # Automatically propagate discovered code entrypoints from upstream dep_scanner into downstream tools
                dep_bb = state.blackboard.get("dep_scanner")
                if isinstance(dep_bb, dict) and "candidate_paths" not in tool_params:
                    ep_info = dep_bb.get("detect_entrypoints")
                    if isinstance(ep_info, dict):
                        candidates = ep_info.get("code_entrypoints") or ep_info.get("entrypoints") or []
                        if candidates:
                            tool_params["candidate_paths"] = list(candidates)

                # Propagate upstream referenced_files & explicit next_files and avoid re-reading identical headers
                already_read = list(state.blackboard.get("__read_files__") or [])
                explicit_next = [
                    rel.strip()
                    for rel in (ctx.get("next_files") or [])
                    if isinstance(rel, str) and rel.strip()
                ]
                if explicit_next and "explicit_paths" not in tool_params:
                    tool_params["explicit_paths"] = explicit_next
                priority_paths = self._collect_upstream_priority_files(ctx, state)
                if priority_paths and "priority_paths" not in tool_params:
                    tool_params["priority_paths"] = priority_paths
                if already_read and "exclude_paths" not in tool_params:
                    tool_params["exclude_paths"] = already_read

                for tool_name in node_cfg.get("tools", []):
                    if (
                        tool_name == "run_tests"
                        and not ctx.get("force_retest")
                        and (tool_params.get("enable_test_runner") or tool_params.get("code_changed") or tool_params.get("test_cmd"))
                    ):
                        cached_tests = state.blackboard.get("__cached_run_tests__")
                        if isinstance(cached_tests, dict) and isinstance(cached_tests.get("result"), dict):
                            cur_fp = await asyncio.to_thread(self._get_wt_fingerprint, state)
                            if (
                                cached_tests.get("fingerprint") == cur_fp
                                and cached_tests.get("test_cmd") == tool_params.get("test_cmd")
                                and cached_tests["result"].get("executed") is True
                            ):
                                reused = dict(cached_tests["result"])
                                reused["reused_from_cache"] = True
                                state.cache_hits += 1
                                tool_facts[tool_name] = reused
                                state.blackboard["latest_run_tests"] = reused
                                continue

                    res_tool = await asyncio.wait_for(
                        asyncio.to_thread(run_tool, tool_name, repo_path, tool_params),
                        timeout=timeout_s,
                    )
                    res_tool, arts = artifact_mgr.offload_tool_result(node_id, tool_name, res_tool)
                    if arts:
                        node_artifacts.extend(arts)
                        state.artifacts.extend(arts)
                    tool_facts[tool_name] = res_tool
                    if tool_name == "read_file":
                        self._record_read_files(state, res_tool)
                    elif tool_name == "run_tests" and isinstance(res_tool, dict):
                        state.blackboard["latest_run_tests"] = res_tool
                        if res_tool.get("executed") is True:
                            cur_fp = await asyncio.to_thread(self._get_wt_fingerprint, state)
                            state.blackboard["__cached_run_tests__"] = {
                                "fingerprint": cur_fp,
                                "test_cmd": tool_params.get("test_cmd"),
                                "result": res_tool,
                            }
                    elif tool_name == "git_diff" and isinstance(res_tool, dict):
                        state.blackboard["latest_git_diff"] = res_tool

            result: ExecutorResult = await asyncio.wait_for(
                self.executor.execute(node_cfg, ctx, tool_facts, state.blackboard),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            result = ExecutorResult(
                node_id=node_id,
                status="failed",
                error=f"Timeout after {timeout_s}s",
                llm_calls=0,
                tokens_used=None,
            )
        finally:
            state.blackboard.pop("__in_flight_node__", None)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        state.total_llm_calls += result.llm_calls
        self._accumulate_tokens(state, result.tokens_used)
        self._accumulate_cost(state, result.estimated_cost_usd)

        # Optional runtime dynamic model escalation (e.g. fast -> strong on uncertainty/failure)
        if escalate_tier and escalate_tier != base_tier and result.status != "handoff_required":
            r_data = result.data if isinstance(result.data, dict) else {}
            raw_conf = r_data.get("confidence")
            conf_val = float(raw_conf) if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool) else 1.0
            esc_ctx = dict(ctx)
            esc_ctx.update(
                {
                    "status": result.status,
                    "confidence": conf_val,
                    "has_data": bool(r_data),
                    "needs_escalation": bool(r_data.get("needs_escalation", False)),
                    "summary_len": len(result.summary or ""),
                }
            )
            esc_expr = str(
                node_cfg.get("escalate_when")
                or "status == 'failed' or not has_data or confidence < 0.75 or needs_escalation"
            )
            if eval_condition(esc_expr, esc_ctx):
                # Preserve attempt-1 trace & spend before executing escalated attempt
                state.traces.append(
                    NodeTrace(
                        node_id=node_id,
                        node_type="agent",
                        status="fallback_recovered" if result.status == "failed" else "ok",
                        latency_ms=elapsed_ms,
                        llm_calls=result.llm_calls,
                        tokens_used=result.tokens_used,
                        prompt_tokens=result.prompt_tokens,
                        cached_tokens=result.cached_tokens,
                        completion_tokens=result.completion_tokens,
                        provider_id=result.provider_id,
                        model_tier=base_tier,
                        estimated_cost_usd=result.estimated_cost_usd,
                        gateway_trace=result.gateway_trace,
                        detail=f"escalated:{base_tier}->{escalate_tier}",
                    )
                )
                esc_cfg = dict(node_cfg)
                esc_cfg["model_tier"] = escalate_tier
                esc_cfg.pop("escalate_to_tier", None)
                esc_cfg.pop("escalate_when", None)
                t_esc = time.perf_counter()
                state.blackboard["__in_flight_node__"] = node_id
                state.blackboard["__escalation_draft__"] = {
                    "from_tier": base_tier,
                    "status": result.status,
                    "confidence": conf_val,
                    "error": result.error,
                    "summary": (result.summary or "")[:240],
                    "data": r_data,
                }
                try:
                    result = await asyncio.wait_for(
                        self.executor.execute(esc_cfg, ctx, tool_facts, state.blackboard),
                        timeout=timeout_s,
                    )
                except asyncio.TimeoutError:
                    result = ExecutorResult(
                        node_id=node_id,
                        status="failed",
                        error=f"Escalated timeout after {timeout_s}s",
                        llm_calls=0,
                        tokens_used=None,
                    )
                finally:
                    state.blackboard.pop("__in_flight_node__", None)
                    state.blackboard.pop("__escalation_draft__", None)
                elapsed_ms = round((time.perf_counter() - t_esc) * 1000.0, 3)
                state.total_llm_calls += result.llm_calls
                self._accumulate_tokens(state, result.tokens_used)
                self._accumulate_cost(state, result.estimated_cost_usd)
                effective_tier = escalate_tier
                escalated_from = base_tier

        if result.status in ("ok", "handoff_required"):
            is_handoff = result.status == "handoff_required"
            handoff_packet = result.data.get("handoff_packet") if is_handoff and isinstance(result.data, dict) else None
            # Keep pending_handoff as single source of truth; avoid 3x duplication across blackboard/agent_outputs/pending_handoff
            stored_data: dict[str, Any]
            if is_handoff and handoff_packet is not None:
                stored_data = {
                    "handoff_pending": True,
                    "node_id": node_id,
                    "artifact_paths": [a["path"] for a in node_artifacts],
                }
            else:
                stored_data = result.data

            output_record = {
                "node_id": node_id,
                "node_type": "agent",
                "status": result.status,
                "summary": result.summary,
                "referenced_files": result.referenced_files,
                "data": stored_data,
            }
            if result.provider_id is not None:
                output_record["provider_id"] = result.provider_id
            route_label = (
                f"{node_id}(escalated:{escalated_from}->{effective_tier})"
                if escalated_from is not None
                else node_id
            )
            state.route_path.append(route_label)
            state.blackboard[node_id] = output_record
            state.agent_outputs.append(output_record)
            if enable_cache and repo_path and result.status == "ok":
                self.repo_cache.set(str(repo_path), head_sha, node_id, output_record)
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type="agent",
                    status=result.status,
                    latency_ms=elapsed_ms,
                    llm_calls=result.llm_calls,
                    tokens_used=result.tokens_used,
                    prompt_tokens=result.prompt_tokens,
                    cached_tokens=result.cached_tokens,
                    completion_tokens=result.completion_tokens,
                    provider_id=result.provider_id,
                    model_tier=effective_tier,
                    estimated_cost_usd=result.estimated_cost_usd,
                    gateway_trace=result.gateway_trace,
                    detail=f"escalated_from:{escalated_from}" if escalated_from is not None else "",
                )
            )
            if is_handoff and getattr(self.executor, "step_mode", False):
                if state.paused_at_node is None:
                    state.paused_at_node = node_id
                    state.pending_handoff = handoff_packet
            self._emit_checkpoint(on_checkpoint, state)
            return True

        state.traces.append(
            NodeTrace(
                node_id=node_id,
                node_type="agent",
                status="failed",
                latency_ms=elapsed_ms,
                llm_calls=result.llm_calls,
                tokens_used=result.tokens_used,
                prompt_tokens=result.prompt_tokens,
                cached_tokens=result.cached_tokens,
                completion_tokens=result.completion_tokens,
                provider_id=result.provider_id,
                model_tier=effective_tier,
                estimated_cost_usd=result.estimated_cost_usd,
                gateway_trace=result.gateway_trace,
                detail=(
                    f"escalated_from:{escalated_from}; {result.error or 'failed'}"
                    if escalated_from is not None
                    else (result.error or "failed")
                ),
            )
        )
        self._emit_checkpoint(on_checkpoint, state)
        return False

    async def _run_node(
        self,
        node_cfg: dict[str, Any],
        ctx: dict[str, Any],
        state: TaskState,
        artifact_mgr: ArtifactManager,
        on_checkpoint: Callable[[TaskState], None] | None = None,
    ) -> bool:
        node_id = str(node_cfg.get("id", "unnamed"))
        node_type = str(node_cfg.get("type", "agent"))
        condition = node_cfg.get("condition")
        if condition and not eval_condition(condition, ctx):
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type=node_type,
                    status="skipped",
                    latency_ms=0.0,
                    detail=f"condition false: {condition}",
                )
            )
            return True

        if node_type == "tool_only":
            return await self._run_tool_only(node_cfg, ctx, state, artifact_mgr, on_checkpoint)
        if node_type == "agent":
            return await self._run_agent_node(node_cfg, ctx, state, artifact_mgr, on_checkpoint)

        if node_type == "sequence":
            for child in node_cfg.get("children", []):
                ok = await self._run_node(child, ctx, state, artifact_mgr, on_checkpoint)
                if not ok:
                    return False
                if state.paused_at_node is not None:
                    return True
            return True

        if node_type == "parallel":
            t0 = time.perf_counter()
            children = node_cfg.get("children", [])
            results = await asyncio.gather(
                *(self._run_node(child, ctx, state, artifact_mgr, on_checkpoint) for child in children)
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            ok = all(results)
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type="parallel",
                    status="ok" if ok else "failed",
                    latency_ms=elapsed_ms,
                    detail=f"children={len(children)}",
                )
            )
            return ok

        if node_type == "fallback":
            t0 = time.perf_counter()
            children = node_cfg.get("children", [])
            for idx, child in enumerate(children):
                ok = await self._run_node(child, ctx, state, artifact_mgr, on_checkpoint)
                if ok:
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                    state.traces.append(
                        NodeTrace(
                            node_id=node_id,
                            node_type="fallback",
                            status="ok" if idx == 0 else "fallback_recovered",
                            latency_ms=elapsed_ms,
                            detail=f"selected_child_index={idx}",
                        )
                    )
                    return True
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.traces.append(
                NodeTrace(
                    node_id=node_id,
                    node_type="fallback",
                    status="failed",
                    latency_ms=elapsed_ms,
                    detail="all fallback children failed",
                )
            )
            return False

        raise ValueError(f"Unsupported node type: {node_type}")

    async def run(
        self,
        task_input: dict[str, Any],
        *,
        artifacts_dir: str | Path | None = None,
        initial_blackboard: dict[str, Any] | None = None,
        on_checkpoint: Callable[[TaskState], None] | None = None,
    ) -> TaskState:
        t_start = time.perf_counter()
        ctx = infer_signals(task_input)
        artifact_mgr = ArtifactManager(artifacts_dir)
        state = TaskState(
            task_id=str(ctx.get("task_id", f"task-{int(time.time())}")),
            tree_version=str(self.config.get("version", "0.0.0")),
            executor_mode=self.executor.mode,
            user_goal=str(ctx.get("user_goal", "")),
            repo_path=ctx.get("repo_path"),
        )
        if initial_blackboard:
            for k, v in initial_blackboard.items():
                state.blackboard[k] = v

        head_sha = git_head_sha(state.repo_path)
        state.blackboard["git_head_sha"] = head_sha

        # Memory-first durable recall: inject matching repo memories anchored to git_head_sha
        mem_dir_cfg = ctx.get("memory_dir") or self.memory_dir
        if mem_dir_cfg is None and state.repo_path:
            candidate_mem_dir = Path(state.repo_path) / ".adt" / "memory"
            if candidate_mem_dir.is_dir():
                mem_dir_cfg = candidate_mem_dir
        if mem_dir_cfg is not None:
            mem_dir_path = Path(mem_dir_cfg)
            if mem_dir_path.is_dir():
                t_mem = time.perf_counter()
                mem_store = RepoMemoryStore(mem_dir_path)
                mem_ns = str(
                    ctx.get("memory_namespace") or RepoMemoryStore.derive_namespace(state.repo_path)
                )
                recalled = mem_store.recall(
                    state.user_goal,
                    namespace=mem_ns,
                    current_revision=head_sha,
                    limit=int(ctx.get("memory_limit", 5)),
                    include_stale=bool(ctx.get("memory_include_stale", True)),
                )
                if recalled:
                    state.blackboard["repo_memories"] = recalled
                    state.traces.append(
                        NodeTrace(
                            node_id="repo_memory_recall",
                            node_type="memory",
                            status="ok",
                            latency_ms=round((time.perf_counter() - t_mem) * 1000.0, 3),
                            detail=f"recalled={len(recalled)} namespace={mem_ns}",
                        )
                    )
        if ctx.get("code_changed"):
            state.blackboard["code_changed"] = True
        if ctx.get("enforce_git_diff_tests"):
            state.blackboard["enforce_git_diff_tests"] = True
        if ctx.get("test_cmd"):
            state.blackboard["test_cmd"] = ctx["test_cmd"]
        if state.repo_path:
            state.blackboard["__cached_listing__"] = await asyncio.to_thread(
                self._get_cached_listing, state.repo_path, head_sha
            )

        t_route = time.perf_counter()
        route_source, route_target, entry_node = await self._route_async(ctx, state)
        route_ms = round((time.perf_counter() - t_route) * 1000.0, 3)
        state.route_source = route_source
        state.route_target = route_target
        state.traces.append(
            NodeTrace(
                node_id="hybrid_router",
                node_type="router",
                status="ok",
                latency_ms=route_ms,
                detail=f"{route_source} -> {route_target} (confidence={ctx.get('route_confidence')}, intent={ctx.get('intent')})",
            )
        )

        max_retries = int(self.settings.get("max_retries_per_node", 2))
        checks = list(self.config.get("gatekeeper", {}).get("deterministic_checks", []))

        try:
            for attempt in range(max_retries + 1):
                trace_start_idx = len(state.traces)
                await self._run_node(entry_node, ctx, state, artifact_mgr, on_checkpoint)
                if state.paused_at_node is not None:
                    state.gatekeeper_passed = None
                    break

                # Before running gatekeeper, restore fingerprint-verified test result if working tree is unchanged
                if (
                    not ctx.get("force_retest")
                    and "tests_pass_if_code_changed" in checks
                    and not isinstance(state.blackboard.get("latest_run_tests"), dict)
                ):
                    cached_tests = state.blackboard.get("__cached_run_tests__")
                    if isinstance(cached_tests, dict) and isinstance(cached_tests.get("result"), dict):
                        cur_fp = await asyncio.to_thread(self._get_wt_fingerprint, state)
                        if (
                            cached_tests.get("fingerprint") == cur_fp
                            and cached_tests.get("test_cmd") == ctx.get("test_cmd")
                            and cached_tests["result"].get("executed") is True
                        ):
                            reused = dict(cached_tests["result"])
                            reused["reused_from_cache"] = True
                            state.cache_hits += 1
                            state.blackboard["latest_run_tests"] = reused

                t_gk = time.perf_counter()
                passed, issues, valid_rate = await asyncio.to_thread(
                    run_deterministic_gatekeeper, state, checks
                )
                gk_ms = round((time.perf_counter() - t_gk) * 1000.0, 3)
                state.gatekeeper_passed = passed
                state.gatekeeper_issues = issues
                state.blackboard["referenced_files_valid_rate"] = valid_rate
                state.traces.append(
                    NodeTrace(
                        node_id="final_gatekeeper",
                        node_type="gatekeeper",
                        status="ok" if passed else "failed",
                        latency_ms=gk_ms,
                        cache_hit=bool(
                            isinstance(state.blackboard.get("latest_run_tests"), dict)
                            and state.blackboard["latest_run_tests"].get("reused_from_cache")
                        ),
                        detail="passed" if passed else "; ".join(issues[:3]),
                    )
                )

                # Feed gatekeeper quality outcome back into GatewayRouter telemetry/quality breaker (if present)
                gw_router = getattr(self.executor, "gateway_router", None)
                if gw_router is not None and callable(getattr(gw_router, "record_quality_feedback", None)):
                    used_providers = {
                        tr.provider_id
                        for tr in state.traces[trace_start_idx:]
                        if tr.provider_id is not None and tr.status == "ok"
                    }
                    for pid in used_providers:
                        gw_router.record_quality_feedback(pid, gatekeeper_passed=passed)

                if passed:
                    break
                if attempt < max_retries:
                    state.retries += 1
                    state.blackboard["gatekeeper_feedback"] = issues
                    self.repo_cache.invalidate_agent_nodes(state.repo_path, head_sha)
                    # Targeted retry (`retry_previous_node_with_feedback`): preserve already-valid upstream nodes
                    # when gatekeeper failure can be attributed to specific offending node(s), avoiding full-tree re-runs!
                    missing_paths = {
                        m.group(1)
                        for msg in issues
                        for m in [re.search(r"referenced_files_exist: missing path '([^']+)'", msg)]
                        if m
                    }
                    preserved: dict[str, dict[str, Any]] = {}
                    agent_outs = [o for o in state.agent_outputs if isinstance(o, dict) and o.get("node_type") == "agent"]
                    if missing_paths and len(agent_outs) > 1 and all(
                        msg.startswith("referenced_files_exist:") for msg in issues
                    ):
                        offending_ids = {
                            str(o.get("node_id"))
                            for o in agent_outs
                            if any(p in missing_paths for p in (o.get("referenced_files") or []))
                        }
                        if offending_ids and len(offending_ids) < len(agent_outs):
                            for o in agent_outs:
                                nid = str(o.get("node_id"))
                                if nid not in offending_ids:
                                    preserved[nid] = dict(o)
                    if preserved:
                        state.blackboard["__retry_preserved_nodes__"] = preserved
                    else:
                        state.blackboard.pop("__retry_preserved_nodes__", None)
                    state.agent_outputs.clear()
        except BaseException as exc:
            in_flight = state.blackboard.pop("__in_flight_node__", None)
            state.error = f"{type(exc).__name__}: {exc}"
            if in_flight:
                state.traces.append(
                    NodeTrace(
                        node_id=str(in_flight),
                        node_type="agent",
                        status="interrupted",
                        latency_ms=0.0,
                        detail=state.error,
                    )
                )
            state.total_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
            self._emit_checkpoint(on_checkpoint, state)
            raise

        state.total_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
        self._emit_checkpoint(on_checkpoint, state)
        return state
