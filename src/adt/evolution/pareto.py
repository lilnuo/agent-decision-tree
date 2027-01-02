"""USD pricing, Pareto comparison, minibatch cascade screening, lineage merge, and Pareto frontier archive."""

from __future__ import annotations

import json
from typing import Any

from adt.evolution.genome import TreeGenome, apply_genome_mutation


def parse_tier_prices(raw: str | dict[str, Any] | None) -> dict[str, tuple[float, ...]]:
    """Parse JSON/dict mapping tier or model name -> (input_per_1m, output_per_1m[, cached_read_per_1m])."""
    if raw is None:
        return {}
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError(
            "tier_prices must be a JSON object mapping name -> [input_per_1m, output_per_1m[, cached_read_per_1m]]"
        )
    out: dict[str, tuple[float, ...]] = {}
    for key, val in data.items():
        if not isinstance(val, (list, tuple)) or len(val) not in (2, 3):
            raise ValueError(
                f"Invalid price tuple for {key!r}: expected [input_per_1m, output_per_1m] or 3-tuple with cached_read_per_1m"
            )
        nums = tuple(float(x) for x in val)
        if any(x < 0 for x in nums):
            raise ValueError(f"Prices must be non-negative for {key!r}: {nums}")
        out[str(key)] = nums
    return out


def _compute_trace_cost_usd(
    trace: Any,
    *,
    tier_prices: dict[str, tuple[float, ...]] | None = None,
    model_prices: dict[str, tuple[float, ...]] | None = None,
    node_tiers: dict[str, str] | None = None,
    ignore_cache: bool = False,
) -> float | None:
    """Resolve USD cost for a single NodeTrace (list-price when ignore_cache=True, else cache-aware billed cost)."""
    est = getattr(trace, "estimated_cost_usd", None)
    if not ignore_cache and est is not None:
        return float(est)

    pair: tuple[float, ...] | None = None
    pid = getattr(trace, "provider_id", None)
    if model_prices and pid and str(pid) in model_prices:
        pair = model_prices[str(pid)]
    elif tier_prices:
        # Also allow callers to pass model IDs inside tier_prices map
        if pid and str(pid) in tier_prices:
            pair = tier_prices[str(pid)]
        elif node_tiers:
            trace_tier = getattr(trace, "model_tier", None)
            tier = str(trace_tier) if trace_tier else node_tiers.get(str(getattr(trace, "node_id", "")), "strong")
            if tier in tier_prices:
                pair = tier_prices[tier]

    if pair is None:
        return float(est) if est is not None else None
    in_per_1m, out_per_1m = pair[0], pair[1]
    cached_per_1m = in_per_1m if ignore_cache else (pair[2] if len(pair) >= 3 else in_per_1m)
    prompt_tok = getattr(trace, "prompt_tokens", None)
    comp_tok = getattr(trace, "completion_tokens", None)
    if prompt_tok is not None or comp_tok is not None:
        p_tok = max(0, int(prompt_tok or 0))
        c_tok = 0 if ignore_cache else max(0, min(p_tok, int(getattr(trace, "cached_tokens", None) or 0)))
        uncached_p = p_tok - c_tok
        return (uncached_p * in_per_1m + c_tok * cached_per_1m + max(0, int(comp_tok or 0)) * out_per_1m) / 1_000_000.0
    total_tok = getattr(trace, "tokens_used", None)
    if total_tok is not None:
        return (int(total_tok) * ((in_per_1m + out_per_1m) / 2.0)) / 1_000_000.0
    return None


def _comparison_cost_pair(base: dict[str, Any], cand: dict[str, Any]) -> tuple[float | None, float | None]:
    """Pick apples-to-apples USD pair (preferring cache-free list-price USD when both sides have it)."""
    ub = base.get("total_uncached_cost_usd")
    uc = cand.get("total_uncached_cost_usd")
    if isinstance(ub, (int, float)) and isinstance(uc, (int, float)) and ub > 0 and uc > 0:
        return float(ub), float(uc)
    cb = base.get("total_cost_usd")
    cc = cand.get("total_cost_usd")
    if isinstance(cb, (int, float)) and isinstance(cc, (int, float)) and cb > 0 and cc > 0:
        return float(cb), float(cc)
    return None, None


