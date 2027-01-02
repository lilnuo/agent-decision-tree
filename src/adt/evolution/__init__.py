"""Self-evolving decision-tree engine, immutable benchmarks, no-fabrication comparator, and Experience Log."""

from adt.evolution.experience import ExperienceEntry, ExperienceLog
from adt.evolution.genome import TreeGenome, apply_genome_mutation, validate_genome
from adt.evolution.mutator import LLMMutator
from adt.evolution.pareto import (
    pareto_compare,
    parse_tier_prices,
    passes_minibatch_gate,
    select_minibatch,
    try_lineage_merge,
    update_pareto_frontier,
)
from adt.evolution.report import render_evolution_report
from adt.evolution.runner import run_evolution_loop

__all__ = [
    "ExperienceEntry",
    "ExperienceLog",
    "LLMMutator",
    "TreeGenome",
    "apply_genome_mutation",
    "pareto_compare",
    "parse_tier_prices",
    "passes_minibatch_gate",
    "render_evolution_report",
    "run_evolution_loop",
    "select_minibatch",
    "try_lineage_merge",
    "update_pareto_frontier",
    "validate_genome",
]
