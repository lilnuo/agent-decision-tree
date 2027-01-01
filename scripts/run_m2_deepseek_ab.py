#!/usr/bin/env python3
"""M2 Real-LLM A/B Benchmark Runner for DeepSeek (Single-Agent Direct vs ADT Behavior Tree).

Zero external dependencies (Python 3.10+ stdlib only).

Scientific & Engineering Fairness Guarantees:
  1. Fair Baseline: single-agent direct receives BOTH flat file listing AND budgeted core source excerpts
     (matching initial read-only evidence) with identical timeout (`--timeout-s`, default 60s) and JSON fence parsing.
  2. Anti-Gaming Metrics: computes strict `is_within_root` valid file rate plus Precision / Recall / F1
     (preventing file-dumping recall inflation), and evaluates ONLY agent-authored `referenced_files` (never
     mixing deterministic `dep_scanner` manifest lists into candidate recall).
  3. No-Fabrication Accounting: `json_valid` is derived strictly from actual executed agent traces (never
     hardcoded True); failed HTTP/JSON calls accurately mark `json_valid=False` and `gatekeeper_passed=False`.
  4. Real M1 Wiring: passes per-task `artifacts_dir` into `engine.run()` so `ArtifactManager` offloading runs live.

Usage:
  # 1. Zero-cost local mock HTTP harness verification:
  PYTHONPATH=src python3 scripts/run_m2_deepseek_ab.py --mode mock --limit 5

  # 2. Live DeepSeek API A/B run (defaults to deepseek-chat @ https://api.deepseek.com/v1):
  export DEEPSEEK_API_KEY="sk-..."
  PYTHONPATH=src python3 scripts/run_m2_deepseek_ab.py --mode live --model deepseek-chat
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Ensure `src/` is importable even when invoked without PYTHONPATH=src
_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from adt.engine.tree_engine import BehaviorTreeEngine
from adt.executors.openai_compat import OpenAICompatExecutor, _extract_usage, parse_llm_json
from adt.tools.repo_tools import is_within_root, list_dir, read_entrypoints_bundle

# Official DeepSeek API pricing per 1M tokens in USD (api-docs.deepseek.com/quick_start/pricing/)
DEEPSEEK_PRICING_USD_PER_1M: dict[str, dict[str, dict[str, float]]] = {
    "deepseek-chat": {
        "off_peak": {"input_miss": 0.135, "input_hit": 0.035, "output": 0.55},
        "peak": {"input_miss": 0.27, "input_hit": 0.07, "output": 1.10},
    },
    "deepseek-reasoner": {
        "off_peak": {"input_miss": 0.135, "input_hit": 0.035, "output": 0.55},
        "peak": {"input_miss": 0.55, "input_hit": 0.14, "output": 2.19},
    },
    "deepseek-flash": {
        "off_peak": {"input_miss": 0.15, "input_hit": 0.003, "output": 0.60},
        "peak": {"input_miss": 0.30, "input_hit": 0.006, "output": 1.20},
    },
    "deepseek-v4-pro": {
        "off_peak": {"input_miss": 0.66, "input_hit": 0.022, "output": 1.98},
        "peak": {"input_miss": 1.32, "input_hit": 0.044, "output": 3.96},
    },
}


def estimate_deepseek_cost_usd(
    model: str,
    pricing_tier: str,
    prompt_tokens: int | None,
    cached_tokens: int | None,
    completion_tokens: int | None,
) -> float | None:
    """Compute cache-aware USD cost from official DeepSeek rate table; returns None if model unknown."""
    if prompt_tokens is None or completion_tokens is None:
        return None
    table = DEEPSEEK_PRICING_USD_PER_1M.get(model)
    if not table:
        return None
    rates = table.get(pricing_tier) or table["off_peak"]
    hit = max(0, min(int(cached_tokens or 0), int(prompt_tokens)))
    miss = max(0, int(prompt_tokens) - hit)
    out = max(0, int(completion_tokens))
    cost = (
        (miss / 1_000_000.0) * rates["input_miss"]
        + (hit / 1_000_000.0) * rates["input_hit"]
        + (out / 1_000_000.0) * rates["output"]
    )
    return round(cost, 6)


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def score_referenced_files(
    repo_root: Path,
    refs: list[str],
    expected_files: list[str],
) -> dict[str, float]:
    """Return strict workspace-contained {valid_file_rate, precision, recall, f1} in [0.0, 1.0]."""
    root_resolved = repo_root.resolve()
    cleaned: list[str] = []
    for item in refs:
        if isinstance(item, str) and item.strip():
            norm = item.strip().lstrip("./")
            if norm not in cleaned:
                cleaned.append(norm)

    if cleaned:
        valid_count = 0
        for rel in cleaned:
            target = (root_resolved / rel).resolve()
            if is_within_root(target, root_resolved) and target.exists():
                valid_count += 1
        valid_rate = valid_count / len(cleaned)
    else:
        valid_rate = 0.0

    exp_set = {e.strip().lstrip("./") for e in expected_files if isinstance(e, str) and e.strip()}
    ref_set = set(cleaned)
    if exp_set:
        tp = len(exp_set & ref_set)
        recall = tp / len(exp_set)
        precision = (tp / len(ref_set)) if ref_set else 0.0
        f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    else:
        recall = 1.0
        precision = 1.0 if ref_set else 0.0
        f1 = 1.0 if ref_set else 0.0

    return {
        "valid_file_rate": round(valid_rate, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def call_single_agent_direct(
    base_url: str,
    api_key: str,
    model: str,
    task: dict[str, Any],
    repo_root: Path,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Fair Baseline: single direct LLM call given BOTH flat file listing and budgeted core source excerpts."""
    listing = list_dir(repo_root, max_depth=8, max_files=300)
    core_bundle = read_entrypoints_bundle(repo_root, max_files=3, max_lines_per_file=80, listing=listing)
    system_prompt = (
        "You are a single-pass senior software engineer. Answer the user goal for the repository strictly "
        "based on verified repository evidence. Return valid JSON with keys: "
        "summary (string), referenced_files (list of 1-5 most relevant repo-relative paths), data (object)."
    )
    user_payload = {
        "user_goal": task["goal"],
        "repo_files": listing.get("files", []),
        "core_source_excerpts": core_bundle.get("files", []),
    }
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/chat/completions",
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        content = raw["choices"][0]["message"]["content"]
        parsed = parse_llm_json(content)
        refs = parsed.get("referenced_files", [])
        if not isinstance(refs, list):
            refs = []
        scores = score_referenced_files(repo_root, refs, task.get("expected_files", []))
        total_tok, prompt_tok, cached_tok, comp_tok = _extract_usage(raw)
        return {
            "task_id": task["id"],
            "status": "ok",
            "json_valid": True,
            "branch_matched": None,
            "gatekeeper_passed": bool(scores["valid_file_rate"] == 1.0 and len(refs) > 0),
            "referenced_files": refs,
            "valid_file_rate": scores["valid_file_rate"],
            "ground_truth_precision": scores["precision"],
            "ground_truth_recall": scores["recall"],
            "ground_truth_f1": scores["f1"],
            "latency_ms": latency_ms,
            "llm_calls": 1,
            "prompt_tokens": prompt_tok,
            "cached_tokens": cached_tok,
            "completion_tokens": comp_tok,
            "total_tokens": total_tok,
            "summary": str(parsed.get("summary", ""))[:240],
        }
    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError, ValueError) as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "task_id": task["id"],
            "status": "failed",
            "error": str(exc),
            "json_valid": False,
            "branch_matched": None,
            "gatekeeper_passed": False,
            "referenced_files": [],
            "valid_file_rate": 0.0,
            "ground_truth_precision": 0.0,
            "ground_truth_recall": 0.0,
            "ground_truth_f1": 0.0,
            "latency_ms": latency_ms,
            "llm_calls": 1,
            "prompt_tokens": None,
            "cached_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "summary": "",
        }


