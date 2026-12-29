"""Pluggable OpenAI-compatible HTTP API executor (zero external dependencies, stdlib urllib)."""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from typing import Any

from adt.executors.base import ExecutorResult


class OpenAICompatExecutor:
    """
    Works with any OpenAI-compatible endpoint (OpenAI, DeepSeek, Gemini OpenAI-compat, Ollama).
    Configure via env vars:
      - ADT_API_KEY
      - ADT_BASE_URL (default: https://api.openai.com/v1)
      - ADT_MODEL_FAST / ADT_MODEL_BALANCED / ADT_MODEL_STRONG
    """

    mode = "openai_compat"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        tier_models: dict[str, str] | None = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("ADT_API_KEY", "")
        self.base_url = (base_url or os.environ.get("ADT_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.tier_models = tier_models or {
            "fast": os.environ.get("ADT_MODEL_FAST", "gpt-4o-mini"),
            "balanced": os.environ.get("ADT_MODEL_BALANCED", "gpt-4o-mini"),
            "strong": os.environ.get("ADT_MODEL_STRONG", "gpt-4o"),
        }

    def _call_sync(self, model: str, messages: list[dict[str, str]], timeout_s: float) -> dict[str, Any]:
        payload = json.dumps(
            {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    async def execute(
        self,
        node_cfg: dict[str, Any],
        task_input: dict[str, Any],
        tool_facts: dict[str, Any],
        blackboard: dict[str, Any],
    ) -> ExecutorResult:
        node_id = str(node_cfg.get("id", "unknown"))
        role = str(node_cfg.get("role", node_id))
        tier = str(node_cfg.get("model_tier", "strong"))
        model = self.tier_models.get(tier, self.tier_models["strong"])
        timeout_s = float(node_cfg.get("timeout_ms", 30000)) / 1000.0

        system_prompt = (
            f"You are specialist agent '{node_id}' (role: {role}). "
            "Base your answer strictly on the provided verified tool_facts. "
            "Return valid JSON with keys: summary (string), referenced_files (list of relative paths), data (object)."
        )
        user_payload = {
            "user_goal": task_input.get("user_goal", ""),
            "tool_facts": tool_facts,
            "gatekeeper_feedback": blackboard.get("gatekeeper_feedback"),
        }
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]

        try:
            raw = await asyncio.to_thread(self._call_sync, model, messages, timeout_s)
            content = raw["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            usage = raw.get("usage") or {}
            total_tokens = usage.get("total_tokens")
            return ExecutorResult(
                node_id=node_id,
                status="ok",
                summary=str(parsed.get("summary", "")),
                referenced_files=list(parsed.get("referenced_files", [])),
                data=dict(parsed.get("data", {})),
                llm_calls=1,
                tokens_used=int(total_tokens) if total_tokens is not None else None,
            )
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError) as exc:
            return ExecutorResult(
                node_id=node_id,
                status="failed",
                error=f"API execution error ({model}): {exc}",
                llm_calls=1,
                tokens_used=None,
            )
