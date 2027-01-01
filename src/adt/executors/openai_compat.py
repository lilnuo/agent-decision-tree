"""Pluggable OpenAI-compatible HTTP API executor with optional multi-provider GatewayRouter failover."""

from __future__ import annotations

import asyncio
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from adt.executors.base import ExecutorResult
from adt.executors.host_bridge import _summarize_blackboard
from adt.gateway.router import GatewayRouter, ProviderProfile, RoutingRequest
from adt.utils.prompts import load_node_prompt

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)


def parse_llm_json(content: str) -> dict[str, Any]:
    """Parse strict JSON object from LLM text, tolerating optional markdown ```json fences."""
    text = (content or "").strip()
    m = _JSON_FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise json.JSONDecodeError("Expected top-level JSON object", text, 0)
    return parsed


def _extract_usage(raw: dict[str, Any]) -> tuple[int | None, int | None, int | None, int | None]:
    """Extract (total_tokens, prompt_tokens, cached_tokens, completion_tokens) across OpenAI/DeepSeek/Moonshot."""
    usage = raw.get("usage") or {}
    if not isinstance(usage, dict) or not usage:
        return None, None, None, None
    prompt_tok = usage.get("prompt_tokens")
    comp_tok = usage.get("completion_tokens")
    total_tok = usage.get("total_tokens")
    cached_tok = usage.get("prompt_cache_hit_tokens")
    if cached_tok is None:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached_tok = details.get("cached_tokens")
    if total_tok is None and prompt_tok is not None and comp_tok is not None:
        total_tok = int(prompt_tok) + int(comp_tok)
    return (
        int(total_tok) if total_tok is not None else None,
        int(prompt_tok) if prompt_tok is not None else None,
        int(cached_tok) if cached_tok is not None else None,
        int(comp_tok) if comp_tok is not None else None,
    )


