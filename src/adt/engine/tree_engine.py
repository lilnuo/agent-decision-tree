"""Async Behavior-Decision-Tree Engine (hybrid router, fast paths, sequence, parallel, fallback, cache, gatekeeper)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from adt.engine.gatekeeper import run_deterministic_gatekeeper
from adt.engine.state import NodeTrace, RepoCache, TaskState
from adt.executors.base import ExecutorResult, NodeExecutor
from adt.executors.local_deterministic import LocalDeterministicExecutor
from adt.tools.repo_tools import git_head_sha, list_dir, run_tool
from adt.utils.expr import eval_condition
from adt.utils.yaml_loader import load_yaml_file


def infer_signals(task_input: dict[str, Any]) -> dict[str, Any]:
    """Deterministic <1ms signal extraction so simple routing requires 0 LLM calls."""
    goal = str(task_input.get("user_goal", ""))
    low = goal.lower()
    repo_path = task_input.get("repo_path")
    ctx = dict(task_input)
    ctx.setdefault("has_repo_path", bool(repo_path))
    ctx.setdefault(
        "has_traceback",
        any(tok in goal for tok in ("Traceback", "Error:", "Exception", "报错", "异常")),
    )
    ctx.setdefault("has_error_log", "error" in low or "stack" in low or "失败" in goal)
    ctx.setdefault("target_file_count", len(task_input.get("target_files", [])))
    ctx.setdefault("depth", "medium")
    ctx.setdefault("task_complexity", "medium")
    ctx.setdefault("needs_design", any(tok in goal for tok in ("设计", "架构", "方案", "refactor")))
    ctx.setdefault("needs_code_change", any(tok in goal for tok in ("实现", "修改", "修复", "写代码", "fix", "implement")))
    ctx.setdefault("wants_practice", any(tok in goal for tok in ("练习", "出题", "测验", "quiz")))
    ctx.setdefault("wants_notes", any(tok in goal for tok in ("笔记", "总结", "归档", "notes")))

    if "intent" not in ctx or not ctx["intent"]:
        if ctx["has_traceback"] or any(tok in low for tok in ("修bug", "修复", "排错", "fix", "debug", "bug")):
            ctx["intent"] = "fix_bug"
        elif any(tok in low for tok in ("重构", "refactor")):
            ctx["intent"] = "refactor"
        elif any(tok in low for tok in ("实现", "修改", "改代码", "写代码", "开发", "implement")):
            ctx["intent"] = "implement"
        elif any(tok in low for tok in ("审计", "隐患", "技术债", "audit")):
            ctx["intent"] = "audit_arch"
        elif any(tok in low for tok in ("调用链", "源码", "精读", "trace")):
            ctx["intent"] = "trace_flow"
        elif any(tok in low for tok in ("分析", "项目", "结构", "仓库", "repo", "analyze")):
            ctx["intent"] = "understand_repo"
        else:
            ctx["intent"] = "learn_concept"
    return ctx


class BehaviorTreeEngine:
    def __init__(
        self,
        tree_config: dict[str, Any],
        executor: NodeExecutor | None = None,
        repo_cache: RepoCache | None = None,
    ) -> None:
        self.config = tree_config
        self.executor: NodeExecutor = executor or LocalDeterministicExecutor()
        self.repo_cache = repo_cache if repo_cache is not None else RepoCache()
        self.settings = tree_config.get("settings", {})

    @classmethod
    def from_yaml(
        cls,
        path: str | Path,
        executor: NodeExecutor | None = None,
        repo_cache: RepoCache | None = None,
    ) -> "BehaviorTreeEngine":
        return cls(load_yaml_file(path), executor=executor, repo_cache=repo_cache)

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

    async def _run_tool_only(self, node_cfg: dict[str, Any], ctx: dict[str, Any], state: TaskState) -> bool:
        t0 = time.perf_counter()
        node_id = str(node_cfg.get("id", "tool_node"))
        repo_path = ctx.get("repo_path")
        head_sha = str(state.blackboard.get("git_head_sha", "norepo"))
        enable_cache = bool(self.settings.get("enable_repo_cache", True))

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

        for tool_name in node_cfg.get("tools", []):
            res = await asyncio.to_thread(run_tool, tool_name, repo_path, base_params)
            tool_results[tool_name] = res
            if isinstance(res, dict):
                for key in ("manifests", "entrypoints"):
                    if isinstance(res.get(key), list):
                        referenced.extend(res[key][:5])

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
        return True

    async def _run_agent_node(self, node_cfg: dict[str, Any], ctx: dict[str, Any], state: TaskState) -> bool:
        t0 = time.perf_counter()
        node_id = str(node_cfg.get("id", "agent_node"))
        repo_path = ctx.get("repo_path")
        enable_cache = bool(self.settings.get("enable_repo_cache", True)) and bool(node_cfg.get("use_cache", False))
        head_sha = str(state.blackboard.get("git_head_sha", "norepo"))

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
        # If the host bridge already has a completed response for this node during resume, skip redundant disk scans
        has_presupplied = callable(getattr(self.executor, "has_response", None)) and bool(
            self.executor.has_response(node_id)
        )
        if not has_presupplied:
            tool_params = dict(ctx.get("tool_params") or {})
            tool_params["cached_listing"] = state.blackboard.get("__cached_listing__")
            if ctx.get("code_changed"):
                tool_params.setdefault("code_changed", True)
            if ctx.get("enable_test_runner"):
                tool_params.setdefault("enable_test_runner", True)
            if ctx.get("test_cmd"):
                tool_params.setdefault("test_cmd", ctx["test_cmd"])
            if ctx.get("target_files") and "path" not in tool_params:
                tool_params["path"] = ctx["target_files"][0]
            if ctx.get("search_query") and "query" not in tool_params:
                tool_params["query"] = ctx["search_query"]

            # Automatically propagate discovered code entrypoints from upstream dep_scanner into downstream tools
            dep_bb = state.blackboard.get("dep_scanner")
            if isinstance(dep_bb, dict) and "candidate_paths" not in tool_params:
                ep_info = dep_bb.get("detect_entrypoints")
                if isinstance(ep_info, dict):
                    candidates = ep_info.get("code_entrypoints") or ep_info.get("entrypoints") or []
                    if candidates:
                        tool_params["candidate_paths"] = list(candidates)

            for tool_name in node_cfg.get("tools", []):
                res_tool = await asyncio.to_thread(run_tool, tool_name, repo_path, tool_params)
                tool_facts[tool_name] = res_tool
                if tool_name == "run_tests" and isinstance(res_tool, dict):
                    state.blackboard["latest_run_tests"] = res_tool
                elif tool_name == "git_diff" and isinstance(res_tool, dict):
                    state.blackboard["latest_git_diff"] = res_tool

        timeout_s = float(node_cfg.get("timeout_ms", self.settings.get("default_timeout_ms", 30000))) / 1000.0
        try:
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

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        state.total_llm_calls += result.llm_calls
        self._accumulate_tokens(state, result.tokens_used)
        self._accumulate_cost(state, result.estimated_cost_usd)

        if result.status in ("ok", "handoff_required"):
            output_record = {
                "node_id": node_id,
                "node_type": "agent",
                "status": result.status,
                "summary": result.summary,
                "referenced_files": result.referenced_files,
                "data": result.data,
            }
            if result.provider_id is not None:
                output_record["provider_id"] = result.provider_id
            state.route_path.append(node_id)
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
                    estimated_cost_usd=result.estimated_cost_usd,
                    gateway_trace=result.gateway_trace,
                )
            )
            if result.status == "handoff_required" and getattr(self.executor, "step_mode", False):
                if state.paused_at_node is None:
                    state.paused_at_node = node_id
                    state.pending_handoff = result.data.get("handoff_packet")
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
                estimated_cost_usd=result.estimated_cost_usd,
                gateway_trace=result.gateway_trace,
                detail=result.error or "failed",
            )
        )
        return False

    async def _run_node(self, node_cfg: dict[str, Any], ctx: dict[str, Any], state: TaskState) -> bool:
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
            return await self._run_tool_only(node_cfg, ctx, state)
        if node_type == "agent":
            return await self._run_agent_node(node_cfg, ctx, state)

        if node_type == "sequence":
            for child in node_cfg.get("children", []):
                ok = await self._run_node(child, ctx, state)
                if not ok:
                    return False
                if state.paused_at_node is not None:
                    return True
            return True

        if node_type == "parallel":
            t0 = time.perf_counter()
            children = node_cfg.get("children", [])
            results = await asyncio.gather(*(self._run_node(child, ctx, state) for child in children))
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
                ok = await self._run_node(child, ctx, state)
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

    async def run(self, task_input: dict[str, Any]) -> TaskState:
        t_start = time.perf_counter()
        ctx = infer_signals(task_input)
        state = TaskState(
            task_id=str(ctx.get("task_id", f"task-{int(time.time())}")),
            tree_version=str(self.config.get("version", "0.0.0")),
            executor_mode=self.executor.mode,
            user_goal=str(ctx.get("user_goal", "")),
            repo_path=ctx.get("repo_path"),
        )
        head_sha = git_head_sha(state.repo_path)
        state.blackboard["git_head_sha"] = head_sha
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
        route_source, route_target, entry_node = self._route(ctx)
        route_ms = round((time.perf_counter() - t_route) * 1000.0, 3)
        state.route_source = route_source
        state.route_target = route_target
        state.traces.append(
            NodeTrace(
                node_id="hybrid_router",
                node_type="router",
                status="ok",
                latency_ms=route_ms,
                detail=f"{route_source} -> {route_target}",
            )
        )

        max_retries = int(self.settings.get("max_retries_per_node", 2))
        checks = list(self.config.get("gatekeeper", {}).get("deterministic_checks", []))

        for attempt in range(max_retries + 1):
            trace_start_idx = len(state.traces)
            await self._run_node(entry_node, ctx, state)
            if state.paused_at_node is not None:
                break
            passed, issues, valid_rate = run_deterministic_gatekeeper(state, checks)
            state.gatekeeper_passed = passed
            state.gatekeeper_issues = issues
            state.blackboard["referenced_files_valid_rate"] = valid_rate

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
                state.agent_outputs.clear()

        state.total_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
        return state