def pareto_compare(
    champ: dict[str, Any],
    cand: dict[str, Any],
    *,
    heavy_model: str | None = None,
) -> tuple[bool, str, float]:
    """
    Pareto selection on TRAIN split:
    - When real USD pricing (`total_cost_usd`) is available on both sides:
      * Quality Win: score improves >= +0.015 (or pass_rate >= +0.03) with bounded USD cost & token ratio (<= 2.6x).
      * Efficiency Pareto Win: score holds (>= -0.01), USD cost <= 1.05x, total tokens <= 1.50x,
        AND USD cost or latency drops >= 12%.
    - Without USD pricing:
      * Quality Win: score improves >= +0.015 (or pass_rate >= +0.03) without token explosion.
      * Efficiency Pareto Win: score holds (>= -0.01), total tokens <= 1.15x,
        AND heavy_tokens/total_tokens/latency drops >= 12%.
    Returns (accepted, reason, composite_priority_score).
    """
    s_base = float(champ["avg_score"])
    s_cand = float(cand["avg_score"])
    s_delta = round(s_cand - s_base, 4)

    pr_delta = round(float(cand["pass_rate"]) - float(champ["pass_rate"]), 4)
    tok_base = max(1, int(champ["total_tokens"]))
    tok_cand = max(1, int(cand["total_tokens"]))
    tok_ratio = tok_cand / tok_base

    lat_base = max(1.0, float(champ["avg_latency_ms"]))
    lat_cand = max(1.0, float(cand["avg_latency_ms"]))
    lat_ratio = lat_cand / lat_base

    heavy_drop = 0.0
    if heavy_model:
        hb = int((champ.get("tokens_by_model") or {}).get(heavy_model, 0))
        hc = int((cand.get("tokens_by_model") or {}).get(heavy_model, 0))
        if hb > 0:
            heavy_drop = (hb - hc) / hb

    # Quality regression beyond tolerance -> reject
    if s_delta < -0.01:
        return False, f"train score regressed ({s_base:.3f} -> {s_cand:.3f})", -1.0

    cost_base, cost_cand = _comparison_cost_pair(champ, cand)
    has_usd = cost_base is not None and cost_cand is not None

    if has_usd:
        cost_ratio = float(cost_cand) / float(cost_base)
        cost_drop = 1.0 - cost_ratio
        lat_drop = 1.0 - lat_ratio
        max_cost_ratio = 2.6 if s_delta >= 0.15 else 1.55
        # 1. Quality Win (bounded USD cost & token explosion guard)
        if (s_delta >= 0.015 or (s_delta >= 0.0 and pr_delta >= 0.03)) and cost_ratio <= max_cost_ratio and tok_ratio <= 2.6:
            priority = s_delta * 12.0 + (1.0 - cost_ratio) * 0.6 + (1.0 - tok_ratio) * 0.2
            return (
                True,
                f"quality_win (train score {s_base:.3f} -> {s_cand:.3f}, +{s_delta:.3f}, usd {(cost_ratio-1)*100:+.1f}%)",
                round(priority, 4),
            )
        # 2. Cost / Latency Pareto Win (real USD savings with anti-token-explosion guard)
        if (
            s_delta >= -0.01
            and cost_ratio <= 1.05
            and tok_ratio <= 1.50
            and (cost_drop >= 0.12 or lat_drop >= 0.12)
        ):
            priority = max(cost_drop, lat_drop) * 0.8 + s_delta * 5.0
            return (
                True,
                f"efficiency_pareto_win (score {s_base:.3f}->{s_cand:.3f}, usd {-cost_drop*100:+.1f}%, tok {(tok_ratio-1)*100:+.1f}%, lat {-lat_drop*100:+.1f}%)",
                round(priority, 4),
            )
        return (
            False,
            f"no_pareto_gain (score {s_base:.3f}->{s_cand:.3f}, usd {(cost_ratio-1)*100:+.1f}%, tok {(tok_ratio-1)*100:+.1f}%, lat {(lat_ratio-1)*100:+.1f}%)",
            0.0,
        )

    # Fallback when no USD pricing is configured
    # 1. Quality Win (allow larger token budget when achieving a major accuracy breakthrough >= +0.15)
    max_tok_ratio = 2.6 if s_delta >= 0.15 else 1.55
    if (s_delta >= 0.015 or (s_delta >= 0.0 and pr_delta >= 0.03)) and tok_ratio <= max_tok_ratio:
        priority = s_delta * 12.0 + (1.0 - tok_ratio) * 0.4 + heavy_drop * 0.4
        return (
            True,
            f"quality_win (train score {s_base:.3f} -> {s_cand:.3f}, +{s_delta:.3f})",
            round(priority, 4),
        )

    # 2. Cost / Latency Pareto Win (holding quality steady AND keeping total_tokens bounded <= 1.15x!)
    tok_drop = 1.0 - tok_ratio
    lat_drop = 1.0 - lat_ratio
    if (
        s_delta >= -0.01
        and tok_ratio <= 1.15
        and (heavy_drop >= 0.12 or tok_drop >= 0.12 or lat_drop >= 0.12)
    ):
        priority = max(heavy_drop, tok_drop, lat_drop) * 0.8 + s_delta * 5.0
        return (
            True,
            f"efficiency_pareto_win (score {s_base:.3f}->{s_cand:.3f}, tok {-tok_drop*100:+.1f}%, heavy {-heavy_drop*100:+.1f}%, lat {-lat_drop*100:+.1f}%)",
            round(priority, 4),
        )

    return (
        False,
        f"no_pareto_gain (score {s_base:.3f}->{s_cand:.3f}, tok {(tok_ratio-1)*100:+.1f}%, lat {(lat_ratio-1)*100:+.1f}%)",
        0.0,
    )


