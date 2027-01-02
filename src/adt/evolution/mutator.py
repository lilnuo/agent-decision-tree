"""LLM-driven mutation proposer with per-node trace credit assignment and Pareto frontier inspirations."""

from __future__ import annotations

import asyncio
import json
import urllib.request
from typing import Any

from adt.evolution.genome import TreeGenome
from adt.executors.openai_compat import _extract_usage, parse_llm_json
from adt.utils.paths import build_ssl_context


class LLMMutator:
    """Proposes concrete, schema-validated TreeGenome mutations from train failures, hotspots, and experience history."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_s: float = 120.0,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s

    def _call_llm(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": 0.4,
                "response_format": {"type": "json_object"},
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s, context=build_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))

    async def propose(
        self,
        champion: TreeGenome,
        train_eval: dict[str, Any],
        experience_history: list[dict[str, Any]],
        *,
        num_candidates: int = 2,
        heavy_model_name: str | None = None,
        pareto_inspirations: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (proposals_list, mutator_tokens_used). Sees ONLY train split — NEVER held-out test!"""
        failed_tasks = sorted(
            [t for t in train_eval["tasks"] if not t["passed"]],
            key=lambda x: x["score"],
        )[:10]

        system_prompt = (
            "You are an autonomous Evolutionary Architect for a declarative Agent Decision Tree (`tree.yaml` + `prompts/*.md`).\n"
            "Your job: inspect the current champion genome, its TRAIN failure cases, per-node token/latency hotspots, "
            "and past experience history (promoted & rolled-back mutations), then propose DISTINCT, high-leverage, "
            "GENERALIZABLE mutations (NEVER hardcode specific task IDs or memorize individual training examples!).\n\n"
            "Allowed atomic mutation ops (each proposal MUST use exactly one op):\n"
            '1) {"op": "mutate_prompt", "node_id": "<id>", "new_prompt": "<full updated markdown SOP>"}\n'
            '2) {"op": "mutate_route", "action": "replace_fast_rule", "old_match": "<exact existing match>", "new_match": "<safe python expr using goal_lower/ctx fields>"}\n'
            '   OR {"op": "mutate_route", "action": "add_fast_rule", "match": "<safe python expr>", "target": "<existing fast_paths key>"}\n'
            '   OR {"op": "mutate_route", "action": "replace_branch_condition", "old_condition": "<exact>", "new_condition": "<expr>"}\n'
            '3) {"op": "mutate_model_tier", "node_id": "<id>", "new_tier": "fast"|"balanced"|"strong", '
            '"escalate_to_tier": "<optional strong|balanced>", "escalate_when": "<optional expr e.g. confidence < 0.75 or status == \'failed\'>"}\n'
            '4) {"op": "mutate_topology", "action": "set_node_condition", "node_id": "<id>", "condition": "<expr>"}\n'
            '   OR {"op": "mutate_topology", "action": "remove_node", "node_id": "<id>"}\n\n'
            "Rules:\n"
            "- Inspect `node_traces` on each failure to assign credit to the EXACT upstream or downstream node that introduced the error (never guess blindly).\n"
            "- HARD LIMIT: Every mutate_prompt 'new_prompt' MUST be concise and strictly <= 4000 characters (validator rejects > 4500 chars). Prefer tight, structured bullet rules over verbose prose.\n"
            "- Prefer fixing the biggest accuracy failures FIRST (bad fast_rules, vague prompts lacking clear domain rules).\n"
            "- Once train score is strong (>= 0.85), ALSO propose cost/latency Pareto wins (e.g. downgrading a light node "
            "from strong -> fast/balanced with optional runtime `escalate_to_tier`, or pruning redundant nodes).\n"
            "- NEVER repeat a mutation that already rolled back in experience_history.\n"
            "- When pareto_frontier_inspirations is present, borrow winning traits from non-dominated frontier peers (e.g., combining accuracy and cost ideas).\n"
            "- Return strict JSON object: "
            '{"diagnosis": "brief 2-sentence root cause", "proposals": [{"hypothesis": "...", "expected_effect": "...", "mutation": {...}}]}'
        )

        user_payload = {
            "num_candidates": num_candidates,
            "champion_genome_id": champion.genome_id,
            "champion_tree_yaml": champion.tree_yaml,
            "champion_prompts": champion.prompts,
            "train_summary": {
                "avg_score": train_eval["avg_score"],
                "pass_rate": train_eval["pass_rate"],
                "avg_latency_ms": train_eval["avg_latency_ms"],
                "total_tokens": train_eval["total_tokens"],
                "total_cost_usd": train_eval.get("total_cost_usd"),
                "total_uncached_cost_usd": train_eval.get("total_uncached_cost_usd"),
                "tokens_by_model": train_eval["tokens_by_model"],
                "cost_by_model": train_eval.get("cost_by_model"),
                "heavy_model_name": heavy_model_name,
                "route_counts": train_eval["route_counts"],
                "node_hotspots": train_eval["node_hotspots"],
            },
            "worst_train_failures": [
                {
                    "user_goal": t["user_goal"],
                    "route_target": t["route_target"],
                    "route_path": t["route_path"],
                    "score": t["score"],
                    "feedback": t["feedback"],
                    "node_traces": t.get("node_traces", []),
                    "actual_data": t["final_data"],
                }
                for t in failed_tasks
            ],
            "experience_history": experience_history[-12:],
        }
        if pareto_inspirations:
            user_payload["pareto_frontier_inspirations"] = pareto_inspirations

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]
        raw = await asyncio.to_thread(self._call_llm, messages)
        content = raw["choices"][0]["message"]["content"]
        parsed = parse_llm_json(content)
        total_tok, _, _, _ = _extract_usage(raw)
        proposals = parsed.get("proposals") if isinstance(parsed.get("proposals"), list) else []
        valid_props = [p for p in proposals if isinstance(p, dict) and isinstance(p.get("mutation"), dict)]
        return valid_props[:num_candidates], int(total_tok or 0)
