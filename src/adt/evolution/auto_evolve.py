"""Backward-compatible facade for the modular self-evolving decision-tree engine (v0.10.0).

Zero external dependencies (Python 3.10+ stdlib only).

Implementation lives in focused submodules:
  - `adt.evolution.genome`: TreeGenome, validation, YAML/prompt mutation operators, dataset/evaluator loaders.
  - `adt.evolution.pareto`: cache-aware USD pricing, Pareto comparison, minibatch cascade, lineage merge, frontier archive.
  - `adt.evolution.mutator`: LLMMutator with per-node trace credit assignment and Pareto inspirations.
  - `adt.evolution.report`: Markdown EVOLUTION_REPORT.md renderer with Mermaid lineage graph and unified diffs.
  - `adt.evolution.runner`: async evaluation and multi-generation evolution loop orchestration.
"""

from __future__ import annotations

from adt.evolution.genome import (
    VALID_MUTATION_OPS,
    VALID_TIERS,
    TreeGenome,
    _bump_yaml_version,
    _extract_node_tiers,
    _remove_yaml_sequence_child,
    _set_yaml_node_field,
    apply_genome_mutation,
    load_evaluator_fn,
    load_jsonl,
    validate_genome,
)
from adt.evolution.mutator import LLMMutator
from adt.evolution.pareto import (
    _compute_trace_cost_usd,
    _dominates,
    _frontier_cost_value,
    _make_frontier_entry,
    _mutation_target_key,
    pareto_compare,
    parse_tier_prices,
    passes_minibatch_gate,
    select_minibatch,
    slice_eval_summary,
    try_lineage_merge,
    update_pareto_frontier,
)
from adt.evolution.report import _sanitize_mermaid_id, render_evolution_report
from adt.evolution.runner import _now_iso, evaluate_genome_on_split, run_evolution_loop

__all__ = [
    "LLMMutator",
    "TreeGenome",
    "VALID_MUTATION_OPS",
    "VALID_TIERS",
    "apply_genome_mutation",
    "evaluate_genome_on_split",
    "load_evaluator_fn",
    "load_jsonl",
    "pareto_compare",
    "parse_tier_prices",
    "passes_minibatch_gate",
    "render_evolution_report",
    "run_evolution_loop",
    "select_minibatch",
    "slice_eval_summary",
    "try_lineage_merge",
    "update_pareto_frontier",
    "validate_genome",
]