def select_minibatch(
    train_tasks: list[dict[str, Any]],
    champ_train: dict[str, Any],
    minibatch_size: int,
) -> list[int]:
    """Deterministically select an error-weighted, stratified minibatch of task indices."""
    n = len(train_tasks)
    if minibatch_size <= 0 or minibatch_size >= n:
        return list(range(n))
    tasks = champ_train.get("tasks") or []
    if len(tasks) != n:
        step = max(1.0, n / minibatch_size)
        return sorted({min(n - 1, int(i * step)) for i in range(minibatch_size)})

    fail_quota = minibatch_size // 2 + (minibatch_size % 2)
    fail_indices = sorted(
        [i for i, t in enumerate(tasks) if not t.get("passed")],
        key=lambda i: (float(tasks[i].get("score", 0.0)), i),
    )
    pass_indices = [i for i, t in enumerate(tasks) if t.get("passed")]

    chosen: list[int] = fail_indices[:fail_quota]
    rem = minibatch_size - len(chosen)
    if rem > 0 and pass_indices:
        if len(pass_indices) <= rem:
            chosen.extend(pass_indices)
        else:
            stride = len(pass_indices) / rem
            for k in range(rem):
                idx = pass_indices[min(len(pass_indices) - 1, int(k * stride))]
                if idx not in chosen:
                    chosen.append(idx)
    if len(chosen) < minibatch_size:
        for i in range(n):
            if i not in chosen:
                chosen.append(i)
                if len(chosen) >= minibatch_size:
                    break
    return sorted(chosen[:minibatch_size])


def slice_eval_summary(full_eval: dict[str, Any], indices: list[int]) -> dict[str, Any]:
    """Compute an apples-to-apples eval summary on a subset of task indices from a full eval."""
    tasks = full_eval.get("tasks") or []
    sub = [tasks[i] for i in indices if 0 <= i < len(tasks)]
    n = len(sub)
    avg_score = round(sum(float(r["score"]) for r in sub) / n, 4) if n else 0.0
    pass_rate = round(sum(1 for r in sub if r["passed"]) / n, 4) if n else 0.0
    avg_lat = round(sum(float(r["latency_ms"]) for r in sub) / n, 2) if n else 0.0
    total_tokens = sum(int(r.get("total_tokens", 0)) for r in sub)
    any_cost = any(r.get("total_cost_usd") is not None for r in sub)
    total_cost_usd = (
        round(sum(float(r.get("total_cost_usd") or 0.0) for r in sub), 6) if any_cost else None
    )
    any_uncached_cost = any(r.get("total_uncached_cost_usd") is not None for r in sub)
    total_uncached_cost_usd = (
        round(sum(float(r.get("total_uncached_cost_usd") or 0.0) for r in sub), 6) if any_uncached_cost else None
    )
    tok_by_model: dict[str, int] = {}
    for r in sub:
        for mid, tok in (r.get("tokens_by_model") or {}).items():
            tok_by_model[mid] = tok_by_model.get(mid, 0) + int(tok)
    return {
        "genome_id": full_eval.get("genome_id"),
        "sample_size": n,
        "avg_score": avg_score,
        "pass_rate": pass_rate,
        "avg_latency_ms": avg_lat,
        "total_tokens": total_tokens,
        "total_cost_usd": total_cost_usd,
        "total_uncached_cost_usd": total_uncached_cost_usd,
        "tokens_by_model": tok_by_model,
        "tasks": sub,
    }


