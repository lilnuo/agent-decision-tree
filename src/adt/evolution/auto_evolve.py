"""Autonomous LLM-Driven Self-Evolving Decision Tree Engine (v0.8.0).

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

    def _check_expr(expr: Any, label: str) -> str | None:
        if expr is None or str(expr).strip() in ("", "always"):
            return None
        try:
            ast.parse(str(expr), mode="eval")
            eval_condition(str(expr), sample_ctx)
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


def parse_tier_prices(raw: str | dict[str, Any] | None) -> dict[str, tuple[float, float]]:
    """Parse JSON/dict mapping tier or model name -> (input_per_1m_usd, output_per_1m_usd)."""
    if raw is None:
        return {}
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("tier_prices must be a JSON object mapping name -> [input_per_1m, output_per_1m]")
    out: dict[str, tuple[float, float]] = {}
    for key, val in data.items():
        if not isinstance(val, (list, tuple)) or len(val) != 2:
            raise ValueError(f"Invalid price tuple for {key!r}: expected [input_per_1m, output_per_1m]")
        in_p = float(val[0])
        out_p = float(val[1])
        if in_p < 0 or out_p < 0:
            raise ValueError(f"Prices must be non-negative for {key!r}: {(in_p, out_p)}")
        out[str(key)] = (in_p, out_p)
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
    tier_prices: dict[str, tuple[float, float]] | None = None,
    model_prices: dict[str, tuple[float, float]] | None = None,
    node_tiers: dict[str, str] | None = None,
) -> float | None:
    """Resolve USD cost for a single NodeTrace (GatewayRouter cost first, then price-map fallback)."""
    est = getattr(trace, "estimated_cost_usd", None)
    if est is not None:
        return float(est)

    pair: tuple[float, float] | None = None
    pid = getattr(trace, "provider_id", None)
    if model_prices and pid and str(pid) in model_prices:
        pair = model_prices[str(pid)]
    elif tier_prices:
        # Also allow callers to pass model IDs inside tier_prices map
        if pid and str(pid) in tier_prices:
            pair = tier_prices[str(pid)]
        elif node_tiers:
            tier = node_tiers.get(str(getattr(trace, "node_id", "")), "strong")
            if tier in tier_prices:
                pair = tier_prices[tier]

    if pair is None:
        return None
    in_per_1m, out_per_1m = pair
    prompt_tok = getattr(trace, "prompt_tokens", None)
    comp_tok = getattr(trace, "completion_tokens", None)
    if prompt_tok is not None or comp_tok is not None:
        return ((int(prompt_tok or 0) * in_per_1m) + (int(comp_tok or 0) * out_per_1m)) / 1_000_000.0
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
    tier_prices: dict[str, tuple[float, float]] | None = None,
    model_prices: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """Evaluate a TreeGenome on a dataset split with bounded concurrency and per-node cost/latency profiling."""
    mat_dir = genome.materialize(snapshot_dir)
    tree_path = mat_dir / "tree.yaml"
    prompts_dir = mat_dir / "prompts"
    node_tiers = _extract_node_tiers(genome.tree_yaml)

    sem = asyncio.Semaphore(max(1, concurrency))

    async def _run_one(task: dict[str, Any]) -> dict[str, Any]:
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
            for out in reversed(state.agent_outputs):
                if isinstance(out, dict) and out.get("node_type") == "agent":
                    final_out = out
                    break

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
                "final_data": (final_out or {}).get("data", {}),
                "final_summary": str((final_out or {}).get("summary", ""))[:200],
            }

    results = await asyncio.gather(*(_run_one(t) for t in tasks))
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
            '3) {"op": "mutate_model_tier", "node_id": "<id>", "new_tier": "fast"|"balanced"|"strong"}\n'
            '4) {"op": "mutate_topology", "action": "set_node_condition", "node_id": "<id>", "condition": "<expr>"}\n'
            '   OR {"op": "mutate_topology", "action": "remove_node", "node_id": "<id>"}\n\n'
            "Rules:\n"
            "- Prefer fixing the biggest accuracy failures FIRST (bad fast_rules, vague prompts lacking clear domain rules).\n"
            "- Once train score is strong (>= 0.85), ALSO propose cost/latency Pareto wins (e.g. downgrading a light node "
            "from strong -> fast/balanced or pruning redundant nodes).\n"
            "- NEVER repeat a mutation that already rolled back in experience_history.\n"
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
                    "actual_data": t["final_data"],
                }
                for t in failed_tasks
            ],
            "experience_history": experience_history[-12:],
        }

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
        nid = ev["genome_id"].replace("-", "_")
        pid = ev["parent_id"].replace("-", "_")
        op = (ev.get("mutation") or {}).get("op", "invalid")
        if ev["status"] == "promoted":
            te_sc = ev.get("test_score")
            te_str = f"Test: {te_sc*100:.1f}%" if te_sc is not None else ""
            lines.append(
                f'    {nid}["PROMOTED {ev["genome_id"]}<br/>{op} | Train: {ev["train_score"]*100:.1f}% {te_str}"]'
            )
            lines.append(f'    {pid} -->|"WIN"| {nid}')
        elif ev["status"] == "rolled_back":
            lines.append(
                f'    {nid}["ROLLED BACK {ev["genome_id"]}<br/>{op} | Train: {ev["train_score"]*100:.1f}%"]'
            )
            lines.append(f'    {pid} -.->|"reject"| {nid}')
        else:
            lines.append(f'    {nid}["INVALID {ev["genome_id"]}<br/>{op}"]')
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
    tier_prices: dict[str, tuple[float, float]] | None = None,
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
    exp_log_path = o_dir / "experience_log.jsonl"

    def _append_exp(entry: dict[str, Any]) -> None:
        experience_history.append(entry)
        with open(exp_log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    for gen_idx in range(1, generations + 1):
        if verbose:
            print(f"[evolve-loop] Gen {gen_idx}/{generations}: asking LLM Mutator for {candidates_per_gen} mutations...", file=sys.stderr, flush=True)

        proposals, mut_tok = await mutator.propose(
            champ_genome,
            champ_train,
            experience_history,
            num_candidates=candidates_per_gen,
            heavy_model_name=heavy_model,
        )
        total_mutator_tokens += mut_tok

        winning_candidates: list[tuple[float, TreeGenome, dict[str, Any], dict[str, Any], str]] = []

        for c_idx, prop in enumerate(proposals, start=1):
            cid = f"gen-{gen_idx}-cand-{c_idx}"
            mut_spec = prop.get("mutation") or {}
            hyp = str(prop.get("hypothesis", ""))
            try:
                cand_genome = apply_genome_mutation(
                    champ_genome,
                    mut_spec,
                    genome_id=cid,
                    generation=gen_idx,
                    sample_task=train_tasks[0] if train_tasks else None,
                )
            except Exception as exc:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": cid,
                    "parent_id": champ_genome.genome_id,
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

            cand_train = await evaluate_genome_on_split(
                cand_genome,
                train_tasks,
                evaluator_fn,
                exec_factory,
                genomes_dir / cid,
                concurrency=concurrency,
                timeout_s=timeout_s,
                tier_prices=tier_prices,
            )
            accepted, sel_reason, priority = pareto_compare(champ_train, cand_train, heavy_model=heavy_model)
            if verbose:
                print(
                    f"  [{cid}] op={mut_spec.get('op')} | train={cand_train['avg_score']*100:.1f}% "
                    f"tok={cand_train['total_tokens']} lat={cand_train['avg_latency_ms']:.0f}ms -> "
                    f"{'ACCEPT' if accepted else 'REJECT'} ({sel_reason})",
                    file=sys.stderr,
                    flush=True,
                )
            if accepted:
                winning_candidates.append((priority, cand_genome, cand_train, prop, sel_reason))
            else:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": cid,
                    "parent_id": champ_genome.genome_id,
                    "status": "rolled_back",
                    "mutation": mut_spec,
                    "hypothesis": hyp,
                    "train_score": cand_train["avg_score"],
                    "train_tokens": cand_train["total_tokens"],
                    "reason": sel_reason,
                }
                all_candidates.append(ev_rec)
                _append_exp(ev_rec)

        if winning_candidates:
            winning_candidates.sort(key=lambda x: x[0], reverse=True)
            best_prio, best_genome, best_train, best_prop, best_reason = winning_candidates[0]
            # Any other non-best accepted candidates are archived as runner_up/rolled_back
            for _, loser_g, loser_tr, loser_p, loser_r in winning_candidates[1:]:
                ev_rec = {
                    "generation": gen_idx,
                    "genome_id": loser_g.genome_id,
                    "parent_id": champ_genome.genome_id,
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
            overfit_warn = (
                (best_train["avg_score"] - champ_train["avg_score"] >= 0.03)
                and (best_test["avg_score"] - champ_test["avg_score"] <= -0.05)
            )
            diff_text = best_genome.unified_diff(champ_genome)

            ev_win = {
                "generation": gen_idx,
                "genome_id": best_genome.genome_id,
                "parent_id": champ_genome.genome_id,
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
        "champion_dir": str(o_dir / "champion"),
        "final_champion_id": champ_genome.genome_id,
        "champion_history": champion_history,
        "all_candidates": all_candidates,
    }
    atomic_write_text(o_dir / "lineage.json", json.dumps(lineage, ensure_ascii=False, indent=2) + "\n")
    report_md = render_evolution_report(lineage)
    atomic_write_text(o_dir / "EVOLUTION_REPORT.md", report_md)
    return lineage
