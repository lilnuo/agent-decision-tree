"""Markdown EVOLUTION_REPORT.md renderer with Mermaid lineage graph and unified diffs."""

from __future__ import annotations

import json
import re
from typing import Any


def _sanitize_mermaid_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


def _format_dual_usd(uncached: float | None, billed: float | None) -> str:
    """Format cache-free list-price USD alongside billed cached USD when they differ."""
    if uncached is not None and billed is not None and abs(uncached - billed) >= 0.00001:
        return f"${uncached:.5f} (billed ${billed:.5f})"
    if billed is not None:
        return f"${billed:.5f}"
    if uncached is not None:
        return f"${uncached:.5f}"
    return "N/A"


def render_evolution_report(lineage: dict[str, Any]) -> str:
    """Render publication-grade EVOLUTION_REPORT.md with Mermaid lineage tree, Train/Held-Out table, and diffs."""
    champs = lineage["champion_history"]
    events = lineage["all_candidates"]
    heavy = lineage.get("heavy_model")

    lines = [
        f"# Self-Evolving Decision Tree Report — `{lineage['task_name']}`",
        "",
        f"> **Run Mode**: `{lineage['mode']}` · **Timestamp**: `{lineage['timestamp']}` · "
        f"**Generations**: `{lineage['generations']}` · **Train/Held-Out Split**: `{lineage['train_size']} / {lineage['test_size']}`",
        f"> **Tier Models**: `{json.dumps(lineage['tier_models'], ensure_ascii=False)}` · **Mutator Model**: `{lineage['mutator_model']}`",
        "> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.",
        "",
        "## 1. Champion Evolution Curve (`Gen 0 → Gen K`)",
        "",
        "| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Model Tokens | Mutation Applied | Overfit Check |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |",
    ]
    for idx, ch in enumerate(champs):
        tr = ch["train_summary"]
        te = ch["test_summary"]
        tot_tok = tr["total_tokens"] + te["total_tokens"]
        has_ch_cost = tr.get("total_cost_usd") is not None or te.get("total_cost_usd") is not None
        billed_sum = (float(tr.get("total_cost_usd") or 0.0) + float(te.get("total_cost_usd") or 0.0)) if has_ch_cost else None
        has_ch_uncached = (
            tr.get("total_uncached_cost_usd") is not None or te.get("total_uncached_cost_usd") is not None
        )
        uncached_sum = (
            (float(tr.get("total_uncached_cost_usd") or 0.0) + float(te.get("total_uncached_cost_usd") or 0.0))
            if has_ch_uncached
            else None
        )
        cost_str = _format_dual_usd(uncached_sum, billed_sum)
        heavy_tok = (
            int((tr.get("tokens_by_model") or {}).get(heavy, 0)) + int((te.get("tokens_by_model") or {}).get(heavy, 0))
            if heavy
            else None
        )
        mut = ch.get("mutation")
        prev_champ_id = champs[idx - 1]["genome_id"] if idx > 0 else None
        parent_id = str(ch.get("parent_id") or "")
        if not mut:
            mut_desc = "Initial baseline (`Gen 0`)"
        else:
            detail = str(mut.get("node_id") or mut.get("action") or "route")
            if parent_id and "+" not in parent_id and prev_champ_id and parent_id != prev_champ_id:
                detail = f"{detail}; via `{parent_id}`"
            mut_desc = f"`{mut.get('op')}` ({detail})"
        overfit_tag = "⚠️ OVERFIT_WARNING" if ch.get("overfit_warning") else "OK"
        lines.append(
            f"| Gen {ch['generation']} | `{ch['genome_id']}` | "
            f"{tr['avg_score']*100:.1f}% / {tr['pass_rate']*100:.1f}% | "
            f"**{te['avg_score']*100:.1f}% / {te['pass_rate']*100:.1f}%** | "
            f"{te['avg_latency_ms']:.0f} ms | {tot_tok} | {cost_str} | "
            f"{heavy_tok if heavy_tok is not None else 'N/A'} | {mut_desc} | {overfit_tag} |"
        )

    lines.extend(["", "## 2. Evolutionary Lineage Graph (Mermaid)", "", "```mermaid", "flowchart TD"])
    gen0 = champs[0]
    lines.append(
        f'    {gen0["genome_id"].replace("-", "_")}["Gen 0 Baseline<br/>Test: {gen0["test_summary"]["avg_score"]*100:.1f}% | Train: {gen0["train_summary"]["avg_score"]*100:.1f}%"]'
    )
    for ev in events:
        nid = _sanitize_mermaid_id(ev["genome_id"])
        raw_pid = str(ev.get("parent_id", ""))
        pids = [_sanitize_mermaid_id(p) for p in raw_pid.split("+") if p]
        op = (ev.get("mutation") or {}).get("op", "invalid")
        if ev["status"] == "promoted":
            te_sc = ev.get("test_score")
            te_str = f"Test: {te_sc*100:.1f}%" if te_sc is not None else ""
            lines.append(
                f'    {nid}["PROMOTED {ev["genome_id"]}<br/>{op} | Train: {ev["train_score"]*100:.1f}% {te_str}"]'
            )
            edge_label = "MERGE" if op == "merge_crossover" else "WIN"
            for pid in pids:
                lines.append(f'    {pid} -->|"{edge_label}"| {nid}')
        elif ev["status"] == "rolled_back":
            lines.append(
                f'    {nid}["ROLLED BACK {ev["genome_id"]}<br/>{op} | Train: {ev["train_score"]*100:.1f}%"]'
            )
            for pid in pids:
                lines.append(f'    {pid} -.->|"reject"| {nid}')
        elif ev["status"] == "pruned_minibatch":
            lines.append(
                f'    {nid}["PRUNED {ev["genome_id"]}<br/>{op} | Mini: {ev["train_score"]*100:.1f}%"]'
            )
            for pid in pids:
                lines.append(f'    {pid} -.->|"minibatch"| {nid}')
        else:
            lines.append(f'    {nid}["INVALID {ev["genome_id"]}<br/>{op}"]')
            for pid in pids:
                lines.append(f'    {pid} -.->|"invalid"| {nid}')
    lines.append("```")

    lines.extend(["", "## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)", ""])
    promoted_entries = [(idx, c) for idx, c in enumerate(champs) if c["generation"] > 0]
    if not promoted_entries:
        lines.append("_No candidate surpassed Gen 0 under Pareto guardrails in this run._")
    for idx, ch in promoted_entries:
        prev_champ_id = champs[idx - 1]["genome_id"] if idx > 0 else None
        parent_id = str(ch.get("parent_id") or "")
        lines.append(f"### Gen {ch['generation']} (`{ch['genome_id']}`)")
        if parent_id and "+" not in parent_id and prev_champ_id and parent_id != prev_champ_id:
            lines.append(f"- **Lineage Parent**: `{parent_id}` (frontier switch from `{prev_champ_id}`)")
        lines.append(f"- **Hypothesis**: {ch.get('hypothesis', '')}")
        lines.append(f"- **Selection Reason**: `{ch.get('selection_reason', '')}`")
        lines.append(f"- **Train → Held-Out Test**: `{ch['train_summary']['avg_score']*100:.1f}%` → **`{ch['test_summary']['avg_score']*100:.1f}%`**")
        if ch.get("diff"):
            lines.extend(["", "```diff", ch["diff"], "```", ""])

    lines.extend(["## 4. Rolled-Back / Rejected Mutations (Experience Memory)", ""])
    rejected = [e for e in events if e["status"] != "promoted"]
    if not rejected:
        lines.append("_None._")
    else:
        for r in rejected:
            lines.append(f"- `{r['genome_id']}` (`{r['status']}`): {r.get('reason', '')}")

    frontier = lineage.get("pareto_frontier") or []
    lines.extend(["", "## 5. Pareto Frontier & Evolution Efficiency", ""])
    lines.append(
        f"- **Minibatch Cascade**: `size={lineage.get('minibatch_size', 0)}` · `pruned={lineage.get('minibatch_pruned_count', 0)}`  \n"
        f"- **Lineage Merges**: `attempted={lineage.get('merges_attempted', 0)}` · `promoted={lineage.get('merges_promoted', 0)}`  \n"
        f"- **Active Pareto Frontier**: `entries={len(frontier)}` · `parent_switches={lineage.get('frontier_parent_switches', 0)}`  \n"
        f"- **Budget Fuse**: `spent=${float(lineage.get('cumulative_cost_usd') or 0.0):.5f}` · `exhausted={bool(lineage.get('budget_exhausted', False))}`"
    )
    if frontier:
        lines.extend(
            [
                "",
                "| Genome ID | Gen | Train Score / Pass | Train Tokens | Train Cost (USD) | Avg Latency |",
                "| :--- | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for fe in frontier:
            fe_billed = float(fe["train_cost_usd"]) if isinstance(fe.get("train_cost_usd"), (int, float)) else None
            fe_uncached = (
                float(fe["train_uncached_cost_usd"])
                if isinstance(fe.get("train_uncached_cost_usd"), (int, float))
                else None
            )
            fcost = _format_dual_usd(fe_uncached, fe_billed)
            lines.append(
                f"| `{fe['genome_id']}` | Gen {fe['generation']} | "
                f"{fe['train_score']*100:.1f}% / {fe['train_pass_rate']*100:.1f}% | "
                f"{fe['train_tokens']} | {fcost} | {fe['train_latency_ms']:.0f} ms |"
            )

    return "\n".join(lines) + "\n"
