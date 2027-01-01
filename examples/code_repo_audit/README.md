# Example #2: Tool-Augmented Code Repository Audit (`code_repo_audit`)

This example demonstrates using `agent-decision-tree` with built-in fail-closed repository inspection tools (`list_dir`, `scan_manifests`, `detect_entrypoints`, `read_file`, `search_code`, `git_diff`, `run_tests`), `ArtifactManager` offloading, and MCP stdio server integration (`adt serve-mcp`).

- **Tree config**: [`../../config/tree.yaml`](../../config/tree.yaml)
- **Specialist prompts**: [`../../prompts/`](../../prompts/)
- **Live A/B & Tiered Pareto benchmark**: [`../../benchmarks/m2_real_e2e_v1.json`](../../benchmarks/m2_real_e2e_v1.json)
- **4-Way Live Pareto Report**: [`../../records/comparisons/m2-live-4way-pareto-gpt63-tiered.md`](../../records/comparisons/m2-live-4way-pareto-gpt63-tiered.md)

## Quick Run

```bash
# Local zero-API deterministic run
adt run --goal "Analyze CLI entrypoints and module boundaries" --repo . --executor local

# Live tiered mixed-model benchmark
PYTHONPATH=src python3 scripts/run_m2_deepseek_ab.py --mode live \
  --model-fast gpt-6-sol --model-balanced gpt-6.2-sol --model-strong gpt-6.3-astra
```