class OpenAICompatExecutor:
    """
    Works with any OpenAI-compatible endpoint (OpenAI, DeepSeek, Moonshot, OpenRouter, Ollama).
    Supports two modes:
      1. Gateway-routed mode (when `gateway_router` or `providers_path` is provided):
         Runs Hard Gates -> Effective Cache-Aware Cost ranking -> Ordered Failover & Circuit Breaker,
         recording full per-step `gateway_trace` and token/cost breakdowns.
      2. Legacy single-endpoint mode (env vars ADT_API_KEY / ADT_BASE_URL / ADT_MODEL_*).
    """

    mode = "openai_compat"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        tier_models: dict[str, str] | None = None,
        gateway_router: GatewayRouter | None = None,
        providers_path: str | Path | None = None,
        gateway_strategy: str = "gated_effective_cost",
    ) -> None:
        self.api_key = api_key or os.environ.get("ADT_API_KEY", "")
        self.base_url = (base_url or os.environ.get("ADT_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.tier_models = tier_models or {
            "fast": os.environ.get("ADT_MODEL_FAST", "gpt-4o-mini"),
            "balanced": os.environ.get("ADT_MODEL_BALANCED", "gpt-4o-mini"),
            "strong": os.environ.get("ADT_MODEL_STRONG", "gpt-4o"),
        }
        if gateway_router is not None:
            self.gateway_router: GatewayRouter | None = gateway_router
        elif providers_path is not None:
            self.gateway_router = GatewayRouter.from_yaml(providers_path, strategy=gateway_strategy)
        else:
            self.gateway_router = None

    def _call_sync_endpoint(
        self,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        timeout_s: float,
    ) -> dict[str, Any]:
        payload = json.dumps(
            {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/chat/completions",
            data=payload,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _call_sync(self, model: str, messages: list[dict[str, str]], timeout_s: float) -> dict[str, Any]:
        return self._call_sync_endpoint(self.base_url, self.api_key, model, messages, timeout_s)

    async def execute(
        self,
        node_cfg: dict[str, Any],
        task_input: dict[str, Any],
        tool_facts: dict[str, Any],
        blackboard: dict[str, Any],
    ) -> ExecutorResult:
        node_id = str(node_cfg.get("id", "unknown"))
        agent_name = str(node_cfg.get("agent", node_id))
        role = str(node_cfg.get("role", node_id))
        tier = str(node_cfg.get("model_tier", "strong"))
        timeout_ms = task_input.get("timeout_ms") or node_cfg.get("timeout_ms", 30000)
        timeout_s = float(timeout_ms) / 1000.0

        prompt_text, _ = load_node_prompt(node_id, agent_name=agent_name)
        system_prompt = (
            f"You are specialist agent '{node_id}' (role: {role}). "
            "Base your answer strictly on the provided verified tool_facts and upstream_blackboard. "
            "Be concise and return valid JSON with keys: summary (string, 2-5 concise sentences), "
            "referenced_files (list of ONLY the 1-4 repo-relative paths most directly relevant to user_goal), "
            "data (compact object)."
        )
        if prompt_text:
            system_prompt = f"{system_prompt}\n\n---\n{prompt_text}"
        user_payload = {
            "user_goal": task_input.get("user_goal", ""),
            "tool_facts": tool_facts,
            "upstream_blackboard": _summarize_blackboard(
                blackboard,
                current_tool_names=set(tool_facts.keys()),
            ),
            "gatekeeper_feedback": blackboard.get("gatekeeper_feedback"),
        }
        serialized_user = json.dumps(user_payload, ensure_ascii=False)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": serialized_user},
        ]

        if self.gateway_router is not None:
            return await self._execute_via_gateway(
                node_id=node_id,
                node_cfg=node_cfg,
                tier=tier,
                task_input=task_input,
                blackboard=blackboard,
                messages=messages,
                serialized_user=serialized_user,
                timeout_s=timeout_s,
            )

        model = self.tier_models.get(tier, self.tier_models["strong"])
        try:
            raw = await asyncio.to_thread(self._call_sync, model, messages, timeout_s)
            content = raw["choices"][0]["message"]["content"]
            parsed = parse_llm_json(content)
            total_tok, prompt_tok, cached_tok, comp_tok = _extract_usage(raw)
            return ExecutorResult(
                node_id=node_id,
                status="ok",
                summary=str(parsed.get("summary", "")),
                referenced_files=list(parsed.get("referenced_files", [])),
                data=dict(parsed.get("data", {})),
                llm_calls=1,
                tokens_used=total_tok,
                prompt_tokens=prompt_tok,
                cached_tokens=cached_tok,
                completion_tokens=comp_tok,
            )
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError) as exc:
            return ExecutorResult(
                node_id=node_id,
                status="failed",
                error=f"API execution error ({model}): {exc}",
                llm_calls=1,
                tokens_used=None,
            )

    async def _execute_via_gateway(
        self,
        node_id: str,
        node_cfg: dict[str, Any],
        tier: str,
        task_input: dict[str, Any],
        blackboard: dict[str, Any],
        messages: list[dict[str, str]],
        serialized_user: str,
        timeout_s: float,
    ) -> ExecutorResult:
        assert self.gateway_router is not None
        sticky_map = blackboard.setdefault("__sticky_provider_by_tier__", {})
        est_in = int(task_input.get("estimated_input_tokens", max(200, len(serialized_user) // 4 + 200)))
        est_out = int(task_input.get("estimated_output_tokens", 1000))
        cache_rate = float(task_input.get("expected_cache_hit_rate", 0.0))
        policy_name = task_input.get("gateway_policy") or node_cfg.get("gateway_policy")

        req = RoutingRequest(
            tier=tier,
            policy_name=str(policy_name) if policy_name else None,
            estimated_input_tokens=est_in,
            estimated_output_tokens=est_out,
            expected_cache_hit_rate=cache_rate,
            require_json_mode=True,
            sticky_provider_id=sticky_map.get(tier),
        )

        async def _invoke(provider: ProviderProfile) -> dict[str, Any]:
            key = os.environ.get(provider.api_key_env) or self.api_key
            raw = await asyncio.to_thread(
                self._call_sync_endpoint,
                provider.base_url,
                key,
                provider.model,
                messages,
                timeout_s,
            )
            content = raw["choices"][0]["message"]["content"]
            parsed = parse_llm_json(content)
            total_tok, prompt_tok, cached_tok, comp_tok = _extract_usage(raw)
            return {
                "parsed": parsed,
                "total_tokens": total_tok,
                "prompt_tokens": prompt_tok,
                "cached_tokens": cached_tok,
                "completion_tokens": comp_tok,
            }

        payload, trace = await self.gateway_router.execute_with_failover(req, _invoke)
        if payload is not None and trace.final_provider_id is not None:
            sticky_map[tier] = trace.final_provider_id
            parsed = payload["parsed"]
            return ExecutorResult(
                node_id=node_id,
                status="ok",
                summary=str(parsed.get("summary", "")),
                referenced_files=list(parsed.get("referenced_files", [])),
                data=dict(parsed.get("data", {})),
                llm_calls=len(trace.attempts),
                tokens_used=payload["total_tokens"],
                prompt_tokens=payload["prompt_tokens"],
                cached_tokens=payload["cached_tokens"],
                completion_tokens=payload["completion_tokens"],
                provider_id=trace.final_provider_id,
                estimated_cost_usd=trace.actual_cost_usd,
                gateway_trace=trace.to_dict(),
            )

        return ExecutorResult(
            node_id=node_id,
            status="failed",
            error=trace.error or "Gateway routing failed",
            llm_calls=len(trace.attempts),
            tokens_used=None,
            gateway_trace=trace.to_dict(),
        )