def passes_minibatch_gate(
    champ_slice: dict[str, Any],
    cand_mini: dict[str, Any],
    *,
    heavy_model: str | None = None,
) -> tuple[bool, str]:
    """Stage-1 cascade screening gate before paying for a full train evaluation."""
    s_base = float(champ_slice["avg_score"])
    s_cand = float(cand_mini["avg_score"])
    if s_cand < s_base - 0.02:
        return False, f"minibatch_pruned (score regressed {s_base:.3f} -> {s_cand:.3f})"

    tok_b = max(1, int(champ_slice["total_tokens"]))
    tok_c = max(1, int(cand_mini["total_tokens"]))
    tok_ratio = tok_c / tok_b
    lat_b = max(1.0, float(champ_slice["avg_latency_ms"]))
    lat_c = max(1.0, float(cand_mini["avg_latency_ms"]))
    tok_drop = (tok_b - tok_c) / tok_b
    lat_drop = (lat_b - lat_c) / lat_b
    cost_b, cost_c = _comparison_cost_pair(champ_slice, cand_mini)
    has_usd = cost_b is not None and cost_c is not None
    cost_ratio = (float(cost_c) / float(cost_b)) if has_usd else 1.0
    usd_drop = (1.0 - cost_ratio) if has_usd else 0.0

    if s_cand >= s_base + 0.01:
        if tok_ratio <= 2.2:
            return True, f"minibatch_pass (score promising {s_base:.3f} -> {s_cand:.3f}, tok {(tok_ratio-1)*100:+.1f}%)"
        return False, f"minibatch_pruned (token bloat tok {(tok_ratio-1)*100:+.1f}% despite score {s_base:.3f} -> {s_cand:.3f})"

    if s_cand < s_base - 0.005:
        return False, f"minibatch_pruned (score dipped {s_base:.3f} -> {s_cand:.3f})"

    ok_p, p_reason, _ = pareto_compare(champ_slice, cand_mini, heavy_model=heavy_model)
    if ok_p:
        return True, f"minibatch_pass ({p_reason})"

    if tok_ratio <= 1.25 and (not has_usd or cost_ratio <= 1.05):
        heavy_drop = 0.0
        if heavy_model:
            hb = int((champ_slice.get("tokens_by_model") or {}).get(heavy_model, 0))
            hc = int((cand_mini.get("tokens_by_model") or {}).get(heavy_model, 0))
            if hb > 0:
                heavy_drop = (hb - hc) / hb
        if usd_drop >= 0.12 or tok_drop >= 0.12 or heavy_drop >= 0.15 or lat_drop >= 0.15:
            return (
                True,
                f"minibatch_pass (efficiency promising: usd {-usd_drop*100:+.1f}%, tok {-tok_drop*100:+.1f}%, heavy {-heavy_drop*100:+.1f}%)",
            )

    return False, f"minibatch_pruned (score {s_base:.3f} -> {s_cand:.3f}, tok {(tok_ratio-1)*100:+.1f}%, no quality/efficiency promise)"


def _mutation_target_key(mutation: dict[str, Any] | None) -> tuple[str, str] | None:
    if not isinstance(mutation, dict):
        return None
    op = str(mutation.get("op", "")).strip()
    if op == "mutate_prompt":
        nid = str(mutation.get("node_id", "")).strip()
        return ("prompt", nid) if nid else None
    if op == "mutate_model_tier":
        nid = str(mutation.get("node_id", "")).strip()
        return ("tier", nid) if nid else None
    if op == "mutate_route":
        return ("route", "root")
    if op == "mutate_topology":
        nid = str(mutation.get("node_id", "")).strip()
        return ("topology", nid) if nid else None
    return None