async def run_adt_candidate(
    tree_path: Path,
    base_url: str,
    api_key: str,
    model: str,
    task: dict[str, Any],
    repo_root: Path,
    *,
    artifacts_dir: Path | None = None,
    timeout_s: float = 60.0,
    tier_models: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Candidate: ADT behavior tree + deterministic tools + ArtifactManager + Gatekeeper."""
    resolved_tiers = dict(tier_models or {"fast": model, "balanced": model, "strong": model})
    executor = OpenAICompatExecutor(
        api_key=api_key,
        base_url=base_url,
        tier_models=resolved_tiers,
    )
    engine = BehaviorTreeEngine.from_yaml(tree_path, executor=executor)
    t0 = time.perf_counter()
    state = await engine.run(
        {
            "user_goal": task["goal"],
            "repo_path": str(repo_root),
            "depth": task.get("depth", "medium"),
            "timeout_ms": int(timeout_s * 1000),
        },
        artifacts_dir=artifacts_dir,
    )
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Evaluate FINAL completed LLM agent node's referenced_files (the deliverable returned to user;
    # prevents intermediate repo_mapper recon from diluting final Precision while still tracking union_recall!)
    agent_outs = [
        out for out in state.agent_outputs if isinstance(out, dict) and out.get("node_type") == "agent"
    ]
    union_refs: list[str] = []
    summaries: list[str] = []
    for out in agent_outs:
        for f in out.get("referenced_files") or []:
            if isinstance(f, str) and f not in union_refs:
                union_refs.append(f)
        if out.get("summary"):
            summaries.append(str(out["summary"]))

    final_refs: list[str] = []
    if agent_outs:
        for f in agent_outs[-1].get("referenced_files") or []:
            if isinstance(f, str) and f not in final_refs:
                final_refs.append(f)
    refs = final_refs if final_refs else union_refs

    # Truthfully derive json_valid:
    # - A node that failed inside a fallback block which subsequently recovered (`fallback_recovered`)
    #   is NOT a fatal task failure as long as surviving agent outputs exist and no unrecovered failure occurred.
    # - Conversely, any unrecovered failure or empty agent outputs strictly sets json_valid=False!
    fallback_recovered = any(tr.status == "fallback_recovered" for tr in state.traces)
    executed_agent_traces = [
        tr for tr in state.traces if tr.node_type == "agent" and tr.status not in ("skipped",)
    ]
    failed_agent_traces = [tr for tr in executed_agent_traces if tr.status == "failed"]
    if not agent_outs:
        json_valid = False
    elif not failed_agent_traces:
        json_valid = True
    elif fallback_recovered and len(failed_agent_traces) == sum(
        1 for tr in state.traces if tr.status == "fallback_recovered"
    ):
        json_valid = True
    else:
        json_valid = False

    prompt_tok = 0
    cached_tok = 0
    comp_tok = 0
    total_tok = 0
    has_usage = False
    tokens_by_model: dict[str, int] = {}
    calls_by_model: dict[str, int] = {}
    for tr in state.traces:
        if tr.prompt_tokens is not None:
            prompt_tok += tr.prompt_tokens
            has_usage = True
        if tr.cached_tokens is not None:
            cached_tok += tr.cached_tokens
        if tr.completion_tokens is not None:
            comp_tok += tr.completion_tokens
        if tr.tokens_used is not None:
            total_tok += tr.tokens_used
            has_usage = True
            mid = str(tr.provider_id or model)
            tokens_by_model[mid] = tokens_by_model.get(mid, 0) + int(tr.tokens_used)
        if tr.llm_calls:
            mid = str(tr.provider_id or model)
            calls_by_model[mid] = calls_by_model.get(mid, 0) + int(tr.llm_calls)

    scores = score_referenced_files(repo_root, refs, task.get("expected_files", []))
    union_scores = score_referenced_files(repo_root, union_refs, task.get("expected_files", []))
    expected_branch = task.get("expected_branch")
    branch_matched = (state.route_target == expected_branch) if expected_branch else None
    gate_ok = bool(state.gatekeeper_passed is True and json_valid)
    return {
        "task_id": task["id"],
        "status": "ok" if gate_ok else ("failed" if not json_valid else "gate_failed"),
        "selected_branch": state.route_target,
        "expected_branch": expected_branch,
        "branch_matched": branch_matched,
        "fallback_recovered": fallback_recovered,
        "json_valid": json_valid,
        "gatekeeper_passed": gate_ok,
        "gatekeeper_issues": list(state.gatekeeper_issues),
        "artifacts_offloaded": len(state.artifacts),
        "referenced_files": refs,
        "union_referenced_files": union_refs,
        "valid_file_rate": scores["valid_file_rate"],
        "ground_truth_precision": scores["precision"],
        "ground_truth_recall": scores["recall"],
        "ground_truth_f1": scores["f1"],
        "union_ground_truth_recall": union_scores["recall"],
        "latency_ms": latency_ms,
        "llm_calls": state.total_llm_calls,
        "prompt_tokens": prompt_tok if has_usage else None,
        "cached_tokens": cached_tok if has_usage else None,
        "completion_tokens": comp_tok if has_usage else None,
        "total_tokens": total_tok if has_usage else None,
        "tokens_by_model": tokens_by_model,
        "calls_by_model": calls_by_model,
        "summary": (summaries[-1] if summaries else "")[:240],
    }


def summarize_arm(
    arm_name: str,
    execution_mode: str,
    model: str,
    pricing_tier: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    n = len(records)
    latencies = [float(r["latency_ms"]) for r in records if r.get("latency_ms") is not None]
    valid_rates = [float(r["valid_file_rate"]) for r in records]
    precisions = [float(r.get("ground_truth_precision", 0.0)) for r in records]
    recalls = [float(r["ground_truth_recall"]) for r in records]
    f1s = [float(r.get("ground_truth_f1", 0.0)) for r in records]
    pass_rate = sum(1 for r in records if r.get("gatekeeper_passed")) / n if n else 0.0
    json_rate = sum(1 for r in records if r.get("json_valid")) / n if n else 0.0

    branch_checks = [r["branch_matched"] for r in records if r.get("branch_matched") is not None]
    route_accuracy = round(sum(1 for b in branch_checks if b) / len(branch_checks), 4) if branch_checks else None

    prompt_sum = sum(int(r["prompt_tokens"]) for r in records if r.get("prompt_tokens") is not None)
    cached_sum = sum(int(r["cached_tokens"]) for r in records if r.get("cached_tokens") is not None)
    comp_sum = sum(int(r["completion_tokens"]) for r in records if r.get("completion_tokens") is not None)
    total_sum = sum(int(r["total_tokens"]) for r in records if r.get("total_tokens") is not None)
    has_tokens = any(r.get("total_tokens") is not None for r in records)

    est_cost = (
        estimate_deepseek_cost_usd(model, pricing_tier, prompt_sum, cached_sum, comp_sum)
        if has_tokens
        else None
    )
    cache_hit_rate = round(cached_sum / prompt_sum, 4) if prompt_sum > 0 else None

    tokens_by_model_agg: dict[str, int] = {}
    calls_by_model_agg: dict[str, int] = {}
    for r in records:
        for k, v in (r.get("tokens_by_model") or {}).items():
            tokens_by_model_agg[k] = tokens_by_model_agg.get(k, 0) + int(v)
        for k, v in (r.get("calls_by_model") or {}).items():
            calls_by_model_agg[k] = calls_by_model_agg.get(k, 0) + int(v)

    return {
        "arm": arm_name,
        "execution_mode": execution_mode,
        "model": model,
        "pricing_tier": pricing_tier,
        "sample_size": n,
        "route_accuracy": route_accuracy,
        "gatekeeper_pass_rate": round(pass_rate, 4),
        "json_valid_rate": round(json_rate, 4),
        "avg_valid_file_rate": round(sum(valid_rates) / n, 4) if n else 0.0,
        "avg_ground_truth_precision": round(sum(precisions) / n, 4) if n else 0.0,
        "avg_ground_truth_recall": round(sum(recalls) / n, 4) if n else 0.0,
        "avg_ground_truth_f1": round(sum(f1s) / n, 4) if n else 0.0,
        "p50_latency_ms": percentile(latencies, 50),
        "p95_latency_ms": percentile(latencies, 95),
        "total_llm_calls": sum(int(r.get("llm_calls", 0)) for r in records),
        "prompt_tokens": prompt_sum if has_tokens else None,
        "cached_tokens": cached_sum if has_tokens else None,
        "completion_tokens": comp_sum if has_tokens else None,
        "total_tokens": total_sum if has_tokens else None,
        "tokens_by_model": tokens_by_model_agg or None,
        "calls_by_model": calls_by_model_agg or None,
        "cache_hit_rate": cache_hit_rate,
        "estimated_cost_usd": est_cost,
    }


def _fmt_pct(v: float | None) -> str:
    return "N/A" if v is None else f"{v * 100:.1f}%"


def _fmt_num(v: Any, suffix: str = "") -> str:
    return "N/A" if v is None else f"{v}{suffix}"


def write_comparison_markdown(
    single_report: dict[str, Any],
    adt_report: dict[str, Any],
    out_md: Path,
) -> None:
    s = single_report["summary"]
    a = adt_report["summary"]
    mode_tag = s["execution_mode"].upper()
    banner = (
        "> **注意（严禁硬编铁律）**：本报告由本地 Mock HTTP Server（`mock_http`）验证跑通，"
        "仅用于检验脚手架、统计口径与 HTTP 链路，**绝不可当作真实模型能力数据对外宣称**。"
        if s["execution_mode"] != "live_api"
        else f"> **实测口径**：本报告来自真实 OpenAI 兼容 API（`live_api`，模型 `{s['model']}`）同题同模型对照运行，所有数据溯源至对应原始 JSON。"
    )

    lines = [
        f"# M2 真实模型 A/B 对照报告：`single_agent_direct` vs `adt_behavior_tree` ({mode_tag})",
        "",
        banner,
        "",
        f"- **运行时间 (UTC)**：{single_report['timestamp_utc']}",
        f"- **模型 ID**：`{s['model']}`（计费档位：`{s['pricing_tier']}`）",
        f"- **评测集**：`{single_report['suite_id']}`（样本数 `N = {s['sample_size']}`）",
        "",
        "## 核心指标对比",
        "",
        "| 指标 | Baseline (`single_agent_direct`) | Candidate (`adt_behavior_tree`) |",
        "| :--- | :--- | :--- |",
        f"| 路由分支准确率 | {_fmt_pct(s['route_accuracy'])} | {_fmt_pct(a['route_accuracy'])} |",
        f"| 结构化 JSON 合法率 | {_fmt_pct(s['json_valid_rate'])} | {_fmt_pct(a['json_valid_rate'])} |",
        f"| 确定性闸门通过率 | {_fmt_pct(s['gatekeeper_pass_rate'])} | {_fmt_pct(a['gatekeeper_pass_rate'])} |",
        f"| 合法文件引用率（反幻觉/防越界） | {_fmt_pct(s['avg_valid_file_rate'])} | {_fmt_pct(a['avg_valid_file_rate'])} |",
        f"| 目标文件精确率 (Precision) | {_fmt_pct(s['avg_ground_truth_precision'])} | {_fmt_pct(a['avg_ground_truth_precision'])} |",
        f"| 目标文件召回率 (Recall) | {_fmt_pct(s['avg_ground_truth_recall'])} | {_fmt_pct(a['avg_ground_truth_recall'])} |",
        f"| 目标文件综合 F1 | {_fmt_pct(s['avg_ground_truth_f1'])} | {_fmt_pct(a['avg_ground_truth_f1'])} |",
        f"| P50 端到端延迟 | {_fmt_num(s['p50_latency_ms'], ' ms')} | {_fmt_num(a['p50_latency_ms'], ' ms')} |",
        f"| P95 端到端延迟 | {_fmt_num(s['p95_latency_ms'], ' ms')} | {_fmt_num(a['p95_latency_ms'], ' ms')} |",
        f"| 总 LLM 调用次数 | {s['total_llm_calls']} | {a['total_llm_calls']} |",
        f"| 总 Token 消耗 | {_fmt_num(s['total_tokens'])} | {_fmt_num(a['total_tokens'])} |",
        f"| Prompt Cache 命中率 | {_fmt_pct(s['cache_hit_rate'])} | {_fmt_pct(a['cache_hit_rate'])} |",
        f"| 估算费用 (USD) | {_fmt_num(s['estimated_cost_usd'], ' USD')} | {_fmt_num(a['estimated_cost_usd'], ' USD')} |",
        "",
        "## 逐题明细",
        "",
        "| Task ID | Baseline 通过 / F1 | ADT 通过 / 路由 / F1 | Baseline 延迟 | ADT 延迟 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for sr, ar in zip(single_report["results"], adt_report["results"]):
        br_tag = "OK" if ar.get("branch_matched") else ("MISS" if ar.get("branch_matched") is False else "N/A")
        lines.append(
            f"| `{sr['task_id']}` | "
            f"{'PASS' if sr['gatekeeper_passed'] else 'FAIL'} / {_fmt_pct(sr['ground_truth_f1'])} | "
            f"{'PASS' if ar['gatekeeper_passed'] else 'FAIL'} / {br_tag} / {_fmt_pct(ar['ground_truth_f1'])} | "
            f"{sr['latency_ms']} ms | {ar['latency_ms']} ms |"
        )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    """Neutral local OpenAI-compatible HTTP mock server (no artificial sabotage against Baseline)."""

    repo_root: Path = _REPO_ROOT
    force_invalid_json: bool = False

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8")
        req_obj = json.loads(raw_body)
        messages = req_obj.get("messages", [])
        sys_msg = messages[0].get("content", "") if messages else ""
        user_msg = messages[1].get("content", "") if len(messages) > 1 else ""

        parsed_user = json.loads(user_msg) if user_msg.startswith("{") else {}
        is_adt = "tool_facts" in parsed_user

        refs: list[str] = []
        if is_adt:
            facts = parsed_user.get("tool_facts") or {}
            for val in facts.values():
                if isinstance(val, dict):
                    for f in val.get("source_files_read") or []:
                        if isinstance(f, str) and (self.repo_root / f).is_file() and f not in refs:
                            refs.append(f)
                    for item in val.get("files") or []:
                        p = item.get("path") if isinstance(item, dict) else item
                        if isinstance(p, str) and (self.repo_root / p).is_file() and p not in refs:
                            refs.append(p)
            refs = refs[:3] or ["src/adt/__main__.py"]
        else:
            for item in parsed_user.get("core_source_excerpts") or []:
                if isinstance(item, dict):
                    p = item.get("path")
                    if isinstance(p, str) and (self.repo_root / p).is_file() and p not in refs:
                        refs.append(p)
            if not refs:
                files = parsed_user.get("repo_files") or []
                refs = [f for f in files if isinstance(f, str) and f.endswith(".py")][:3]

        prompt_tokens = max(200, len(user_msg) // 4)
        cached_tokens = int(prompt_tokens * 0.5)
        completion_tokens = 120

        if self.force_invalid_json:
            content_str = "NOT_VALID_JSON_AT_ALL"
        else:
            content_obj = {
                "summary": f"Mock analysis for {sys_msg[:40]}",
                "referenced_files": refs,
                "data": {"mock": True},
            }
            content_str = json.dumps(content_obj, ensure_ascii=False)

        resp_obj = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": req_obj.get("model", "deepseek-chat"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": content_str,
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "prompt_cache_hit_tokens": cached_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
        encoded = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def run_experiment(
    mode: str,
    suite_path: Path,
    tree_path: Path,
    out_dir: Path,
    comparison_md: Path,
    model: str = "deepseek-chat",
    base_url: str = "https://api.deepseek.com/v1",
    pricing_tier: str = "off_peak",
    limit: int | None = None,
    timeout_s: float = 120.0,
    tier_models: dict[str, str] | None = None,
    reuse_single_json: Path | None = None,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    tasks = list(suite.get("tasks", []))
    if limit is not None and limit > 0:
        tasks = tasks[:limit]

    resolved_tiers = {
        "fast": (tier_models or {}).get("fast") or model,
        "balanced": (tier_models or {}).get("balanced") or model,
        "strong": (tier_models or {}).get("strong") or model,
    }
    adt_model_label = (
        model
        if len(set(resolved_tiers.values())) == 1
        else f"fast={resolved_tiers['fast']},balanced={resolved_tiers['balanced']},strong={resolved_tiers['strong']}"
    )

    server: ThreadingHTTPServer | None = None
    thread: threading.Thread | None = None
    effective_base_url = base_url
    api_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("ADT_API_KEY") or ""
    execution_mode = "live_api" if mode == "live" else "mock_http"

    if mode == "live" and not api_key:
        raise RuntimeError(
            "DEEPSEEK_API_KEY is required for --mode live. "
            "Export DEEPSEEK_API_KEY first, or run with --mode mock for zero-cost verification."
        )

    if mode == "mock":
        _MockOpenAIHandler.repo_root = _REPO_ROOT
        _MockOpenAIHandler.force_invalid_json = False
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        effective_base_url = f"http://127.0.0.1:{port}/v1"
        api_key = "mock-key"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

    reused_single_map: dict[str, dict[str, Any]] = {}
    reused_single_model = model
    if reuse_single_json is not None and reuse_single_json.is_file():
        prior_single = json.loads(reuse_single_json.read_text(encoding="utf-8"))
        reused_single_model = str((prior_single.get("summary") or {}).get("model") or model)
        for item in prior_single.get("results") or []:
            if isinstance(item, dict) and item.get("task_id"):
                reused_single_map[str(item["task_id"])] = item

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifacts_root = out_dir / "artifacts" / f"{run_id}-{execution_mode}"

    try:
        single_results: list[dict[str, Any]] = []
        adt_results: list[dict[str, Any]] = []
        total_n = len(tasks)
        for idx, task in enumerate(tasks, start=1):
            repo_root = (_REPO_ROOT / task.get("repo_path", ".")).resolve()
            if str(task["id"]) in reused_single_map:
                sr = reused_single_map[str(task["id"])]
            else:
                sr = call_single_agent_direct(
                    base_url=effective_base_url,
                    api_key=api_key,
                    model=model,
                    task=task,
                    repo_root=repo_root,
                    timeout_s=timeout_s,
                )
            single_results.append(sr)
            ar = asyncio.run(
                run_adt_candidate(
                    tree_path=tree_path,
                    base_url=effective_base_url,
                    api_key=api_key,
                    model=model,
                    task=task,
                    repo_root=repo_root,
                    artifacts_dir=artifacts_root / str(task["id"]),
                    timeout_s=timeout_s,
                    tier_models=resolved_tiers,
                )
            )
            adt_results.append(ar)
            if mode == "live":
                print(
                    f"[{idx}/{total_n}] {task['id']} | "
                    f"single={'PASS' if sr['gatekeeper_passed'] else 'FAIL'} F1={sr['ground_truth_f1']:.2f} ({sr['latency_ms']:.0f}ms) | "
                    f"adt={'PASS' if ar['gatekeeper_passed'] else 'FAIL'} F1={ar['ground_truth_f1']:.2f} ({ar['latency_ms']:.0f}ms, tok={ar['total_tokens']})",
                    file=sys.stderr,
                    flush=True,
                )
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)

    single_report = {
        "suite_id": suite.get("suite_id", suite_path.stem),
        "timestamp_utc": ts,
        "summary": summarize_arm("single_agent_direct", execution_mode, reused_single_model, pricing_tier, single_results),
        "results": single_results,
    }
    adt_report = {
        "suite_id": suite.get("suite_id", suite_path.stem),
        "timestamp_utc": ts,
        "tier_models": resolved_tiers,
        "summary": summarize_arm("adt_behavior_tree", execution_mode, adt_model_label, pricing_tier, adt_results),
        "results": adt_results,
    }

    single_json = out_dir / f"{run_id}-{execution_mode}-single.json"
    adt_json = out_dir / f"{run_id}-{execution_mode}-adt.json"
    single_json.write_text(json.dumps(single_report, ensure_ascii=False, indent=2), encoding="utf-8")
    adt_json.write_text(json.dumps(adt_report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_comparison_markdown(single_report, adt_report, comparison_md)

    return {
        "execution_mode": execution_mode,
        "single_json": str(single_json),
        "adt_json": str(adt_json),
        "comparison_md": str(comparison_md),
        "single_summary": single_report["summary"],
        "adt_summary": adt_report["summary"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run M2 DeepSeek A/B benchmark (fair single-agent direct vs ADT behavior tree)."
    )
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--suite", default="benchmarks/m2_real_e2e_v1.json")
    parser.add_argument("--tree", default="config/tree.yaml")
    parser.add_argument("--model", default=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"))
    parser.add_argument("--model-fast", default=None, help="Optional fast-tier model for mixed-tier ADT runs")
    parser.add_argument("--model-balanced", default=None, help="Optional balanced-tier model for mixed-tier ADT runs")
    parser.add_argument("--model-strong", default=None, help="Optional strong-tier model for mixed-tier ADT runs")
    parser.add_argument("--reuse-single-json", default=None, help="Optional prior single-agent JSON to avoid re-running baseline")
    parser.add_argument("--base-url", default=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"))
    parser.add_argument("--pricing-tier", choices=["off_peak", "peak"], default="off_peak")
    parser.add_argument("--timeout-s", type=float, default=120.0, help="Symmetric per-call timeout (seconds)")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on number of tasks to run")
    parser.add_argument("--out-dir", default="records/runs/m2-deepseek")
    parser.add_argument("--comparison-md", default="records/comparisons/m2-deepseek-single-vs-adt.md")
    args = parser.parse_args(argv)

    tiers = {
        "fast": args.model_fast or args.model,
        "balanced": args.model_balanced or args.model,
        "strong": args.model_strong or args.model,
    }
    summary = run_experiment(
        mode=args.mode,
        suite_path=Path(args.suite),
        tree_path=Path(args.tree),
        out_dir=Path(args.out_dir),
        comparison_md=Path(args.comparison_md),
        model=args.model,
        base_url=args.base_url,
        pricing_tier=args.pricing_tier,
        limit=args.limit,
        timeout_s=args.timeout_s,
        tier_models=tiers,
        reuse_single_json=Path(args.reuse_single_json) if args.reuse_single_json else None,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
