"""Async evaluation and multi-generation evolution loop orchestration."""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt.engine.artifacts import atomic_write_text
from adt.engine.state import TaskState
from adt.engine.tree_engine import BehaviorTreeEngine
from adt.evolution.genome import (
    TreeGenome,
    _extract_node_tiers,
    apply_genome_mutation,
    load_evaluator_fn,
    load_jsonl,
    validate_genome,
)
from adt.evolution.mutator import LLMMutator
from adt.evolution.pareto import (
    _compute_trace_cost_usd,
    _make_frontier_entry,
    pareto_compare,
    passes_minibatch_gate,
    select_minibatch,
    slice_eval_summary,
    try_lineage_merge,
    update_pareto_frontier,
)
from adt.evolution.report import render_evolution_report
from adt.executors.base import NodeExecutor
from adt.executors.openai_compat import OpenAICompatExecutor
from adt.gateway.router import GatewayRouter


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


async def evaluate_genome_on_split(
    genome: TreeGenome,
    tasks: list[dict[str, Any]],
    evaluator_fn: Callable[[dict[str, Any], TaskState], dict[str, Any]],
    executor_factory: Callable[[Path], NodeExecutor],
    snapshot_dir: Path,
    *,
    concurrency: int = 4,
    timeout_s: float = 90.0,
    tier_prices: dict[str, tuple[float, ...]] | None = None,
    model_prices: dict[str, tuple[float, ...]] | None = None,
    precomputed_by_index: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate a TreeGenome on a dataset split with bounded concurrency and per-node cost/latency profiling."""
    mat_dir = genome.materialize(snapshot_dir)
    tree_path = mat_dir / "tree.yaml"
    prompts_dir = mat_dir / "prompts"
    node_tiers = _extract_node_tiers(genome.tree_yaml)

    sem = asyncio.Semaphore(max(1, concurrency))

    async def _run_one(idx: int, task: dict[str, Any]) -> dict[str, Any]:
        if precomputed_by_index is not None and idx in precomputed_by_index:
            return precomputed_by_index[idx]
        async with sem:
            executor = executor_factory(prompts_dir)
            engine = BehaviorTreeEngine.from_yaml(tree_path, executor=executor)
            run_input = dict(task)
            run_input.setdefault("timeout_ms", int(timeout_s * 1000))
            t0 = time.perf_counter()
            state = await engine.run(run_input)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            ev = evaluator_fn(task, state)
            score = float(ev.get("score", 0.0))
            passed = bool(ev.get("passed", score >= 1.0))
            feedback = str(ev.get("feedback", ""))

            node_stats: list[dict[str, Any]] = []
            tokens_by_model: dict[str, int] = {}
            cost_by_model: dict[str, float] = {}
            uncached_cost_by_model: dict[str, float] = {}
            task_cost_usd = 0.0
            task_uncached_cost_usd = 0.0
            has_cost = False
            has_uncached_cost = False
            task_failed_calls = 0
            task_errors: list[str] = []
            for tr in state.traces:
                if tr.node_type == "agent" and tr.status != "skipped":
                    if tr.status == "failed":
                        task_failed_calls += 1
                        err_txt = str(tr.detail or "").strip()
                        if err_txt:
                            task_errors.append(err_txt[:220])
                    tr_cost = _compute_trace_cost_usd(
                        tr,
                        tier_prices=tier_prices,
                        model_prices=model_prices,
                        node_tiers=node_tiers,
                    )
                    tr_uncached_cost = _compute_trace_cost_usd(
                        tr,
                        tier_prices=tier_prices,
                        model_prices=model_prices,
                        node_tiers=node_tiers,
                        ignore_cache=True,
                    )
                    mid = str(tr.provider_id or "unknown")
                    node_stats.append(
                        {
                            "node_id": tr.node_id,
                            "status": tr.status,
                            "latency_ms": tr.latency_ms,
                            "tokens": tr.tokens_used or 0,
                            "provider_id": tr.provider_id,
                            "cost_usd": round(tr_cost, 8) if tr_cost is not None else None,
                            "uncached_cost_usd": round(tr_uncached_cost, 8) if tr_uncached_cost is not None else None,
                        }
                    )
                    if tr.tokens_used:
                        tokens_by_model[mid] = tokens_by_model.get(mid, 0) + int(tr.tokens_used)
                    if tr_cost is not None:
                        has_cost = True
                        task_cost_usd += tr_cost
                        cost_by_model[mid] = cost_by_model.get(mid, 0.0) + tr_cost
                    if tr_uncached_cost is not None:
                        has_uncached_cost = True
                        task_uncached_cost_usd += tr_uncached_cost
                        uncached_cost_by_model[mid] = uncached_cost_by_model.get(mid, 0.0) + tr_uncached_cost

            final_out = None
            node_traces: list[dict[str, Any]] = []
            for out in state.agent_outputs:
                if isinstance(out, dict) and out.get("node_type") == "agent":
                    final_out = out
                    node_traces.append(
                        {
                            "node_id": out.get("node_id"),
                            "provider_id": out.get("provider_id"),
                            "summary": str(out.get("summary", ""))[:180],
                            "data": out.get("data", {}),
                        }
                    )

            return {
                "task_id": str(task.get("id") or task.get("task_id") or state.task_id),
                "user_goal": str(task.get("user_goal", ""))[:180],
                "route_target": state.route_target,
                "route_path": list(state.route_path),
                "score": round(score, 4),
                "passed": passed,
                "feedback": feedback,
                "latency_ms": latency_ms,
                "llm_calls": state.total_llm_calls,
                "total_tokens": state.total_tokens_used or 0,
                "total_cost_usd": round(task_cost_usd, 8) if has_cost else None,
                "total_uncached_cost_usd": round(task_uncached_cost_usd, 8) if has_uncached_cost else None,
                "failed_calls": task_failed_calls,
                "errors": task_errors,
                "tokens_by_model": tokens_by_model,
                "cost_by_model": {k: round(v, 8) for k, v in cost_by_model.items()},
                "uncached_cost_by_model": {k: round(v, 8) for k, v in uncached_cost_by_model.items()},
                "node_stats": node_stats,
                "node_traces": node_traces,
                "final_data": (final_out or {}).get("data", {}),
                "final_summary": str((final_out or {}).get("summary", ""))[:200],
            }

    results = await asyncio.gather(*(_run_one(idx, t) for idx, t in enumerate(tasks)))
    n = len(results)
    avg_score = round(sum(r["score"] for r in results) / n, 4) if n else 0.0
    pass_rate = round(sum(1 for r in results if r["passed"]) / n, 4) if n else 0.0
    latencies = sorted(r["latency_ms"] for r in results)
    avg_lat = round(sum(latencies) / n, 2) if n else 0.0
    p95_lat = round(latencies[min(n - 1, max(0, int(0.95 * n)))], 2) if n else 0.0
    total_tokens = sum(r["total_tokens"] for r in results)
    total_calls = sum(r["llm_calls"] for r in results)
    any_cost = any(r["total_cost_usd"] is not None for r in results)
    total_cost_usd = round(sum(float(r["total_cost_usd"] or 0.0) for r in results), 6) if any_cost else None
    any_uncached_cost = any(r.get("total_uncached_cost_usd") is not None for r in results)
    total_uncached_cost_usd = (
        round(sum(float(r.get("total_uncached_cost_usd") or 0.0) for r in results), 6) if any_uncached_cost else None
    )

    tokens_by_model_agg: dict[str, int] = {}
    cost_by_model_agg: dict[str, float] = {}
    uncached_cost_by_model_agg: dict[str, float] = {}
    node_hotspots: dict[str, dict[str, Any]] = {}
    route_counts: dict[str, int] = {}
    failed_calls_total = 0
    sample_errors: list[str] = []
    for r in results:
        failed_calls_total += int(r.get("failed_calls", 0))
        for err_msg in r.get("errors") or []:
            if err_msg not in sample_errors and len(sample_errors) < 3:
                sample_errors.append(err_msg)
        rt = r["route_target"]
        route_counts[rt] = route_counts.get(rt, 0) + 1
        for mid, tok in r["tokens_by_model"].items():
            tokens_by_model_agg[mid] = tokens_by_model_agg.get(mid, 0) + tok
        for mid, cost in r["cost_by_model"].items():
            cost_by_model_agg[mid] = cost_by_model_agg.get(mid, 0.0) + float(cost)
        for mid, ucost in (r.get("uncached_cost_by_model") or {}).items():
            uncached_cost_by_model_agg[mid] = uncached_cost_by_model_agg.get(mid, 0.0) + float(ucost)
        for ns in r["node_stats"]:
            nid = ns["node_id"]
            slot = node_hotspots.setdefault(
                nid,
                {
                    "calls": 0,
                    "tokens": 0,
                    "cost_usd": 0.0,
                    "has_cost": False,
                    "uncached_cost_usd": 0.0,
                    "has_uncached_cost": False,
                    "latency_ms": 0.0,
                    "models": set(),
                },
            )
            slot["calls"] += 1
            slot["tokens"] += int(ns["tokens"])
            if ns.get("cost_usd") is not None:
                slot["has_cost"] = True
                slot["cost_usd"] += float(ns["cost_usd"])
            if ns.get("uncached_cost_usd") is not None:
                slot["has_uncached_cost"] = True
                slot["uncached_cost_usd"] += float(ns["uncached_cost_usd"])
            slot["latency_ms"] = round(slot["latency_ms"] + float(ns["latency_ms"]), 1)
            if ns.get("provider_id"):
                slot["models"].add(str(ns["provider_id"]))

    hotspots_clean = {}
    for nid, v in node_hotspots.items():
        item: dict[str, Any] = {
            "calls": v["calls"],
            "tokens": v["tokens"],
            "avg_latency_ms": round(v["latency_ms"] / max(1, v["calls"]), 1),
            "models": sorted(v["models"]),
        }
        if v["has_cost"]:
            item["cost_usd"] = round(v["cost_usd"], 6)
        if v["has_uncached_cost"]:
            item["uncached_cost_usd"] = round(v["uncached_cost_usd"], 6)
        hotspots_clean[nid] = item

    return {
        "genome_id": genome.genome_id,
        "sample_size": n,
        "avg_score": avg_score,
        "pass_rate": pass_rate,
        "avg_latency_ms": avg_lat,
        "p95_latency_ms": p95_lat,
        "total_llm_calls": total_calls,
        "failed_calls": failed_calls_total,
        "sample_errors": sample_errors,
        "total_tokens": total_tokens,
        "total_cost_usd": total_cost_usd,
        "total_uncached_cost_usd": total_uncached_cost_usd,
        "tokens_by_model": tokens_by_model_agg,
        "cost_by_model": {k: round(v, 6) for k, v in cost_by_model_agg.items()},
        "uncached_cost_by_model": {k: round(v, 6) for k, v in uncached_cost_by_model_agg.items()},
        "route_counts": route_counts,
        "node_hotspots": hotspots_clean,
        "tasks": results,
    }


async def run_evolution_loop(
    task_dir: str | Path,
    out_dir: str | Path,
    *,
    generations: int = 3,
    candidates_per_gen: int = 2,
    tier_models: dict[str, str],
    mutator_model: str,
    api_key: str,
    base_url: str,
    concurrency: int = 4,
    timeout_s: float = 90.0,
    mode: str = "live_api",
    providers_path: str | Path | None = None,
    gateway_strategy: str = "gated_effective_cost",
    tier_prices: dict[str, tuple[float, ...]] | None = None,
    minibatch_size: int = 0,
    max_budget_usd: float | None = None,
    executor_factory_override: Callable[[Path], NodeExecutor] | None = None,
    mutator_override: Any | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run a full multi-generation autonomous decision-tree evolution loop with Train/Test split."""
    t_dir = Path(task_dir).resolve()
    o_dir = Path(out_dir).resolve()
    o_dir.mkdir(parents=True, exist_ok=True)
    genomes_dir = o_dir / "genomes"

    train_tasks = load_jsonl(t_dir / "train.jsonl")
    test_tasks = load_jsonl(t_dir / "test.jsonl")
    evaluator_fn = load_evaluator_fn(t_dir / "evaluator.py")
    gen0 = TreeGenome.load(t_dir, genome_id="gen-0", generation=0)
    ok, reason = validate_genome(gen0, sample_task=train_tasks[0] if train_tasks else None)
    if not ok:
        raise ValueError(f"Initial Gen 0 genome invalid: {reason}")

    heavy_model = tier_models.get("strong")
    shared_router: GatewayRouter | None = None
    if providers_path is not None and executor_factory_override is None:
        shared_router = GatewayRouter.from_yaml(providers_path, strategy=gateway_strategy)

    def _default_exec_factory(prompts_dir: Path) -> NodeExecutor:
        return OpenAICompatExecutor(
            api_key=api_key,
            base_url=base_url,
            tier_models=dict(tier_models),
            gateway_router=shared_router,
            prompts_dir=prompts_dir,
        )

    exec_factory = executor_factory_override or _default_exec_factory
    mutator = mutator_override or LLMMutator(
        api_key=api_key,
        base_url=base_url,
        model=mutator_model,
        timeout_s=timeout_s,
    )

    if verbose:
        print(
            f"[evolve-loop] Evaluating Gen 0 on train ({len(train_tasks)}) + held-out test ({len(test_tasks)})...",
            file=sys.stderr,
            flush=True,
        )

    champ_genome = gen0
    champ_train = await evaluate_genome_on_split(
        champ_genome,
        train_tasks,
        evaluator_fn,
        exec_factory,
        genomes_dir / "gen-0",
        concurrency=concurrency,
        timeout_s=timeout_s,
        tier_prices=tier_prices,
    )
    if (
        champ_train["sample_size"] > 0
        and champ_train["total_tokens"] == 0
        and champ_train.get("failed_calls", 0) > 0
        and champ_train["avg_score"] == 0.0
    ):
        raise RuntimeError(
            f"Gen 0 evaluation failed completely ({champ_train['failed_calls']} failed LLM calls; "
            f"sample errors: {champ_train.get('sample_errors', [])})"
        )
    champ_test = await evaluate_genome_on_split(
        champ_genome,
        test_tasks,
        evaluator_fn,
        exec_factory,
        genomes_dir / "gen-0",
        concurrency=concurrency,
        timeout_s=timeout_s,
        tier_prices=tier_prices,
    )
    champ_genome.materialize(o_dir / "champion")

    if verbose:
        print(
            f"[Gen 0] train={champ_train['avg_score']*100:.1f}% ({champ_train['pass_rate']*100:.1f}% pass) | "
            f"HELD-OUT test={champ_test['avg_score']*100:.1f}% ({champ_test['pass_rate']*100:.1f}% pass) | "
            f"tok={champ_train['total_tokens']+champ_test['total_tokens']} | lat={champ_test['avg_latency_ms']:.0f}ms",
            file=sys.stderr,
            flush=True,
        )

    champion_history: list[dict[str, Any]] = [
        {
            "generation": 0,
            "genome_id": champ_genome.genome_id,
            "parent_id": None,
            "mutation": None,
            "hypothesis": "Initial baseline",
            "selection_reason": "baseline",
            "overfit_warning": False,
            "diff": "",
            "train_summary": {k: v for k, v in champ_train.items() if k != "tasks"},
            "test_summary": {k: v for k, v in champ_test.items() if k != "tasks"},
        }
    ]
    all_candidates: list[dict[str, Any]] = []
    experience_history: list[dict[str, Any]] = []
    total_mutator_tokens = 0
    cumulative_cost_usd = 0.0
    if isinstance(champ_train.get("total_cost_usd"), (int, float)):
        cumulative_cost_usd += float(champ_train["total_cost_usd"])
    if isinstance(champ_test.get("total_cost_usd"), (int, float)):
        cumulative_cost_usd += float(champ_test["total_cost_usd"])
    minibatch_pruned_count = 0
    merges_attempted = 0
    merges_promoted = 0
    budget_exhausted = False
    pareto_frontier: list[dict[str, Any]] = update_pareto_frontier(
        [], _make_frontier_entry(champ_genome.genome_id, 0, champ_train, None)
    )
    frontier_genomes: dict[str, tuple[TreeGenome, dict[str, Any]]] = {
        champ_genome.genome_id: (champ_genome, champ_train)
    }
    stalled_gens = 0
    frontier_parent_switches = 0
    exp_log_path = o_dir / "experience_log.jsonl"

    def _sync_frontier(genome_obj: TreeGenome, train_ev: dict[str, Any], gen_num: int, mut_obj: dict[str, Any] | None) -> None:
        nonlocal pareto_frontier
        pareto_frontier = update_pareto_frontier(
            pareto_frontier, _make_frontier_entry(genome_obj.genome_id, gen_num, train_ev, mut_obj)
        )
        frontier_genomes[genome_obj.genome_id] = (genome_obj, train_ev)
        active_ids = {e["genome_id"] for e in pareto_frontier}
        for gid in list(frontier_genomes.keys()):
            if gid not in active_ids and gid != champ_genome.genome_id:
                frontier_genomes.pop(gid, None)

    def _append_exp(entry: dict[str, Any]) -> None:
        experience_history.append(entry)
        with open(exp_log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _add_cost(ev: dict[str, Any]) -> None:
        nonlocal cumulative_cost_usd
        if isinstance(ev.get("total_cost_usd"), (int, float)):
            cumulative_cost_usd = round(cumulative_cost_usd + float(ev["total_cost_usd"]), 6)

    last_train_cost = float(champ_train.get("total_cost_usd") or 0.0)
    last_test_cost = float(champ_test.get("total_cost_usd") or 0.0)

    def _exceeds_budget(est_next_usd: float, *, include_test_reserve: bool = True) -> bool:
        if max_budget_usd is None:
            return False
        if cumulative_cost_usd >= max_budget_usd:
            return True
        reserve = last_test_cost if include_test_reserve else 0.0
        return (est_next_usd + reserve > 0.0) and (cumulative_cost_usd + est_next_usd + reserve > max_budget_usd)

    for gen_idx in range(1, generations + 1):
        use_minibatch_preview = 0 < minibatch_size < len(train_tasks)
        est_gen_min = (
            last_train_cost * (minibatch_size / max(1, len(train_tasks)))
            if use_minibatch_preview
            else last_train_cost
        )
        if _exceeds_budget(est_gen_min, include_test_reserve=True):
            budget_exhausted = True
            if verbose:
                print(
                    f"[evolve-loop] Budget fuse reached with test reserve "
                    f"(${cumulative_cost_usd:.5f} + est ${est_gen_min:.5f} + reserve ${last_test_cost:.5f} > ${max_budget_usd:.5f}); "
                    f"stopping before Gen {gen_idx}.",
                    file=sys.stderr,
                    flush=True,
                )
            break
        active_parent_genome, active_parent_train = champ_genome, champ_train
        if stalled_gens >= 1 and len(pareto_frontier) >= 2:
            alt_ids = [
                e["genome_id"]
                for e in pareto_frontier
                if e["genome_id"] != champ_genome.genome_id and e["genome_id"] in frontier_genomes
            ]
            if alt_ids:
                chosen_id = alt_ids[(gen_idx - 1) % len(alt_ids)]
                active_parent_genome, active_parent_train = frontier_genomes[chosen_id]
                frontier_parent_switches += 1
                if verbose:
                    print(
                        f"[evolve-loop] Gen {gen_idx}: stalled={stalled_gens}; switching active parent to frontier peer '{chosen_id}'.",
                        file=sys.stderr,
                        flush=True,
                    )

        inspirations = [e for e in pareto_frontier if e["genome_id"] != active_parent_genome.genome_id][:4]
        if verbose:
            print(f"[evolve-loop] Gen {gen_idx}/{generations}: asking LLM Mutator for {candidates_per_gen} mutations...", file=sys.stderr, flush=True)

        propose_kwargs: dict[str, Any] = {
            "num_candidates": candidates_per_gen,
            "heavy_model_name": heavy_model,
        }
        if inspirations:
            params = inspect.signature(mutator.propose).parameters
            if "pareto_inspirations" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                propose_kwargs["pareto_inspirations"] = inspirations
        proposals, mut_tok = await mutator.propose(
            active_parent_genome,
            active_parent_train,
            experience_history,
            **propose_kwargs,
        )
        total_mutator_tokens += mut_tok

        winning_candidates: list[tuple[float, TreeGenome, dict[str, Any], dict[str, Any], str]] = []
        full_train_siblings: list[tuple[TreeGenome, dict[str, Any], dict[str, Any]]] = []
        use_minibatch = 0 < minibatch_size < len(train_tasks)
        mb_indices = select_minibatch(train_tasks, champ_train, minibatch_size) if use_minibatch else []
        mb_tasks = [train_tasks[i] for i in mb_indices] if use_minibatch else []
        champ_mb_slice = slice_eval_summary(champ_train, mb_indices) if use_minibatch else {}

        for c_idx, prop in enumerate(proposals, start=1):
            est_cand = (
                last_train_cost * (len(mb_tasks) / max(1, len(train_tasks)))
                if use_minibatch
                else last_train_cost
            )
            if _exceeds_budget(est_cand, include_test_reserve=True):
                budget_exhausted = True
                if verbose:
                    print(
                        f"[evolve-loop] Budget fuse reached with test reserve "
                        f"(${cumulative_cost_usd:.5f} + est ${est_cand:.5f} + reserve ${last_test_cost:.5f} > ${max_budget_usd:.5f}); "
                        f"stopping Gen {gen_idx}.",
                        file=sys.stderr,
                        flush=True,
                    )
                break
            cid = f"gen-{gen_idx}-cand-{c_idx}"
            mut_spec = prop.get("mutation") or {}
            hyp = str(prop.get("hypothesis", ""))
            try:
                cand_genome = apply_genome_mutation(
                    active_parent_genome,
                    mut_spec,
                    genome_id=cid,
                    generation=gen_idx,
                    sample_task=train_tasks[0] if train_tasks else None,
                )
            except (ValueError, KeyError, TypeError) as exc:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": cid,
                    "parent_id": active_parent_genome.genome_id,
                    "status": "invalid",
                    "mutation": mut_spec,
                    "hypothesis": hyp,
                    "train_score": 0.0,
                    "reason": str(exc),
                }
                all_candidates.append(ev_rec)
                _append_exp(ev_rec)
                if verbose:
                    print(f"  [{cid}] INVALID mutation: {exc}", file=sys.stderr, flush=True)
                continue

            # Stage-1 Minibatch Cascade Screening (GEPA / OpenEvolve style)
            cand_mini: dict[str, Any] | None = None
            precomputed_stage1: dict[int, dict[str, Any]] | None = None
            if use_minibatch:
                cand_mini = await evaluate_genome_on_split(
                    cand_genome,
                    mb_tasks,
                    evaluator_fn,
                    exec_factory,
                    genomes_dir / cid,
                    concurrency=concurrency,
                    timeout_s=timeout_s,
                    tier_prices=tier_prices,
                )
                _add_cost(cand_mini)
                mb_ok, mb_reason = passes_minibatch_gate(champ_mb_slice, cand_mini, heavy_model=heavy_model)
                if not mb_ok:
                    minibatch_pruned_count += 1
                    ev_rec = {
                        "generation": gen_idx,
                        "genome_id": cid,
                        "parent_id": active_parent_genome.genome_id,
                        "status": "pruned_minibatch",
                        "mutation": mut_spec,
                        "hypothesis": hyp,
                        "train_score": cand_mini["avg_score"],
                        "train_tokens": cand_mini["total_tokens"],
                        "train_cost_usd": cand_mini.get("total_cost_usd"),
                        "reason": mb_reason,
                    }
                    all_candidates.append(ev_rec)
                    _append_exp(ev_rec)
                    if verbose:
                        print(f"  [{cid}] PRUNED stage-1 ({len(mb_tasks)}/{len(train_tasks)}): {mb_reason}", file=sys.stderr, flush=True)
                    continue
                est_rem = last_train_cost * ((len(train_tasks) - len(mb_tasks)) / max(1, len(train_tasks)))
                if _exceeds_budget(est_rem, include_test_reserve=True):
                    budget_exhausted = True
                    break
                precomputed_stage1 = {mb_indices[k]: cand_mini["tasks"][k] for k in range(len(mb_indices))}

            cand_train = await evaluate_genome_on_split(
                cand_genome,
                train_tasks,
                evaluator_fn,
                exec_factory,
                genomes_dir / cid,
                concurrency=concurrency,
                timeout_s=timeout_s,
                tier_prices=tier_prices,
                precomputed_by_index=precomputed_stage1,
            )
            if cand_mini is not None:
                if isinstance(cand_train.get("total_cost_usd"), (int, float)):
                    inc_usd = max(
                        0.0,
                        float(cand_train["total_cost_usd"]) - float(cand_mini.get("total_cost_usd") or 0.0),
                    )
                    cumulative_cost_usd = round(cumulative_cost_usd + inc_usd, 6)
            else:
                _add_cost(cand_train)
            _sync_frontier(cand_genome, cand_train, gen_idx, mut_spec)
            accepted, sel_reason, priority = pareto_compare(champ_train, cand_train, heavy_model=heavy_model)
            if verbose:
                print(
                    f"  [{cid}] op={mut_spec.get('op')} | train={cand_train['avg_score']*100:.1f}% "
                    f"tok={cand_train['total_tokens']} lat={cand_train['avg_latency_ms']:.0f}ms -> "
                    f"{'ACCEPT' if accepted else 'REJECT'} ({sel_reason})",
                    file=sys.stderr,
                    flush=True,
                )
            if float(cand_train["avg_score"]) >= float(active_parent_train["avg_score"]) - 0.01:
                full_train_siblings.append((cand_genome, cand_train, prop))
            if accepted:
                winning_candidates.append((priority, cand_genome, cand_train, prop, sel_reason))
            else:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": cid,
                    "parent_id": active_parent_genome.genome_id,
                    "status": "rolled_back",
                    "mutation": mut_spec,
                    "hypothesis": hyp,
                    "train_score": cand_train["avg_score"],
                    "train_tokens": cand_train["total_tokens"],
                    "reason": sel_reason,
                }
                all_candidates.append(ev_rec)
                _append_exp(ev_rec)

        # Pillar 3: Zero-Cost Lineage-Aware Modular Merge (GEPA Algorithm 3)
        if (
            len(full_train_siblings) >= 2
            and not _exceeds_budget(last_train_cost, include_test_reserve=True)
        ):
            merge_id = f"gen-{gen_idx}-merge-1"
            merged_genome: TreeGenome | None = None
            for i in range(len(full_train_siblings)):
                for j in range(i + 1, len(full_train_siblings)):
                    cand_a = full_train_siblings[i][0]
                    cand_b = full_train_siblings[j][0]
                    merged_genome = try_lineage_merge(
                        active_parent_genome,
                        cand_a,
                        cand_b,
                        genome_id=merge_id,
                        generation=gen_idx,
                        sample_task=train_tasks[0] if train_tasks else None,
                    )
                    if merged_genome is not None:
                        break
                if merged_genome is not None:
                    break
            if merged_genome is not None:
                merges_attempted += 1
                m_prop = {
                    "hypothesis": f"Zero-cost lineage merge combining disjoint sibling mutations ({merged_genome.parent_id}).",
                    "mutation": merged_genome.mutation_applied,
                }
                m_train = await evaluate_genome_on_split(
                    merged_genome,
                    train_tasks,
                    evaluator_fn,
                    exec_factory,
                    genomes_dir / merge_id,
                    concurrency=concurrency,
                    timeout_s=timeout_s,
                    tier_prices=tier_prices,
                )
                _add_cost(m_train)
                _sync_frontier(merged_genome, m_train, gen_idx, merged_genome.mutation_applied)
                m_acc, m_reason, m_prio = pareto_compare(champ_train, m_train, heavy_model=heavy_model)
                if verbose:
                    print(
                        f"  [{merge_id}] op=merge_crossover | train={m_train['avg_score']*100:.1f}% "
                        f"tok={m_train['total_tokens']} -> {'ACCEPT' if m_acc else 'REJECT'} ({m_reason})",
                        file=sys.stderr,
                        flush=True,
                    )
                if m_acc:
                    winning_candidates.append((round(m_prio + 0.05, 4), merged_genome, m_train, m_prop, m_reason))
                else:
                    ev_rec = {
                        "generation": gen_idx,
                        "genome_id": merge_id,
                        "parent_id": merged_genome.parent_id,
                        "status": "rolled_back",
                        "mutation": merged_genome.mutation_applied,
                        "hypothesis": m_prop["hypothesis"],
                        "train_score": m_train["avg_score"],
                        "train_tokens": m_train["total_tokens"],
                        "reason": m_reason,
                    }
                    all_candidates.append(ev_rec)
                    _append_exp(ev_rec)

        if winning_candidates:
            winning_candidates.sort(key=lambda x: x[0], reverse=True)
            best_prio, best_genome, best_train, best_prop, best_reason = winning_candidates[0]
            if (best_genome.mutation_applied or {}).get("op") == "merge_crossover":
                merges_promoted += 1
            # Any other non-best accepted candidates are archived as runner_up/rolled_back
            for _, loser_g, loser_tr, loser_p, loser_r in winning_candidates[1:]:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": loser_g.genome_id,
                    "parent_id": loser_g.parent_id or champ_genome.genome_id,
                    "status": "rolled_back",
                    "mutation": loser_p.get("mutation"),
                    "hypothesis": str(loser_p.get("hypothesis", "")),
                    "train_score": loser_tr["avg_score"],
                    "reason": f"outperformed by {best_genome.genome_id} ({loser_r})",
                }
                all_candidates.append(ev_rec)
                _append_exp(ev_rec)

            # Evaluate the newly promoted champion on STRICTLY HELD-OUT test.jsonl!
            best_test = await evaluate_genome_on_split(
                best_genome,
                test_tasks,
                evaluator_fn,
                exec_factory,
                genomes_dir / best_genome.genome_id,
                concurrency=concurrency,
                timeout_s=timeout_s,
                tier_prices=tier_prices,
            )
            _add_cost(best_test)
            overfit_warn = (
                (best_train["avg_score"] - champ_train["avg_score"] >= 0.03)
                and (best_test["avg_score"] - champ_test["avg_score"] <= -0.05)
            )
            diff_text = best_genome.unified_diff(champ_genome)

            ev_win = {
                "generation": gen_idx,
                "genome_id": best_genome.genome_id,
                "parent_id": best_genome.parent_id or champ_genome.genome_id,
                "status": "promoted",
                "mutation": best_prop.get("mutation"),
                "hypothesis": str(best_prop.get("hypothesis", "")),
                "train_score": best_train["avg_score"],
                "test_score": best_test["avg_score"],
                "overfit_warning": overfit_warn,
                "reason": best_reason,
            }
            all_candidates.append(ev_win)
            _append_exp(ev_win)

            champ_genome = best_genome
            champ_train = best_train
            champ_test = best_test
            stalled_gens = 0
            last_train_cost = float(champ_train.get("total_cost_usd") or last_train_cost)
            last_test_cost = float(champ_test.get("total_cost_usd") or last_test_cost)
            champ_genome.materialize(o_dir / "champion")

            champion_history.append(
                {
                    "generation": gen_idx,
                    "genome_id": champ_genome.genome_id,
                    "parent_id": champ_genome.parent_id,
                    "mutation": best_prop.get("mutation"),
                    "hypothesis": str(best_prop.get("hypothesis", "")),
                    "selection_reason": best_reason,
                    "overfit_warning": overfit_warn,
                    "diff": diff_text,
                    "train_summary": {k: v for k, v in champ_train.items() if k != "tasks"},
                    "test_summary": {k: v for k, v in champ_test.items() if k != "tasks"},
                }
            )
            if verbose:
                print(
                    f"[Gen {gen_idx} PROMOTED {champ_genome.genome_id}] train={champ_train['avg_score']*100:.1f}% | "
                    f"HELD-OUT test={champ_test['avg_score']*100:.1f}% ({champ_test['pass_rate']*100:.1f}% pass) | "
                    f"overfit={overfit_warn}",
                    file=sys.stderr,
                    flush=True,
                )
        else:
            stalled_gens += 1

    lineage = {
        "task_name": t_dir.name,
        "mode": mode,
        "timestamp": _now_iso(),
        "generations": generations,
        "candidates_per_gen": candidates_per_gen,
        "train_size": len(train_tasks),
        "test_size": len(test_tasks),
        "tier_models": dict(tier_models),
        "heavy_model": heavy_model,
        "mutator_model": mutator_model,
        "mutator_tokens_used": total_mutator_tokens,
        "providers_path": str(providers_path) if providers_path else None,
        "pricing_enabled": bool(providers_path or tier_prices),
        "minibatch_size": minibatch_size,
        "minibatch_pruned_count": minibatch_pruned_count,
        "merges_attempted": merges_attempted,
        "merges_promoted": merges_promoted,
        "frontier_parent_switches": frontier_parent_switches,
        "cumulative_cost_usd": round(cumulative_cost_usd, 6),
        "budget_exhausted": budget_exhausted,
        "pareto_frontier": pareto_frontier,
        "champion_dir": str(o_dir / "champion"),
        "final_champion_id": champ_genome.genome_id,
        "champion_history": champion_history,
        "all_candidates": all_candidates,
    }
    atomic_write_text(o_dir / "lineage.json", json.dumps(lineage, ensure_ascii=False, indent=2) + "\n")
    report_md = render_evolution_report(lineage)
    atomic_write_text(o_dir / "EVOLUTION_REPORT.md", report_md)
    return lineage
