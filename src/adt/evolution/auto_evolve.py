"""Autonomous LLM-Driven Self-Evolving Decision Tree Engine (v0.9.0).

Zero external dependencies (Python 3.10+ stdlib only).

Core Guarantees:
  1. Domain-Agnostic Genome: `TreeGenome = tree.yaml + prompts/*.md` (works for any task + custom evaluator.py).
  2. Four Atomic Mutation Operators:
       - `mutate_prompt`: rewrite or refine a specialist node's Markdown SOP based on train failure traces.
       - `mutate_route`: add, replace, or remove routing expressions in `root.fast_rules` / `root.branches`.
       - `mutate_model_tier`: promote/demote a node's `model_tier` (`fast` / `balanced` / `strong`) for Pareto cost/speed.
       - `mutate_topology`: add/update a node's `condition` (pruning) or remove a redundant node from a sequence.
  3. Strict Anti-Overfit Split: LLM Mutator ONLY sees `train.jsonl` errors + hotspots + `experience_log`;
     `test.jsonl` (held-out) is NEVER exposed to the Mutator and solely measures real generalization.
  4. Pareto Selection & Lineage: promotes candidates only on verified train quality/efficiency gain,
     rolls back regressions into `experience_log.jsonl`, flags `OVERFIT_WARNING` if train rises while held-out drops,
     and emits `lineage.json` + Mermaid lineage graph + unified diffs in `EVOLUTION_REPORT.md`.
"""

from __future__ import annotations

import ast
import asyncio
import difflib
import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adt.engine.artifacts import atomic_write_text
from adt.engine.state import TaskState
from adt.engine.tree_engine import BehaviorTreeEngine, infer_signals
from adt.executors.base import NodeExecutor
from adt.executors.openai_compat import OpenAICompatExecutor, _extract_usage, parse_llm_json
from adt.gateway.router import GatewayRouter
from adt.utils.expr import eval_condition
from adt.utils.paths import build_ssl_context
from adt.utils.yaml_loader import load_yaml_text

