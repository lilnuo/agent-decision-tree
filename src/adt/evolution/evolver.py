"""Controlled Single-Layer Evolver: auto-iterates clear single-layer fixes, pauses for user direction on large divergence."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from adt.evolution.benchmark import run_benchmark_suite
from adt.evolution.comparator import generate_comparison_markdown
from adt.evolution.experience import ExperienceEntry, ExperienceLog
from adt.evolution.gateway_benchmark import (
    generate_gateway_comparison_markdown,
    run_gateway_benchmark_suite,
)
from adt.evolution.reflector import DirectionOption, ReflectionReport, reflect_on_run
from adt.executors.base import NodeExecutor
from adt.utils.yaml_loader import load_yaml_text


@dataclass
class EvolutionResult:
    status: str  # "no_change_needed" | "paused_for_direction" | "promote_candidate" | "promote_candidate_with_warning" | "auto_rollback" | "noop_confirmed" | "manual_escalation_required"
    run_kind: str
    reflection: dict[str, Any]
    chosen_option: dict[str, Any] | None = None
    candidate_version: str | None = None
    candidate_config_path: str | None = None
    candidate_run_path: str | None = None
    comparison_md_path: str | None = None
    metrics_delta: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    applied_to_live_config: bool = False
    experience_id: str | None = None
    next_step_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bump_candidate_version(base_version: str, exp_id: str) -> str:
    clean = str(base_version).strip() or "0.0.0"
    return f"{clean}-{exp_id}"


def _format_yaml_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    return json.dumps(str(val), ensure_ascii=False)


def _update_top_version_lines(yaml_text: str, base_version: str, candidate_version: str) -> str:
    lines = yaml_text.splitlines()
    out: list[str] = []
    updated_ver = False
    updated_parent = False
    for line in lines:
        if not updated_ver and re.match(r'^version:\s*', line):
            out.append(f'version: "{candidate_version}"')
            updated_ver = True
        elif not updated_parent and re.match(r'^parent_version:\s*', line):
            out.append(f'parent_version: "{base_version}"')
            updated_parent = True
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def apply_single_layer_mutation(
    yaml_text: str,
    mutation_spec: dict[str, Any],
    base_version: str,
    candidate_version: str,
) -> str:
    """Applies a clean, comment-preserving single-layer YAML edit and validates parseability."""
    kind = str(mutation_spec.get("kind", ""))
    mutated = yaml_text

    if kind == "tree_replace_fast_rule":
        old_match = str(mutation_spec["old_match"])
        new_match = str(mutation_spec["new_match"])
        needle = f'match: "{old_match}"'
        replacement = f'match: "{new_match}"'
        if needle not in mutated:
            needle = f"match: '{old_match}'"
            replacement = f"match: '{new_match}'"
        if needle not in mutated:
            raise ValueError(f"Could not find fast_rule match expression: {old_match!r}")
        mutated = mutated.replace(needle, replacement, 1)

    elif kind == "tree_set_setting":
        key = str(mutation_spec["key"])
        val_str = _format_yaml_scalar(mutation_spec["value"])
        pattern = re.compile(rf'^(\s*{re.escape(key)}:\s*)([^\s#]+)(.*)$', re.MULTILINE)
        if not pattern.search(mutated):
            raise ValueError(f"Setting key not found in YAML: {key!r}")
        mutated = pattern.sub(rf"\g<1>{val_str}\g<3>", mutated, count=1)

    elif kind == "provider_set_policy_field":
        policy_name = str(mutation_spec["policy_name"])
        field_name = str(mutation_spec["field"])
        val_str = _format_yaml_scalar(mutation_spec["value"])
        lines = mutated.splitlines()
        in_policies = False
        in_target = False
        target_indent = None
        field_indent = None
        replaced = False
        insert_at: int | None = None

        for idx, line in enumerate(lines):
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))
            if re.match(r"^policies:\s*$", stripped) and indent == 0:
                in_policies = True
                continue
            if in_policies and indent == 0 and stripped and not stripped.startswith("#"):
                if in_target and not replaced:
                    insert_at = idx
                in_policies = False
                in_target = False
                continue
            if in_policies and not in_target and re.match(rf"^{re.escape(policy_name)}:\s*$", stripped):
                in_target = True
                target_indent = indent
                insert_at = idx + 1
                continue
            if in_target:
                assert target_indent is not None
                if stripped and not stripped.startswith("#") and indent <= target_indent:
                    if not replaced:
                        insert_at = idx
                    in_target = False
                    continue
                if stripped and not stripped.startswith("#") and field_indent is None:
                    field_indent = indent
                m = re.match(rf"^(\s*{re.escape(field_name)}:\s*)([^\s#]+)(.*)$", line)
                if m:
                    lines[idx] = f"{m.group(1)}{val_str}{m.group(3)}"
                    replaced = True
                    break

        if not replaced:
            if insert_at is None:
                raise ValueError(f"Policy '{policy_name}' not found in providers YAML")
            pad = " " * (field_indent if field_indent is not None else (target_indent or 2) + 2)
            lines.insert(insert_at, f"{pad}{field_name}: {val_str}")
        mutated = "\n".join(lines) + "\n"

    else:
        raise ValueError(f"Unsupported mutation kind: {kind!r}")

    mutated = _update_top_version_lines(mutated, base_version, candidate_version)
    # Validate syntax strictly with zero-dependency YAML loader
    parsed = load_yaml_text(mutated)
    if not isinstance(parsed, dict):
        raise ValueError("Mutated YAML did not parse into a mapping")
    return mutated


def _evaluate_tree_guardrail(
    base_summary: dict[str, Any],
    cand_summary: dict[str, Any],
    max_latency_regression_pct: float,
) -> tuple[str, dict[str, Any], list[str], str]:
    quality_keys = [
        "route_accuracy",
        "gatekeeper_pass_rate",
        "pass_at_1_rate",
        "referenced_files_valid_rate",
        "stack_detection_rate",
        "entrypoint_detection_rate",
        "code_context_nonempty_rate",
        "handwritten_context_rate",
    ]
    delta: dict[str, Any] = {}
    warnings: list[str] = []
    any_quality_regressed = False
    any_quality_improved = False

    for k in quality_keys:
        va = base_summary.get(k)
        vb = cand_summary.get(k)
        if va is not None and vb is not None:
            diff = round(float(vb) - float(va), 4)
            if abs(diff) > 1e-9:
                delta[k] = {"base": va, "candidate": vb, "delta": diff}
            if diff < -1e-9:
                any_quality_regressed = True
            elif diff > 1e-9:
                any_quality_improved = True

    base_lat = base_summary.get("avg_latency_ms")
    cand_lat = cand_summary.get("avg_latency_ms")
    lat_reg_pct = 0.0
    if base_lat and cand_lat and base_lat > 0:
        lat_reg_pct = round(((cand_lat - base_lat) / base_lat) * 100.0, 2)
        delta["avg_latency_ms"] = {
            "base": base_lat,
            "candidate": cand_lat,
            "delta_pct": lat_reg_pct,
        }

    if any_quality_regressed:
        return "auto_rollback", delta, ["硬质量指标出现退化，自动回滚"], "候选配置导致质量退化，已拦截回滚。"

    if lat_reg_pct > max_latency_regression_pct:
        msg = f"平均延迟变化 +{lat_reg_pct:.1f}% 超过护栏阈值 {max_latency_regression_pct:.0f}%"
        warnings.append(msg)
        if not any_quality_improved:
            return "auto_rollback", delta, warnings, f"质量无提升且{msg}，已自动回滚。"
        return (
            "promote_candidate_with_warning",
            delta,
            warnings,
            f"核心硬质量指标提升，但触发延迟预警（{msg}），保留为待审候选版本。",
        )

    if any_quality_improved or lat_reg_pct < -3.0:
        return "promote_candidate", delta, warnings, "硬指标净提升且符合延迟护栏，可晋级候选版本。"

    return "auto_rollback", delta, ["指标无净提升，不引入无意义配置漂移"], "候选配置未带来可观测收益，自动回滚。"


def _evaluate_gateway_guardrail(
    base_summary: dict[str, Any],
    cand_summary: dict[str, Any],
) -> tuple[str, dict[str, Any], list[str], str]:
    hard_keys = [
        "hard_gate_compliance_rate",
        "recoverable_success_rate",
        "failover_recovery_rate",
        "circuit_skip_accuracy",
        "expected_provider_accuracy",
    ]
    delta: dict[str, Any] = {}
    warnings: list[str] = []
    any_hard_regressed = False
    any_hard_improved = False

    for k in hard_keys:
        va = base_summary.get(k)
        vb = cand_summary.get(k)
        if va is not None and vb is not None:
            diff = round(float(vb) - float(va), 4)
            if abs(diff) > 1e-9:
                delta[k] = {"base": va, "candidate": vb, "delta": diff}
            if diff < -1e-9:
                any_hard_regressed = True
            elif diff > 1e-9:
                any_hard_improved = True

    base_cost = base_summary.get("avg_actual_cost_usd")
    cand_cost = cand_summary.get("avg_actual_cost_usd")
    cost_delta = None
    if base_cost is not None and cand_cost is not None:
        cost_delta = round(float(cand_cost) - float(base_cost), 6)
        if abs(cost_delta) > 1e-9:
            delta["avg_actual_cost_usd"] = {"base": base_cost, "candidate": cand_cost, "delta": cost_delta}

    base_p90 = base_summary.get("avg_selected_provider_p90_ms")
    cand_p90 = cand_summary.get("avg_selected_provider_p90_ms")
    p90_delta = None
    if base_p90 is not None and cand_p90 is not None:
        p90_delta = round(float(cand_p90) - float(base_p90), 3)
        if abs(p90_delta) > 1e-9:
            delta["avg_selected_provider_p90_ms"] = {"base": base_p90, "candidate": cand_p90, "delta": p90_delta}

    if any_hard_regressed:
        return "auto_rollback", delta, ["网关硬门槛/恢复率/命中率出现退化，自动回滚"], "候选网关策略触发硬指标退化，已自动回滚。"

    if any_hard_improved or (cost_delta is not None and cost_delta < 0) or (p90_delta is not None and p90_delta < 0):
        return "promote_candidate", delta, warnings, "候选网关策略在不牺牲合规与可用性的前提下带来净改善。"

    warnings.append("本轮参数调整在当前只读基准集上指标完全持平（无显著收益）")
    return "promote_candidate_with_warning", delta, warnings, "参数合法且零退化，但在当前基准集上结果持平。"


async def run_evolution_cycle(
    run_path: str | Path,
    config_path: str | Path,
    benchmark_path: str | Path,
    baseline_path: str | Path | None = None,
    chosen_option_id: str | None = None,
    out_dir: str | Path = "archive/experiments",
    experience_log_path: str | Path = "archive/experience_log.jsonl",
    executor: NodeExecutor | None = None,
    repo_root: str | Path = ".",
    apply_live: bool = False,
) -> EvolutionResult:
    """
    Full self-review -> gate -> single-layer controlled experiment loop:
      1. Reflector self-reviews `run_path` (+ optional `baseline_path`) & `experience_log`.
      2. If divergence is high & no `chosen_option_id` is passed -> PAUSE and return structured options.
      3. If `auto_iterate` (clear single-layer fix) OR user picked `chosen_option_id` -> mutate a candidate copy,
         run immutable benchmark + no-fabrication comparator, apply regression guardrails, and record Experience Log.
    """
    report: ReflectionReport = reflect_on_run(
        run_path=run_path,
        baseline_path=baseline_path,
        config_path=config_path,
        experience_log_path=experience_log_path,
    )
    exp_log = ExperienceLog(experience_log_path)

    if report.recommended_action == "no_change_needed" and chosen_option_id is None:
        return EvolutionResult(
            status="no_change_needed",
            run_kind=report.run_kind,
            reflection=report.to_dict(),
            next_step_hint="当前配置在基准集上已无明显短板，无需迭代。",
        )

    # Resolve chosen option vs auto_iterate vs pause for user direction
    selected: DirectionOption | None = None
    if chosen_option_id is not None:
        for opt in report.direction_options:
            if opt.option_id == chosen_option_id:
                selected = opt
                break
        if selected is None:
            valid_ids = [o.option_id for o in report.direction_options]
            raise ValueError(f"Unknown option_id '{chosen_option_id}'. Available options: {valid_ids}")
    elif report.recommended_action == "auto_iterate" and report.auto_proposal is not None:
        selected = report.auto_proposal
    else:
        opt_ids = ", ".join(o.option_id for o in report.direction_options)
        return EvolutionResult(
            status="paused_for_direction",
            run_kind=report.run_kind,
            reflection=report.to_dict(),
            next_step_hint=f"差异或权衡较大，已暂停自动修改。请从中选择方向后执行: --choose <option_id>（可选：{opt_ids}）",
        )

    spec_kind = str(selected.mutation_spec.get("kind", ""))
    exp_id = exp_log.next_exp_id()
    cfg_file = Path(config_path)
    cfg_text = cfg_file.read_text(encoding="utf-8")
    cfg_parsed = load_yaml_text(cfg_text)
    base_version = str((cfg_parsed or {}).get("version", "0.0.0"))

    # Handle explicit non-mutating user selections cleanly
    if spec_kind in ("noop", "manual_escalation"):
        status = "noop_confirmed" if spec_kind == "noop" else "manual_escalation_required"
        exp_log.append(
            ExperienceEntry(
                exp_id=exp_id,
                timestamp=ExperienceLog.now_iso(),
                target_kind=report.run_kind,
                mutation_layer=selected.layer,
                mutation_key=selected.mutation_key,
                target_file=str(cfg_file),
                hypothesis=selected.title,
                decision=status,
                base_version=base_version,
                lesson=selected.expected_upside,
            )
        )
        return EvolutionResult(
            status=status,
            run_kind=report.run_kind,
            reflection=report.to_dict(),
            chosen_option=asdict(selected),
            experience_id=exp_id,
            next_step_hint=selected.title,
        )

    # Execute single-layer controlled experiment in isolated experiment directory
    cand_version = _bump_candidate_version(base_version, exp_id)
    exp_dir = Path(out_dir) / exp_id
    exp_dir.mkdir(parents=True, exist_ok=True)

    cand_cfg_path = exp_dir / cfg_file.name
    cand_run_path = exp_dir / "candidate-run.json"
    cmp_md_path = exp_dir / "comparison.md"

    base_run_data = json.loads(Path(run_path).read_text(encoding="utf-8"))
    base_summary = base_run_data.get("summary") or {}

    if spec_kind == "switch_strategy":
        # Strategy switch experiment without editing YAML structure
        cand_cfg_path.write_text(cfg_text, encoding="utf-8")
        cand_report = await run_gateway_benchmark_suite(
            providers_path=cand_cfg_path,
            benchmark_path=benchmark_path,
            strategy=str(selected.mutation_spec["strategy"]),
            output_path=cand_run_path,
        )
        generate_gateway_comparison_markdown(run_path, cand_run_path, output_md_path=cmp_md_path)
        decision, delta, warnings, lesson = _evaluate_gateway_guardrail(
            base_summary, cand_report.get("summary") or {}
        )
    elif report.run_kind == "behavior_tree":
        mutated_yaml = apply_single_layer_mutation(cfg_text, selected.mutation_spec, base_version, cand_version)
        cand_cfg_path.write_text(mutated_yaml, encoding="utf-8")
        cand_report = await run_benchmark_suite(
            tree_path=cand_cfg_path,
            benchmark_path=benchmark_path,
            executor=executor,
            output_path=cand_run_path,
            repo_root=repo_root,
        )
        generate_comparison_markdown(
            run_a_path=run_path,
            run_b_path=cand_run_path,
            tree_a_path=cfg_file,
            tree_b_path=cand_cfg_path,
            output_md_path=cmp_md_path,
        )
        max_lat_reg = float(
            ((cfg_parsed or {}).get("settings") or {}).get("evolution", {}).get("max_latency_regression_pct", 20)
        )
        decision, delta, warnings, lesson = _evaluate_tree_guardrail(
            base_summary, cand_report.get("summary") or {}, max_lat_reg
        )
    else:
        mutated_yaml = apply_single_layer_mutation(cfg_text, selected.mutation_spec, base_version, cand_version)
        cand_cfg_path.write_text(mutated_yaml, encoding="utf-8")
        strategy = str(base_run_data.get("gateway_strategy", "gated_effective_cost"))
        cand_report = await run_gateway_benchmark_suite(
            providers_path=cand_cfg_path,
            benchmark_path=benchmark_path,
            strategy=strategy,
            output_path=cand_run_path,
        )
        generate_gateway_comparison_markdown(run_path, cand_run_path, output_md_path=cmp_md_path)
        decision, delta, warnings, lesson = _evaluate_gateway_guardrail(
            base_summary, cand_report.get("summary") or {}
        )

    applied = False
    if apply_live and decision == "promote_candidate" and spec_kind != "switch_strategy":
        cfg_file.write_text(cand_cfg_path.read_text(encoding="utf-8"), encoding="utf-8")
        applied = True

    exp_log.append(
        ExperienceEntry(
            exp_id=exp_id,
            timestamp=ExperienceLog.now_iso(),
            target_kind=report.run_kind,
            mutation_layer=selected.layer,
            mutation_key=selected.mutation_key,
            target_file=str(cfg_file),
            hypothesis=selected.title,
            decision=decision,
            base_version=base_version,
            candidate_version=cand_version,
            metrics_delta=delta,
            lesson=lesson,
            artifacts={
                "candidate_config": str(cand_cfg_path),
                "candidate_run": str(cand_run_path),
                "comparison_md": str(cmp_md_path),
            },
        )
    )

    hint = (
        f"实验 {exp_id} 完成，判定为 {decision}；对比报告已生成至 {cmp_md_path}。"
        + (" 已写入正式配置。" if applied else "（默认不覆盖线上配置，审阅后可加 --apply 晋级）")
    )
    return EvolutionResult(
        status=decision,
        run_kind=report.run_kind,
        reflection=report.to_dict(),
        chosen_option=asdict(selected),
        candidate_version=cand_version,
        candidate_config_path=str(cand_cfg_path),
        candidate_run_path=str(cand_run_path),
        comparison_md_path=str(cmp_md_path),
        metrics_delta=delta,
        warnings=warnings,
        applied_to_live_config=applied,
        experience_id=exp_id,
        next_step_hint=hint,
    )
