#!/usr/bin/env python3
"""M2 Real-LLM A/B Benchmark Runner for DeepSeek (Single-Agent Direct vs ADT Behavior Tree).

Zero external dependencies (Python 3.10+ stdlib only).

Usage:
  # 1. Zero-cost local mock HTTP end-to-end verification:
  PYTHONPATH=src python3 scripts/run_m2_deepseek_ab.py --mode mock --limit 5

  # 2. Live DeepSeek API A/B run (defaults to deepseek-flash @ https://api.deepseek.com):
  export DEEPSEEK_API_KEY="sk-..."
  PYTHONPATH=src python3 scripts/run_m2_deepseek_ab.py --mode live --model deepseek-flash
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
from adt.executors.openai_compat import OpenAICompatExecutor, _extract_usage
from adt.tools.repo_tools import list_dir

# Official DeepSeek API pricing per 1M tokens in USD (checked Dec 2026, api-docs.deepseek.com/quick_start/pricing/)
DEEPSEEK_PRICING_USD_PER_1M: dict[str, dict[str, dict[str, float]]] = {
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
    """Compute cache-aware USD cost from official DeepSeek rate table; returns None if unknown."""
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


def score_referenced_files(repo_root: Path, refs: list[str], expected_files: list[str]) -> tuple[float, float]:
    """Return (valid_file_rate, ground_truth_recall) in [0.0, 1.0]."""
    cleaned = []
    for item in refs:
        if isinstance(item, str) and item.strip():
            norm = item.strip().lstrip("./")
            if norm not in cleaned:
                cleaned.append(norm)

    if cleaned:
        valid_count = sum(1 for rel in cleaned if (repo_root / rel).exists())
        valid_rate = valid_count / len(cleaned)
    else:
        valid_rate = 0.0

    if expected_files:
        ref_set = set(cleaned)
        hit_count = sum(1 for exp in expected_files if exp.lstrip("./") in ref_set)
        recall = hit_count / len(expected_files)
    else:
        recall = 1.0
    return round(valid_rate, 4), round(recall, 4)


def call_single_agent_direct(
    base_url: str,
    api_key: str,
    model: str,
    task: dict[str, Any],
    repo_root: Path,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Baseline: single direct LLM call given only a flat file listing and the user goal."""
    listing = list_dir(repo_root, max_depth=5, max_files=200)
    system_prompt = (
        "You are a single-pass code assistant. Answer the user goal for the repository. "
        "Return strict JSON with keys: summary (string), referenced_files (list of repo-relative paths), "
        "data (object)."
    )
    user_payload = {
        "user_goal": task["goal"],
        "repo_files_sample": listing.get("files", []),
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
        parsed = json.loads(content)
        refs = parsed.get("referenced_files", [])
        if not isinstance(refs, list):
            refs = []
        valid_rate, recall = score_referenced_files(repo_root, refs, task.get("expected_files", []))
        total_tok, prompt_tok, cached_tok, comp_tok = _extract_usage(raw)
        return {
            "task_id": task["id"],
            "status": "ok",
            "json_valid": True,
            "gatekeeper_passed": bool(valid_rate == 1.0 and len(refs) > 0),
            "referenced_files": refs,
            "valid_file_rate": valid_rate,
            "ground_truth_recall": recall,
            "latency_ms": latency_ms,
            "llm_calls": 1,
            "prompt_tokens": prompt_tok,
            "cached_tokens": cached_tok,
            "completion_tokens": comp_tok,
            "total_tokens": total_tok,
            "summary": str(parsed.get("summary", ""))[:240],
        }
    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError) as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "task_id": task["id"],
            "status": "failed",
            "error": str(exc),
            "json_valid": False,
            "gatekeeper_passed": False,
            "referenced_files": [],
            "valid_file_rate": 0.0,
            "ground_truth_recall": 0.0,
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
) -> dict[str, Any]:
    """Candidate: ADT behavior tree + deterministic dep_scanner + ArtifactManager + Gatekeeper."""
    executor = OpenAICompatExecutor(
        api_key=api_key,
        base_url=base_url,
        tier_models={"fast": model, "balanced": model, "strong": model},
    )
    engine = BehaviorTreeEngine.from_yaml(tree_path, executor=executor)
    t0 = time.perf_counter()
    state = await engine.run(
        {
            "user_goal": task["goal"],
            "repo_path": str(repo_root),
            "depth": task.get("depth", "medium"),
        }
    )
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    refs: list[str] = []
    summaries: list[str] = []
    for out in state.agent_outputs:
        if isinstance(out, dict):
            for f in out.get("referenced_files") or []:
                if isinstance(f, str) and f not in refs:
                    refs.append(f)
            if out.get("summary"):
                summaries.append(str(out["summary"]))

    prompt_tok = 0
    cached_tok = 0
    comp_tok = 0
    total_tok = 0
    has_usage = False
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

    valid_rate, recall = score_referenced_files(repo_root, refs, task.get("expected_files", []))
    return {
        "task_id": task["id"],
        "status": "ok" if state.gatekeeper_passed else "gate_failed",
        "selected_branch": state.route_target,
        "json_valid": True,
        "gatekeeper_passed": bool(state.gatekeeper_passed),
        "gatekeeper_issues": list(state.gatekeeper_issues),
        "referenced_files": refs,
        "valid_file_rate": valid_rate,
        "ground_truth_recall": recall,
        "latency_ms": latency_ms,
        "llm_calls": state.total_llm_calls,
        "prompt_tokens": prompt_tok if has_usage else None,
        "cached_tokens": cached_tok if has_usage else None,
        "completion_tokens": comp_tok if has_usage else None,
        "total_tokens": total_tok if has_usage else None,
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
    recalls = [float(r["ground_truth_recall"]) for r in records]
    pass_rate = sum(1 for r in records if r.get("gatekeeper_passed")) / n if n else 0.0
    json_rate = sum(1 for r in records if r.get("json_valid")) / n if n else 0.0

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

    return {
        "arm": arm_name,
        "execution_mode": execution_mode,
        "model": model,
        "pricing_tier": pricing_tier,
        "sample_size": n,
        "gatekeeper_pass_rate": round(pass_rate, 4),
        "json_valid_rate": round(json_rate, 4),
        "avg_valid_file_rate": round(sum(valid_rates) / n, 4) if n else 0.0,
        "avg_ground_truth_recall": round(sum(recalls) / n, 4) if n else 0.0,
        "p50_latency_ms": percentile(latencies, 50),
        "p95_latency_ms": percentile(latencies, 95),
        "total_llm_calls": sum(int(r.get("llm_calls", 0)) for r in records),
        "prompt_tokens": prompt_sum if has_tokens else None,
        "cached_tokens": cached_sum if has_tokens else None,
        "completion_tokens": comp_sum if has_tokens else None,
        "total_tokens": total_sum if has_tokens else None,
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
        "仅用于检验脚本、统计口径与 HTTP 链路，**不可当作真实模型实测数据写入简历**。"
        if s["execution_mode"] != "live_api"
        else "> **实测口径**：本报告来自真实 DeepSeek API（`live_api`）同题同模型对照运行，所有数据溯源至对应原始 JSON。"
    )

    lines = [
        f"# M2 DeepSeek A/B 对照报告：`single_agent_direct` vs `adt_behavior_tree` ({mode_tag})",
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
        f"| 确定性闸门通过率 | {_fmt_pct(s['gatekeeper_pass_rate'])} | {_fmt_pct(a['gatekeeper_pass_rate'])} |",
        f"| 合法文件引用率（反幻觉） | {_fmt_pct(s['avg_valid_file_rate'])} | {_fmt_pct(a['avg_valid_file_rate'])} |",
        f"| 核心目标文件召回率 | {_fmt_pct(s['avg_ground_truth_recall'])} | {_fmt_pct(a['avg_ground_truth_recall'])} |",
        f"| P50 端到端延迟 | {_fmt_num(s['p50_latency_ms'], ' ms')} | {_fmt_num(a['p50_latency_ms'], ' ms')} |",
        f"| P95 端到端延迟 | {_fmt_num(s['p95_latency_ms'], ' ms')} | {_fmt_num(a['p95_latency_ms'], ' ms')} |",
        f"| 总 LLM 调用次数 | {s['total_llm_calls']} | {a['total_llm_calls']} |",
        f"| 总 Token 消耗 | {_fmt_num(s['total_tokens'])} | {_fmt_num(a['total_tokens'])} |",
        f"| Prompt Cache 命中率 | {_fmt_pct(s['cache_hit_rate'])} | {_fmt_pct(a['cache_hit_rate'])} |",
        f"| 估算费用 (USD) | {_fmt_num(s['estimated_cost_usd'], ' USD')} | {_fmt_num(a['estimated_cost_usd'], ' USD')} |",
        "",
        "## 逐题明细",
        "",
        "| Task ID | Baseline 通过 / 召回 | ADT 通过 / 召回 | Baseline 延迟 | ADT 延迟 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for sr, ar in zip(single_report["results"], adt_report["results"]):
        lines.append(
            f"| `{sr['task_id']}` | "
            f"{'PASS' if sr['gatekeeper_passed'] else 'FAIL'} / {_fmt_pct(sr['ground_truth_recall'])} | "
            f"{'PASS' if ar['gatekeeper_passed'] else 'FAIL'} / {_fmt_pct(ar['ground_truth_recall'])} | "
            f"{sr['latency_ms']} ms | {ar['latency_ms']} ms |"
        )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    """Local OpenAI-compatible HTTP mock server for zero-cost end-to-end harness verification."""

    repo_root: Path = _REPO_ROOT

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
                    for k in ("files", "entrypoints"):
                        items = val.get(k)
                        if isinstance(items, list):
                            for f in items:
                                if isinstance(f, str) and (self.repo_root / f).is_file() and f not in refs:
                                    refs.append(f)
            refs = refs[:4] or ["src/adt/__main__.py"]
            prompt_tokens = max(200, len(user_msg) // 4)
            cached_tokens = int(prompt_tokens * 0.65)
        else:
            files = parsed_user.get("repo_files_sample") or []
            refs = [f for f in files if isinstance(f, str) and f.endswith(".py")][:2]
            refs.append("src/adt/nonexistent_helper.py")
            prompt_tokens = max(300, len(user_msg) // 4)
            cached_tokens = 0

        content_obj = {
            "summary": f"Mock analysis for {sys_msg[:40]}",
            "referenced_files": refs,
            "data": {"mock": True},
        }
        completion_tokens = 120
        resp_obj = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": req_obj.get("model", "deepseek-flash"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(content_obj, ensure_ascii=False),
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
    model: str = "deepseek-flash",
    base_url: str = "https://api.deepseek.com",
    pricing_tier: str = "off_peak",
    limit: int | None = None,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    tasks = list(suite.get("tasks", []))
    if limit is not None and limit > 0:
        tasks = tasks[:limit]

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
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        effective_base_url = f"http://127.0.0.1:{port}/v1"
        api_key = "mock-key"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

    try:
        single_results: list[dict[str, Any]] = []
        adt_results: list[dict[str, Any]] = []
        for task in tasks:
            repo_root = (_REPO_ROOT / task.get("repo_path", ".")).resolve()
            single_results.append(
                call_single_agent_direct(
                    base_url=effective_base_url,
                    api_key=api_key,
                    model=model,
                    task=task,
                    repo_root=repo_root,
                )
            )
            adt_results.append(
                asyncio.run(
                    run_adt_candidate(
                        tree_path=tree_path,
                        base_url=effective_base_url,
                        api_key=api_key,
                        model=model,
                        task=task,
                        repo_root=repo_root,
                    )
                )
            )
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)

    single_report = {
        "suite_id": suite.get("suite_id", suite_path.stem),
        "timestamp_utc": ts,
        "summary": summarize_arm("single_agent_direct", execution_mode, model, pricing_tier, single_results),
        "results": single_results,
    }
    adt_report = {
        "suite_id": suite.get("suite_id", suite_path.stem),
        "timestamp_utc": ts,
        "summary": summarize_arm("adt_behavior_tree", execution_mode, model, pricing_tier, adt_results),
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
        description="Run M2 DeepSeek A/B benchmark (single-agent direct vs ADT behavior tree)."
    )
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--suite", default="benchmarks/m2_real_e2e_v1.json")
    parser.add_argument("--tree", default="config/tree.yaml")
    parser.add_argument("--model", default=os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"))
    parser.add_argument("--base-url", default=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    parser.add_argument("--pricing-tier", choices=["off_peak", "peak"], default="off_peak")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on number of tasks to run")
    parser.add_argument("--out-dir", default="records/runs/m2-deepseek")
    parser.add_argument("--comparison-md", default="records/comparisons/m2-deepseek-single-vs-adt.md")
    args = parser.parse_args(argv)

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
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
