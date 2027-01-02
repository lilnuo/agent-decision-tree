"""Genome representation, validation, loading, and atomic mutation operators."""

from __future__ import annotations

import ast
import difflib
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from adt.engine.artifacts import atomic_write_text
from adt.engine.state import TaskState
from adt.engine.tree_engine import infer_signals
from adt.utils.expr import eval_condition
from adt.utils.yaml_loader import load_yaml_text

VALID_TIERS = {"fast", "balanced", "strong"}
VALID_MUTATION_OPS = {"mutate_prompt", "mutate_route", "mutate_model_tier", "mutate_topology"}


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
    except Exception as exc:  # noqa: BLE001 - optional PyYAML raises YAMLError (not ValueError)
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
        except (SyntaxError, ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError) as exc:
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


def _extract_node_tiers(tree_yaml: str) -> dict[str, str]:
    """Map every agent node ID in tree.yaml to its declared model_tier (default: 'strong')."""
    tiers: dict[str, str] = {}
    try:
        cfg = load_yaml_text(tree_yaml)
    except Exception:  # noqa: BLE001 - optional PyYAML raises YAMLError (not ValueError)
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
