"""Self-evolving decision-tree engine, immutable benchmarks, no-fabrication comparator, and Experience Log."""

from adt.evolution.auto_evolve import (
    TreeGenome,
    apply_genome_mutation,
    pareto_compare,
    parse_tier_prices,
    render_evolution_report,
    run_evolution_loop,
    validate_genome,
)
from adt.evolution.experience import ExperienceEntry, ExperienceLog

__all__ = [
    "ExperienceEntry",
    "ExperienceLog",
    "TreeGenome",
    "apply_genome_mutation",
    "pareto_compare",
    "parse_tier_prices",
    "render_evolution_report",
    "run_evolution_loop",
    "validate_genome",
]