def try_lineage_merge(
    parent_genome: TreeGenome,
    cand_a: TreeGenome,
    cand_b: TreeGenome,
    *,
    genome_id: str,
    generation: int,
    sample_task: dict[str, Any] | None = None,
) -> TreeGenome | None:
    """Zero-cost GEPA-style lineage-aware modular crossover for disjoint sibling mutations."""
    if cand_a.parent_id != parent_genome.genome_id or cand_b.parent_id != parent_genome.genome_id:
        return None
    mut_a = cand_a.mutation_applied
    mut_b = cand_b.mutation_applied
    key_a = _mutation_target_key(mut_a)
    key_b = _mutation_target_key(mut_b)
    if key_a is None or key_b is None or key_a == key_b:
        return None
    assert mut_a is not None and mut_b is not None
    if mut_a.get("op") == "mutate_topology" and mut_a.get("action") == "remove_node" and key_b[1] == key_a[1]:
        return None
    if mut_b.get("op") == "mutate_topology" and mut_b.get("action") == "remove_node" and key_a[1] == key_b[1]:
        return None
    try:
        merged = apply_genome_mutation(
            cand_a,
            mut_b,
            genome_id=genome_id,
            generation=generation,
            sample_task=sample_task,
        )
    except (ValueError, KeyError, TypeError):
        return None
    merged.parent_id = f"{cand_a.genome_id}+{cand_b.genome_id}"
    merged.mutation_applied = {
        "op": "merge_crossover",
        "parents": [cand_a.genome_id, cand_b.genome_id],
        "mutations": [dict(mut_a), dict(mut_b)],
    }
    return merged


def _frontier_cost_value(entry: dict[str, Any], cost_mode: str) -> float:
    if cost_mode == "uncached_usd" and isinstance(entry.get("train_uncached_cost_usd"), (int, float)):
        return float(entry["train_uncached_cost_usd"])
    if cost_mode in ("uncached_usd", "usd") and isinstance(entry.get("train_cost_usd"), (int, float)):
        return float(entry["train_cost_usd"])
    return float(entry.get("train_tokens", 0))


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if isinstance(a.get("train_uncached_cost_usd"), (int, float)) and isinstance(b.get("train_uncached_cost_usd"), (int, float)):
        cost_mode = "uncached_usd"
    elif isinstance(a.get("train_cost_usd"), (int, float)) and isinstance(b.get("train_cost_usd"), (int, float)):
        cost_mode = "usd"
    else:
        cost_mode = "tokens"
    sa, sb = float(a["train_score"]), float(b["train_score"])
    ca, cb = _frontier_cost_value(a, cost_mode), _frontier_cost_value(b, cost_mode)
    la, lb = float(a["train_latency_ms"]), float(b["train_latency_ms"])
    no_worse = sa >= sb and ca <= cb and la <= lb
    strictly_better = sa > sb or ca < cb or la < lb
    return no_worse and strictly_better


def update_pareto_frontier(frontier: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Maintain the non-dominated Pareto archive across (score↑, list-price cost/tokens↓, latency↓)."""
    pool = [e for e in frontier if e.get("genome_id") != entry.get("genome_id")]
    pool.append(entry)
    kept = [cand for i, cand in enumerate(pool) if not any(_dominates(other, cand) for j, other in enumerate(pool) if i != j)]
    if kept and all(isinstance(e.get("train_uncached_cost_usd"), (int, float)) for e in kept):
        sort_mode = "uncached_usd"
    elif kept and all(isinstance(e.get("train_cost_usd"), (int, float)) for e in kept):
        sort_mode = "usd"
    else:
        sort_mode = "tokens"
    kept.sort(key=lambda e: (-float(e["train_score"]), _frontier_cost_value(e, sort_mode), str(e["genome_id"])))
    return kept


def _make_frontier_entry(genome_id: str, generation: int, train_eval: dict[str, Any], mutation: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "genome_id": genome_id,
        "generation": generation,
        "train_score": float(train_eval["avg_score"]),
        "train_pass_rate": float(train_eval["pass_rate"]),
        "train_tokens": int(train_eval["total_tokens"]),
        "train_cost_usd": train_eval.get("total_cost_usd"),
        "train_uncached_cost_usd": train_eval.get("total_uncached_cost_usd"),
        "train_latency_ms": float(train_eval["avg_latency_ms"]),
        "mutation": mutation,
    }