VALID_TIERS = {"fast", "balanced", "strong"}
VALID_MUTATION_OPS = {"mutate_prompt", "mutate_route", "mutate_model_tier", "mutate_topology"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class TreeGenome:
    """Serializable, diffable snapshot of a decision tree (tree.yaml + prompts/*.md)."""

    genome_id: str
    generation: int
    tree_yaml: str
    prompts: dict[str, str]
    parent_id: str | None = None
    mutation_applied: dict[str, Any] | None = None

    @classmethod
    def load(cls, task_dir: str | Path, genome_id: str = "gen-0", generation: int = 0) -> "TreeGenome":
        root = Path(task_dir).resolve()
        tree_file = root / "tree.yaml"
        if not tree_file.is_file():
            raise FileNotFoundError(f"Missing tree.yaml in task directory: {root}")
        tree_yaml = tree_file.read_text(encoding="utf-8")
        prompts: dict[str, str] = {}
        prompts_dir = root / "prompts"
        if prompts_dir.is_dir():
            for p in sorted(prompts_dir.glob("*.md")):
                prompts[p.stem] = p.read_text(encoding="utf-8")
        return cls(
            genome_id=genome_id,
            generation=generation,
            tree_yaml=tree_yaml,
            prompts=prompts,
            parent_id=None,
            mutation_applied=None,
        )

    def materialize(self, target_dir: str | Path) -> Path:
        dest = Path(target_dir)
        dest.mkdir(parents=True, exist_ok=True)
        atomic_write_text(dest / "tree.yaml", self.tree_yaml)
        pdir = dest / "prompts"
        pdir.mkdir(parents=True, exist_ok=True)
        # Clear stale prompts not in this genome
        for existing in pdir.glob("*.md"):
            if existing.stem not in self.prompts:
                existing.unlink()
        for node_id, text in sorted(self.prompts.items()):
            atomic_write_text(pdir / f"{node_id}.md", text.rstrip() + "\n")
        return dest

    def unified_diff(self, parent: "TreeGenome") -> str:
        chunks: list[str] = []
        if parent.tree_yaml != self.tree_yaml:
            diff_lines = list(
                difflib.unified_diff(
                    parent.tree_yaml.splitlines(keepends=True),
                    self.tree_yaml.splitlines(keepends=True),
                    fromfile=f"{parent.genome_id}/tree.yaml",
                    tofile=f"{self.genome_id}/tree.yaml",
                    n=2,
                )
            )
            chunks.append("".join(diff_lines))
        all_prompt_keys = sorted(set(parent.prompts.keys()) | set(self.prompts.keys()))
        for key in all_prompt_keys:
            old_p = parent.prompts.get(key, "")
            new_p = self.prompts.get(key, "")
            if old_p != new_p:
                diff_lines = list(
                    difflib.unified_diff(
                        old_p.splitlines(keepends=True),
                        new_p.splitlines(keepends=True),
                        fromfile=f"{parent.genome_id}/prompts/{key}.md",
                        tofile=f"{self.genome_id}/prompts/{key}.md",
                        n=2,
                    )
                )
                chunks.append("".join(diff_lines))
        return "\n".join(c.rstrip() for c in chunks if c.strip())


def validate_genome(genome: TreeGenome, sample_task: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Strictly validate YAML syntax, referenced route targets, and AST condition safety."""
    try:
        cfg = load_yaml_text(genome.tree_yaml)
    except Exception as exc:
        return False, f"YAML parse error: {exc}"
    if not isinstance(cfg, dict):
        return False, "tree.yaml must parse to a mapping"

    root = cfg.get("root")
    branches = cfg.get("branches")
    fast_paths = cfg.get("fast_paths") or {}
    if not isinstance(root, dict) or not isinstance(branches, dict) or not branches:
        return False, "tree.yaml must declare 'root' and non-empty 'branches'"

    sample_ctx = infer_signals(sample_task or {"user_goal": "sample test task"})
    esc_sample_ctx = {
        **sample_ctx,
        "status": "ok",
        "confidence": 0.9,
        "has_data": True,
        "needs_escalation": False,
        "summary_len": 40,
    }

    def _check_expr(expr: Any, label: str, ctx_override: dict[str, Any] | None = None) -> str | None:
        if expr is None or str(expr).strip() in ("", "always"):
            return None
        try:
            ast.parse(str(expr), mode="eval")
            eval_condition(str(expr), ctx_override if ctx_override is not None else sample_ctx)
        except Exception as exc:
            return f"Invalid condition in {label} ({expr!r}): {exc}"
        return None

    for idx, rule in enumerate(root.get("fast_rules") or []):
        if not isinstance(rule, dict):
            return False, f"fast_rules[{idx}] must be a dict"
        target = str(rule.get("target", ""))
        if target not in fast_paths:
            return False, f"fast_rules[{idx}] target {target!r} not in fast_paths"
        err = _check_expr(rule.get("match"), f"fast_rules[{idx}]")
        if err:
            return False, err

    for idx, br in enumerate(root.get("branches") or []):
        if not isinstance(br, dict):
            return False, f"root.branches[{idx}] must be a dict"
        target = str(br.get("target", ""))
        if target not in branches:
            return False, f"root.branches[{idx}] target {target!r} not in branches"
        err = _check_expr(br.get("condition"), f"root.branches[{idx}]")
        if err:
            return False, err

    def _walk_node(node: Any, path: str) -> str | None:
        if not isinstance(node, dict):
            return f"{path} must be a dict"
        err = _check_expr(node.get("condition"), path)
        if err:
            return err
        tier = node.get("model_tier")
        if tier is not None and str(tier) not in VALID_TIERS:
            return f"{path} invalid model_tier: {tier!r}"
        esc_tier = node.get("escalate_to_tier")
        if esc_tier is not None and str(esc_tier) not in VALID_TIERS:
            return f"{path} invalid escalate_to_tier: {esc_tier!r}"
        esc_err = _check_expr(node.get("escalate_when"), f"{path}.escalate_when", ctx_override=esc_sample_ctx)
        if esc_err:
            return esc_err
        ntype = str(node.get("type", "agent"))
        if ntype in ("sequence", "parallel", "fallback"):
            children = node.get("children")
            if not isinstance(children, list) or not children:
                return f"{path} ({ntype}) must have non-empty children"
            for i, ch in enumerate(children):
                cerr = _walk_node(ch, f"{path}.children[{i}]")
                if cerr:
                    return cerr
        return None

    for k, node in fast_paths.items():
        err = _walk_node(node, f"fast_paths.{k}")
        if err:
            return False, err
    for k, node in branches.items():
        err = _walk_node(node, f"branches.{k}")
        if err:
            return False, err

    return True, "ok"


def _set_yaml_node_field(yaml_text: str, node_id: str, field_name: str, new_value: str) -> str:
    """Update or insert a scalar field inside a specific node block (either fast_paths/<id> or `- id: "<id>"`)."""
    lines = yaml_text.splitlines()
    # Pattern A: sequence child `- id: "node_id"` or `id: "node_id"`
    pat_child = re.compile(rf'^(\s*-\s*)id:\s*["\']?{re.escape(node_id)}["\']?\s*$')
    # Pattern B: mapping key `node_id:` under fast_paths or branches
    pat_key = re.compile(rf'^(\s*){re.escape(node_id)}:\s*$')

    start_idx = None
    block_indent = None
    field_indent = None

    for i, line in enumerate(lines):
        m_ch = pat_child.match(line)
        if m_ch:
            start_idx = i
            block_indent = len(m_ch.group(1)) - 2  # indent of `-`
            field_indent = len(m_ch.group(1))      # indent of `id:`
            break
        m_k = pat_key.match(line)
        if m_k and i > 0:
            start_idx = i
            block_indent = len(m_k.group(1))
            field_indent = block_indent + 2
            break

    if start_idx is None or block_indent is None or field_indent is None:
        raise ValueError(f"Node '{node_id}' not found in tree.yaml")

    end_idx = len(lines)
    for j in range(start_idx + 1, len(lines)):
        raw = lines[j]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cur_indent = len(raw) - len(raw.lstrip(" "))
        if cur_indent <= block_indent:
            end_idx = j
            break

    field_pat = re.compile(rf'^(\s*{re.escape(field_name)}:\s*)(.+)$')
    for j in range(start_idx + 1, end_idx):
        m = field_pat.match(lines[j])
        if m:
            lines[j] = f"{m.group(1)}{new_value}"
            return "\n".join(lines) + "\n"

    # Field didn't exist inside node block -> insert right after header line
    pad = " " * field_indent
    lines.insert(start_idx + 1, f"{pad}{field_name}: {new_value}")
    return "\n".join(lines) + "\n"


def _remove_yaml_sequence_child(yaml_text: str, node_id: str) -> str:
    """Remove a `- id: "<node_id>"` child block from a sequence in tree.yaml."""
    lines = yaml_text.splitlines()
    pat_child = re.compile(rf'^(\s*)-\s+id:\s*["\']?{re.escape(node_id)}["\']?\s*$')
    start_idx = None
    dash_indent = None
    for i, line in enumerate(lines):
        m = pat_child.match(line)
        if m:
            start_idx = i
            dash_indent = len(m.group(1))
            break
    if start_idx is None or dash_indent is None:
        raise ValueError(f"Sequence child '{node_id}' not found in tree.yaml")

    end_idx = len(lines)
    for j in range(start_idx + 1, len(lines)):
        raw = lines[j]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cur_indent = len(raw) - len(raw.lstrip(" "))
        if cur_indent <= dash_indent:
            end_idx = j
            break

    new_lines = lines[:start_idx] + lines[end_idx:]
    return "\n".join(new_lines) + "\n"


def _bump_yaml_version(yaml_text: str, new_version: str, parent_version: str) -> str:
    lines = yaml_text.splitlines()
    out: list[str] = []
    saw_ver = False
    saw_parent = False
    for line in lines:
        if not saw_ver and re.match(r"^version:\s*", line):
            out.append(f'version: "{new_version}"')
            saw_ver = True
        elif not saw_parent and re.match(r"^parent_version:\s*", line):
            out.append(f'parent_version: "{parent_version}"')
            saw_parent = True
        else:
            out.append(line)
    if not saw_ver:
        out.insert(0, f'version: "{new_version}"')
    return "\n".join(out) + "\n"


def apply_genome_mutation(
    parent: TreeGenome,
    mutation: dict[str, Any],
    *,
    genome_id: str,
    generation: int,
    sample_task: dict[str, Any] | None = None,
) -> TreeGenome:
    """Apply one atomic mutation operator to a TreeGenome and strictly validate the child."""
    op = str(mutation.get("op", "")).strip()
    if op not in VALID_MUTATION_OPS:
        raise ValueError(f"Unsupported mutation op: {op!r} (allowed: {sorted(VALID_MUTATION_OPS)})")

    new_yaml = parent.tree_yaml
    new_prompts = dict(parent.prompts)

    if op == "mutate_prompt":
        node_id = str(mutation.get("node_id", "")).strip()
        new_prompt = str(mutation.get("new_prompt", "")).strip()
        if not node_id or not re.match(r"^[A-Za-z0-9_-]+$", node_id):
            raise ValueError(f"Invalid node_id for mutate_prompt: {node_id!r}")
        if not new_prompt or len(new_prompt) > 4500:
            raise ValueError("new_prompt must be non-empty and <= 4500 chars")
        new_prompts[node_id] = new_prompt + "\n"

    elif op == "mutate_model_tier":
        node_id = str(mutation.get("node_id", "")).strip()
        new_tier = str(mutation.get("new_tier", "")).strip()
        if new_tier not in VALID_TIERS:
            raise ValueError(f"Invalid new_tier: {new_tier!r}")
        new_yaml = _set_yaml_node_field(new_yaml, node_id, "model_tier", json.dumps(new_tier))
        esc_tier = mutation.get("escalate_to_tier")
        if esc_tier is not None:
            esc_tier_s = str(esc_tier).strip()
            if esc_tier_s not in VALID_TIERS:
                raise ValueError(f"Invalid escalate_to_tier: {esc_tier_s!r}")
            new_yaml = _set_yaml_node_field(new_yaml, node_id, "escalate_to_tier", json.dumps(esc_tier_s))
        esc_when = mutation.get("escalate_when")
        if esc_when is not None:
            esc_when_s = str(esc_when).strip()
            if not esc_when_s:
                raise ValueError("escalate_when must be non-empty when provided")
            new_yaml = _set_yaml_node_field(new_yaml, node_id, "escalate_when", json.dumps(esc_when_s, ensure_ascii=False))

    elif op == "mutate_route":
        action = str(mutation.get("action", "")).strip()
        if action == "replace_fast_rule":
            old_match = str(mutation.get("old_match", ""))
            new_match = str(mutation.get("new_match", ""))
            if not old_match or not new_match:
                raise ValueError("replace_fast_rule requires old_match and new_match")
            replaced = False
            for quote in ('"', "'"):
                needle = f"match: {quote}{old_match}{quote}"
                if needle in new_yaml:
                    new_yaml = new_yaml.replace(needle, f"match: {json.dumps(new_match, ensure_ascii=False)}", 1)
                    replaced = True
                    break
            if not replaced:
                raise ValueError(f"fast_rule match not found: {old_match!r}")
        elif action == "add_fast_rule":
            match_expr = str(mutation.get("match", "")).strip()
            target = str(mutation.get("target", "")).strip()
            if not match_expr or not target:
                raise ValueError("add_fast_rule requires match and target")
            lines = new_yaml.splitlines()
            inserted = False
            for i, line in enumerate(lines):
                if re.match(r"^\s*fast_rules:\s*$", line):
                    indent = len(line) - len(line.lstrip(" ")) + 2
                    pad = " " * indent
                    lines.insert(i + 1, f"{pad}- match: {json.dumps(match_expr, ensure_ascii=False)}")
                    lines.insert(i + 2, f'{pad}  target: "{target}"')
                    inserted = True
                    break
                if re.match(r"^\s*fast_rules:\s*\[\s*\]\s*$", line):
                    indent = len(line) - len(line.lstrip(" "))
                    pad = " " * (indent + 2)
                    lines[i] = " " * indent + "fast_rules:"
                    lines.insert(i + 1, f"{pad}- match: {json.dumps(match_expr, ensure_ascii=False)}")
                    lines.insert(i + 2, f'{pad}  target: "{target}"')
                    inserted = True
                    break
            if not inserted:
                raise ValueError("Could not locate 'fast_rules:' in tree.yaml")
            new_yaml = "\n".join(lines) + "\n"
        elif action == "replace_branch_condition":
            old_cond = str(mutation.get("old_condition", ""))
            new_cond = str(mutation.get("new_condition", ""))
            if not old_cond or not new_cond:
                raise ValueError("replace_branch_condition requires old_condition and new_condition")
            replaced = False
            for quote in ('"', "'"):
                needle = f"condition: {quote}{old_cond}{quote}"
                if needle in new_yaml:
                    new_yaml = new_yaml.replace(needle, f"condition: {json.dumps(new_cond, ensure_ascii=False)}", 1)
                    replaced = True
                    break
            if not replaced:
                raise ValueError(f"branch condition not found: {old_cond!r}")
        else:
            raise ValueError(f"Unsupported mutate_route action: {action!r}")

    elif op == "mutate_topology":
        action = str(mutation.get("action", "")).strip()
        node_id = str(mutation.get("node_id", "")).strip()
        if action == "set_node_condition":
            cond = str(mutation.get("condition", "")).strip()
            if not node_id or not cond:
                raise ValueError("set_node_condition requires node_id and condition")
            new_yaml = _set_yaml_node_field(new_yaml, node_id, "condition", json.dumps(cond, ensure_ascii=False))
        elif action == "remove_node":
            if not node_id:
                raise ValueError("remove_node requires node_id")
            new_yaml = _remove_yaml_sequence_child(new_yaml, node_id)
        else:
            raise ValueError(f"Unsupported mutate_topology action: {action!r}")

    new_yaml = _bump_yaml_version(new_yaml, new_version=genome_id, parent_version=parent.genome_id)
    child = TreeGenome(
        genome_id=genome_id,
        generation=generation,
        tree_yaml=new_yaml,
        prompts=new_prompts,
        parent_id=parent.genome_id,
        mutation_applied=dict(mutation),
    )
    ok, reason = validate_genome(child, sample_task=sample_task)
    if not ok:
        raise ValueError(f"Invalid mutated genome: {reason}")
    return child


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s:
            items.append(json.loads(s))
    return items


def load_evaluator_fn(evaluator_path: str | Path) -> Callable[[dict[str, Any], TaskState], dict[str, Any]]:
    p = Path(evaluator_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Missing evaluator.py: {p}")
    mod_name = f"adt_task_eval_{abs(hash(str(p)))}"
    spec = importlib.util.spec_from_file_location(mod_name, str(p))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load evaluator module from {p}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    fn = getattr(module, "evaluate", None)
    if not callable(fn):
        raise AttributeError(f"evaluator.py at {p} must define callable evaluate(task, state)")
    return fn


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


def _extract_node_tiers(tree_yaml: str) -> dict[str, str]:
    """Map every agent node ID in tree.yaml to its declared model_tier (default: 'strong')."""
    tiers: dict[str, str] = {}
    try:
        cfg = load_yaml_text(tree_yaml)
    except Exception:
        return tiers
    if not isinstance(cfg, dict):
        return tiers

    def _walk(node: Any, fallback_id: str | None = None) -> None:
        if not isinstance(node, dict):
            return
        nid = str(node.get("id") or fallback_id or "").strip()
        ntype = str(node.get("type", "agent"))
        if ntype == "agent" and nid:
            tiers[nid] = str(node.get("model_tier") or "strong")
        for ch in node.get("children") or []:
            _walk(ch)

    for k, node in (cfg.get("fast_paths") or {}).items():
        _walk(node, fallback_id=str(k))
    for k, node in (cfg.get("branches") or {}).items():
        _walk(node, fallback_id=str(k))
    return tiers


def _compute_trace_cost_usd(
    trace: Any,
    *,
    tier_prices: dict[str, tuple[float, ...]] | None = None,
    model_prices: dict[str, tuple[float, ...]] | None = None,
    node_tiers: dict[str, str] | None = None,
) -> float | None:
    """Resolve cache-aware USD cost for a single NodeTrace (GatewayRouter cost first, then price-map fallback)."""
    est = getattr(trace, "estimated_cost_usd", None)
    if est is not None:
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
        return None
    in_per_1m, out_per_1m = pair[0], pair[1]
    cached_per_1m = pair[2] if len(pair) >= 3 else in_per_1m
    prompt_tok = getattr(trace, "prompt_tokens", None)
    comp_tok = getattr(trace, "completion_tokens", None)
    if prompt_tok is not None or comp_tok is not None:
        p_tok = max(0, int(prompt_tok or 0))
        c_tok = max(0, min(p_tok, int(getattr(trace, "cached_tokens", None) or 0)))
        uncached_p = p_tok - c_tok
        return (uncached_p * in_per_1m + c_tok * cached_per_1m + max(0, int(comp_tok or 0)) * out_per_1m) / 1_000_000.0
    total_tok = getattr(trace, "tokens_used", None)
    if total_tok is not None:
        return (int(total_tok) * ((in_per_1m + out_per_1m) / 2.0)) / 1_000_000.0
    return None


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
            task_cost_usd = 0.0
            has_cost = False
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
                    mid = str(tr.provider_id or "unknown")
                    node_stats.append(
                        {
                            "node_id": tr.node_id,
                            "status": tr.status,
                            "latency_ms": tr.latency_ms,
                            "tokens": tr.tokens_used or 0,
                            "provider_id": tr.provider_id,
                            "cost_usd": round(tr_cost, 8) if tr_cost is not None else None,
                        }
                    )
                    if tr.tokens_used:
                        tokens_by_model[mid] = tokens_by_model.get(mid, 0) + int(tr.tokens_used)
                    if tr_cost is not None:
                        has_cost = True
                        task_cost_usd += tr_cost
                        cost_by_model[mid] = cost_by_model.get(mid, 0.0) + tr_cost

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
                "failed_calls": task_failed_calls,
                "errors": task_errors,
                "tokens_by_model": tokens_by_model,
                "cost_by_model": {k: round(v, 8) for k, v in cost_by_model.items()},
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

    tokens_by_model_agg: dict[str, int] = {}
    cost_by_model_agg: dict[str, float] = {}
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
        for ns in r["node_stats"]:
            nid = ns["node_id"]
            slot = node_hotspots.setdefault(
                nid, {"calls": 0, "tokens": 0, "cost_usd": 0.0, "has_cost": False, "latency_ms": 0.0, "models": set()}
            )
            slot["calls"] += 1
            slot["tokens"] += int(ns["tokens"])
            if ns.get("cost_usd") is not None:
                slot["has_cost"] = True
                slot["cost_usd"] += float(ns["cost_usd"])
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
        "tokens_by_model": tokens_by_model_agg,
        "cost_by_model": {k: round(v, 6) for k, v in cost_by_model_agg.items()},
        "route_counts": route_counts,
        "node_hotspots": hotspots_clean,
        "tasks": results,
    }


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

    cost_base = champ.get("total_cost_usd")
    cost_cand = cand.get("total_cost_usd")
    has_usd = (
        isinstance(cost_base, (int, float))
        and isinstance(cost_cand, (int, float))
        and cost_base > 0
        and cost_cand > 0
    )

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
    cost_b = champ_slice.get("total_cost_usd")
    cost_c = cand_mini.get("total_cost_usd")
    has_usd = (
        isinstance(cost_b, (int, float))
        and isinstance(cost_c, (int, float))
        and cost_b > 0
        and cost_c > 0
    )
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
    except Exception:
        return None
    merged.parent_id = f"{cand_a.genome_id}+{cand_b.genome_id}"
    merged.mutation_applied = {
        "op": "merge_crossover",
        "parents": [cand_a.genome_id, cand_b.genome_id],
        "mutations": [dict(mut_a), dict(mut_b)],
    }
    return merged


def _frontier_cost_value(entry: dict[str, Any], use_usd: bool) -> float:
    if use_usd and isinstance(entry.get("train_cost_usd"), (int, float)):
        return float(entry["train_cost_usd"])
    return float(entry.get("train_tokens", 0))


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    use_usd = isinstance(a.get("train_cost_usd"), (int, float)) and isinstance(b.get("train_cost_usd"), (int, float))
    sa, sb = float(a["train_score"]), float(b["train_score"])
    ca, cb = _frontier_cost_value(a, use_usd), _frontier_cost_value(b, use_usd)
    la, lb = float(a["train_latency_ms"]), float(b["train_latency_ms"])
    no_worse = sa >= sb and ca <= cb and la <= lb
    strictly_better = sa > sb or ca < cb or la < lb
    return no_worse and strictly_better


def update_pareto_frontier(frontier: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Maintain the non-dominated Pareto archive across (score↑, cost/tokens↓, latency↓)."""
    pool = [e for e in frontier if e.get("genome_id") != entry.get("genome_id")]
    pool.append(entry)
    kept = [cand for i, cand in enumerate(pool) if not any(_dominates(other, cand) for j, other in enumerate(pool) if i != j)]
    use_usd_all = all(isinstance(e.get("train_cost_usd"), (int, float)) for e in kept)
    kept.sort(key=lambda e: (-float(e["train_score"]), _frontier_cost_value(e, use_usd_all), str(e["genome_id"])))
    return kept


def _make_frontier_entry(genome_id: str, generation: int, train_eval: dict[str, Any], mutation: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "genome_id": genome_id,
        "generation": generation,
        "train_score": float(train_eval["avg_score"]),
        "train_pass_rate": float(train_eval["pass_rate"]),
        "train_tokens": int(train_eval["total_tokens"]),
        "train_cost_usd": train_eval.get("total_cost_usd"),
        "train_latency_ms": float(train_eval["avg_latency_ms"]),
        "mutation": mutation,
    }


def _sanitize_mermaid_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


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
    for ch in champs:
        tr = ch["train_summary"]
        te = ch["test_summary"]
        tot_tok = tr["total_tokens"] + te["total_tokens"]
        has_ch_cost = tr.get("total_cost_usd") is not None or te.get("total_cost_usd") is not None
        cost_str = (
            f"${float(tr.get('total_cost_usd') or 0.0) + float(te.get('total_cost_usd') or 0.0):.5f}"
            if has_ch_cost
            else "N/A"
        )
        heavy_tok = (
            int((tr.get("tokens_by_model") or {}).get(heavy, 0)) + int((te.get("tokens_by_model") or {}).get(heavy, 0))
            if heavy
            else None
        )
        mut = ch.get("mutation")
        mut_desc = "Initial baseline (`Gen 0`)" if not mut else f"`{mut.get('op')}` ({mut.get('node_id') or mut.get('action') or 'route'})"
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
    promoted_champs = [c for c in champs if c["generation"] > 0]
    if not promoted_champs:
        lines.append("_No candidate surpassed Gen 0 under Pareto guardrails in this run._")
    for ch in promoted_champs:
        lines.append(f"### Gen {ch['generation']} (`{ch['genome_id']}`)")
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
            fcost = f"${float(fe['train_cost_usd']):.5f}" if isinstance(fe.get("train_cost_usd"), (int, float)) else "N/A"
            lines.append(
                f"| `{fe['genome_id']}` | Gen {fe['generation']} | "
                f"{fe['train_score']*100:.1f}% / {fe['train_pass_rate']*100:.1f}% | "
                f"{fe['train_tokens']} | {fcost} | {fe['train_latency_ms']:.0f} ms |"
            )

    return "\n".join(lines) + "\n"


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
            except Exception as exc:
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
