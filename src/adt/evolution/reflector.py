"""Deterministic Reflector: self-reviews run JSONs and routes to auto_iterate vs need_user_direction."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from adt.evolution.experience import ExperienceLog
from adt.utils.yaml_loader import load_yaml_file


@dataclass
class Finding:
    finding_id: str
    severity: str  # "high" | "medium" | "low"
    layer: str  # "L1_node" | "L2_route" | "L3_topology" | "gateway_policy" | "engine_code"
    title: str
    evidence: str
    affected_tasks: list[str] = field(default_factory=list)


@dataclass
class DirectionOption:
    option_id: str
    title: str
    layer: str
    mutation_key: str
    mutation_spec: dict[str, Any]
    expected_upside: str
    expected_downside: str
    risk: str  # "low" | "medium" | "high"
    recommended: bool = False


@dataclass
class ReflectionReport:
    run_kind: str  # "behavior_tree" | "gateway"
    run_path: str
    baseline_path: str | None
    divergence_level: str  # "none" | "low" | "high"
    recommended_action: str  # "no_change_needed" | "auto_iterate" | "need_user_direction"
    summary: str
    findings: list[Finding] = field(default_factory=list)
    auto_proposal: DirectionOption | None = None
    direction_options: list[DirectionOption] = field(default_factory=list)
    skipped_previous_failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _detect_run_kind(run_data: dict[str, Any]) -> str:
    if "gateway_strategy" in run_data or run_data.get("benchmark_suite", "").startswith("gateway"):
        return "gateway"
    return "behavior_tree"


def _reflect_behavior_tree(
    run_data: dict[str, Any],
    run_path: str,
    baseline_data: dict[str, Any] | None,
    baseline_path: str | None,
    config_data: dict[str, Any] | None,
    exp_log: ExperienceLog,
) -> ReflectionReport:
    summary = run_data.get("summary") or {}
    tasks = run_data.get("tasks") or []
    findings: list[Finding] = []
    proposals: list[DirectionOption] = []
    skipped_prev: list[str] = []

    # 1. Check route mis-hijacks (e.g. fast_path_debug hijacking non-fix_bug tasks via loose has_error_log)
    route_misses = [t for t in tasks if t.get("route_matched") is False]
    if route_misses:
        hijacked_by_debug = [
            t
            for t in route_misses
            if t.get("actual_route_target") == "fast_path_debug" and t.get("route_source") == "fast_rule"
        ]
        affected = [str(t.get("task_id")) for t in route_misses]
        findings.append(
            Finding(
                finding_id="BT-ROUTE-01",
                severity="high",
                layer="L2_route",
                title=f"路由准确率未达标 ({(summary.get('route_accuracy') or 0.0) * 100:.1f}%)",
                evidence=(
                    f"{len(route_misses)}/{len(tasks)} 道题路由偏离预期；"
                    f"其中 {len(hijacked_by_debug)} 道被 fast_path_debug 规则误劫持。"
                ),
                affected_tasks=affected,
            )
        )
        # Check if config actually has the overly broad rule "has_traceback or has_error_log"
        fast_rules = (config_data or {}).get("root", {}).get("fast_rules", [])
        broad_rule_idx = None
        for idx, rule in enumerate(fast_rules):
            if (
                rule.get("target") == "fast_path_debug"
                and str(rule.get("match", "")).strip() == "has_traceback or has_error_log"
            ):
                broad_rule_idx = idx
                break
        if hijacked_by_debug and broad_rule_idx is not None:
            mkey = "L2_route:tighten_fast_path_debug_intent"
            opt = DirectionOption(
                option_id="opt_tighten_fast_debug_rule",
                title="收紧 fast_path_debug 快筛规则（要求 has_error_log 同时满足 intent == 'fix_bug'）",
                layer="L2_route",
                mutation_key=mkey,
                mutation_spec={
                    "kind": "tree_replace_fast_rule",
                    "rule_index": broad_rule_idx,
                    "old_match": "has_traceback or has_error_log",
                    "new_match": "has_traceback or (has_error_log and intent == 'fix_bug')",
                },
                expected_upside="消除非排错任务因文本含“失败/error”被误劫持，路由准确率提升至 100%",
                expected_downside="被纠偏任务改为走完整分析主干，单题耗时可能上升",
                risk="low",
                recommended=True,
            )
            if exp_log.has_rolled_back(mkey):
                skipped_prev.append(mkey)
            else:
                proposals.append(opt)

    # 2. Check repo_cache disabled when multiple tasks share the same repo
    if config_data is not None and not bool((config_data.get("settings") or {}).get("enable_repo_cache", True)):
        if len(tasks) >= 2 and int(summary.get("total_cache_hits") or 0) == 0:
            findings.append(
                Finding(
                    finding_id="BT-CACHE-01",
                    severity="medium",
                    layer="L2_route",
                    title="仓库缓存关闭导致多任务重复扫盘",
                    evidence=f"enable_repo_cache=false，共 {len(tasks)} 道题命中缓存 0 次。",
                    affected_tasks=[str(t.get("task_id")) for t in tasks],
                )
            )
            mkey = "L2_route:enable_repo_cache"
            opt = DirectionOption(
                option_id="opt_enable_repo_cache",
                title="开启 settings.enable_repo_cache 复用同 commit 仓库测绘结果",
                layer="L2_route",
                mutation_key=mkey,
                mutation_spec={"kind": "tree_set_setting", "key": "enable_repo_cache", "value": True},
                expected_upside="同仓库重复分析延迟显著下降，零质量风险",
                expected_downside="几乎无代价（按 git_head_sha 隔离）",
                risk="low",
                recommended=True,
            )
            if exp_log.has_rolled_back(mkey):
                skipped_prev.append(mkey)
            else:
                proposals.append(opt)

    # 3. Check objective tool/engine defects (outside Config-First -> MUST NOT auto-hack YAML!)
    for metric_key, fid, label in [
        ("gatekeeper_pass_rate", "BT-GATE-01", "质量闸门通过率低于 100%"),
        ("stack_detection_rate", "BT-TOOL-01", "技术栈与主语言识别率低于 100%"),
        ("entrypoint_detection_rate", "BT-TOOL-02", "代码入口识别率低于 100%"),
        ("code_context_nonempty_rate", "BT-TOOL-03", "无查询词源码上下文覆盖率低于 100%"),
        ("handwritten_context_rate", "BT-TOOL-04", "手写源码优先率低于 100%"),
    ]:
        val = summary.get(metric_key)
        if val is not None and float(val) < 1.0:
            findings.append(
                Finding(
                    finding_id=fid,
                    severity="high",
                    layer="engine_code",
                    title=f"{label} ({float(val) * 100:.1f}%)",
                    evidence=f"指标 {metric_key}={val}，根因位于工具/引擎层，超出 Config-First 自动修改边界。",
                )
            )

    # 4. Check latency regression vs baseline run (if supplied)
    if baseline_data is not None:
        base_sum = baseline_data.get("summary") or {}
        base_lat = base_sum.get("avg_latency_ms")
        cur_lat = summary.get("avg_latency_ms")
        max_reg_pct = float(
            ((config_data or {}).get("settings") or {}).get("evolution", {}).get("max_latency_regression_pct", 20)
        )
        if base_lat and cur_lat and base_lat > 0:
            reg_pct = ((cur_lat - base_lat) / base_lat) * 100.0
            if reg_pct > max_reg_pct:
                findings.append(
                    Finding(
                        finding_id="BT-LAT-01",
                        severity="medium",
                        layer="L3_topology",
                        title=f"平均延迟较基线退化 {reg_pct:.1f}%（超阈值 {max_reg_pct:.0f}%）",
                        evidence=f"avg_latency_ms: {base_lat:.3f} ms -> {cur_lat:.3f} ms。",
                    )
                )

    # Decide: no_change_needed vs auto_iterate vs need_user_direction
    has_engine_code_issue = any(f.layer == "engine_code" for f in findings)
    distinct_layers = {f.layer for f in findings}

    if not findings:
        return ReflectionReport(
            run_kind="behavior_tree",
            run_path=run_path,
            baseline_path=baseline_path,
            divergence_level="none",
            recommended_action="no_change_needed",
            summary="所有已声明硬指标均达 100%，未发现显著瓶颈或退化，无需迭代。",
            skipped_previous_failures=skipped_prev,
        )

    if len(proposals) == 1 and not has_engine_code_issue and len(distinct_layers) == 1:
        prop = proposals[0]
        return ReflectionReport(
            run_kind="behavior_tree",
            run_path=run_path,
            baseline_path=baseline_path,
            divergence_level="low",
            recommended_action="auto_iterate",
            summary=f"定位到单一明确配置层缺陷（{findings[0].finding_id}），风险低且满足单层控制变量，可直接自动迭代验证。",
            findings=findings,
            auto_proposal=prop,
            direction_options=[prop],
            skipped_previous_failures=skipped_prev,
        )

    # Large divergence or cross-layer / engine-code boundary -> pause and present choices!
    direction_options = list(proposals)
    if has_engine_code_issue:
        direction_options.append(
            DirectionOption(
                option_id="opt_escalate_engine_fix",
                title="暂停配置进化，转入工具/引擎代码层修复（遵循 Config-First 红线，不瞎改 YAML 掩盖代码 Bug）",
                layer="engine_code",
                mutation_key="engine_code:manual_escalation",
                mutation_spec={"kind": "manual_escalation"},
                expected_upside="从根因修复工具探测或闸门缺陷",
                expected_downside="需要人工审阅并修改 src/adt/ 源码与回归测试",
                risk="medium",
                recommended=True,
            )
        )
    if not direction_options:
        direction_options.append(
            DirectionOption(
                option_id="opt_keep_baseline",
                title="保持当前配置不变，等待更多真实运行样本后再决策",
                layer="none",
                mutation_key="none:keep_baseline",
                mutation_spec={"kind": "noop"},
                expected_upside="零回归风险",
                expected_downside="现有告警暂不消除",
                risk="low",
                recommended=True,
            )
        )

    return ReflectionReport(
        run_kind="behavior_tree",
        run_path=run_path,
        baseline_path=baseline_path,
        divergence_level="high",
        recommended_action="need_user_direction",
        summary=(
            f"发现 {len(findings)} 项问题（涉及层：{', '.join(sorted(distinct_layers))}），"
            "存在跨层/代码边界或目标权衡，停止自动修改并给出方向选项供拍板。"
        ),
        findings=findings,
        direction_options=direction_options,
        skipped_previous_failures=skipped_prev,
    )


def _reflect_gateway(
    run_data: dict[str, Any],
    run_path: str,
    baseline_data: dict[str, Any] | None,
    baseline_path: str | None,
    config_data: dict[str, Any] | None,
    exp_log: ExperienceLog,
) -> ReflectionReport:
    summary = run_data.get("summary") or {}
    tasks = run_data.get("tasks") or []
    findings: list[Finding] = []
    auto_candidates: list[DirectionOption] = []
    direction_options: list[DirectionOption] = []
    skipped_prev: list[str] = []

    policies = (config_data or {}).get("policies") or {}

    # 1. Single clear defect: failover disabled in policy causing recoverable failure
    failover_rate = summary.get("failover_recovery_rate")
    if failover_rate is not None and float(failover_rate) < 1.0:
        disabled_policies = [
            name for name, p in policies.items() if isinstance(p, dict) and p.get("allow_failover") is False
        ]
        findings.append(
            Finding(
                finding_id="GW-FAILOVER-01",
                severity="high",
                layer="gateway_policy",
                title=f"主节点故障 Failover 恢复率过低 ({float(failover_rate) * 100:.1f}%)",
                evidence=(
                    f"strategy={run_data.get('gateway_strategy')}, "
                    f"recoverable_success_rate={summary.get('recoverable_success_rate')}."
                ),
                affected_tasks=[
                    str(t.get("task_id"))
                    for t in tasks
                    if t.get("recoverable") and not t.get("succeeded")
                ],
            )
        )
        if disabled_policies and run_data.get("gateway_strategy") == "gated_effective_cost":
            target_policy = disabled_policies[0]
            mkey = f"gateway_policy:enable_failover:{target_policy}"
            opt = DirectionOption(
                option_id=f"opt_enable_failover_{target_policy}",
                title=f"开启策略 {target_policy} 的 allow_failover，主节点故障自动顺延次优合格节点",
                layer="gateway_policy",
                mutation_key=mkey,
                mutation_spec={
                    "kind": "provider_set_policy_field",
                    "policy_name": target_policy,
                    "field": "allow_failover",
                    "value": True,
                },
                expected_upside="主节点 503/超时故障恢复率拉升至 100%",
                expected_downside="触发故障切换时会多产生 1 次尝试耗时",
                risk="low",
                recommended=True,
            )
            if exp_log.has_rolled_back(mkey):
                skipped_prev.append(mkey)
            else:
                auto_candidates.append(opt)

    # 2. Hard gate compliance defect
    compliance = summary.get("hard_gate_compliance_rate")
    if compliance is not None and float(compliance) < 1.0:
        findings.append(
            Finding(
                finding_id="GW-GATE-01",
                severity="high",
                layer="gateway_policy",
                title=f"硬门槛合规率不达标 ({float(compliance) * 100:.1f}%)",
                evidence=(
                    f"有 {sum(1 for t in tasks if t.get('hard_gate_compliant') is False)} 道场景落入了违规节点"
                    "（P90/TTFT/量化/机房/JSON/熔断未达标）。"
                ),
                affected_tasks=[
                    str(t.get("task_id")) for t in tasks if t.get("hard_gate_compliant") is False
                ],
            )
        )

    # 3. Large Pareto trade-off divergence vs baseline (e.g. cost +171% for +75pp compliance!)
    pareto_conflict = False
    if baseline_data is not None:
        base_sum = baseline_data.get("summary") or {}
        base_cost = base_sum.get("avg_actual_cost_usd")
        cur_cost = summary.get("avg_actual_cost_usd")
        base_comp = base_sum.get("hard_gate_compliance_rate")
        cur_comp = summary.get("hard_gate_compliance_rate")
        base_p90 = base_sum.get("avg_selected_provider_p90_ms")
        cur_p90 = summary.get("avg_selected_provider_p90_ms")

        cost_jump_pct = ((cur_cost - base_cost) / base_cost * 100.0) if (base_cost and cur_cost and base_cost > 0) else 0.0
        comp_gain_pp = ((cur_comp - base_comp) * 100.0) if (base_comp is not None and cur_comp is not None) else 0.0
        p90_jump_pct = ((cur_p90 - base_p90) / base_p90 * 100.0) if (base_p90 and cur_p90 and base_p90 > 0) else 0.0

        if cost_jump_pct >= 50.0 or p90_jump_pct >= 30.0:
            pareto_conflict = True
            findings.append(
                Finding(
                    finding_id="GW-PARETO-01",
                    severity="medium",
                    layer="gateway_policy",
                    title=f"多目标差异显著：合规 +{comp_gain_pp:.1f} pp，但均值成本 {cost_jump_pct:+.1f}%、均值 P90 {p90_jump_pct:+.1f}%",
                    evidence=(
                        f"avg_actual_cost_usd: {base_cost} -> {cur_cost}; "
                        f"avg_selected_provider_p90_ms: {base_p90} -> {cur_p90}。"
                        "涉及“严格合规 vs 成本敏感 vs 交互低延迟”业务取舍，机器不应擅自替用户定偏好。"
                    ),
                )
            )
            direction_options.extend(
                [
                    DirectionOption(
                        option_id="opt_keep_balanced_policy",
                        title="保持当前平衡护栏（推荐：交互严守量化与 P90，离线批处理吃折扣，下一步补实时遥测）",
                        layer="gateway_policy",
                        mutation_key="gateway_policy:keep_balanced",
                        mutation_spec={"kind": "noop"},
                        expected_upside="维持 100% 硬门槛合规与 100% 故障恢复，不牺牲质量",
                        expected_downside="单次均价高于低比特违规节点",
                        risk="low",
                        recommended=True,
                    ),
                    DirectionOption(
                        option_id="opt_cost_first_tiebreak",
                        title="偏向极致省钱（在合规池内将 tie_breaker_cost_pct 收紧至 0%，取消 5% 延迟破平局溢价）",
                        layer="gateway_policy",
                        mutation_key="gateway_policy:tie_breaker_0pct:interactive_fast",
                        mutation_spec={
                            "kind": "provider_set_policy_field",
                            "policy_name": "interactive_fast",
                            "field": "tie_breaker_cost_pct",
                            "value": 0.0,
                        },
                        expected_upside="在过硬门槛的节点里死磕最低有效账单",
                        expected_downside="同价区间内可能选到 P90 稍慢的节点",
                        risk="low",
                        recommended=False,
                    ),
                    DirectionOption(
                        option_id="opt_latency_first_interactive",
                        title="偏向极速低延迟（收紧 interactive_fast.max_p90_latency_ms 至 1000ms，并扩大延迟破平局带宽至 15%）",
                        layer="gateway_policy",
                        mutation_key="gateway_policy:tighten_p90_1000:interactive_fast",
                        mutation_spec={
                            "kind": "provider_set_policy_field",
                            "policy_name": "interactive_fast",
                            "field": "max_p90_latency_ms",
                            "value": 1000,
                        },
                        expected_upside="交互快路径尾延迟进一步压低",
                        expected_downside="可入选供应商池变窄，部分场景有效成本上升",
                        risk="medium",
                        recommended=False,
                    ),
                ]
            )

    if not findings:
        return ReflectionReport(
            run_kind="gateway",
            run_path=run_path,
            baseline_path=baseline_path,
            divergence_level="none",
            recommended_action="no_change_needed",
            summary="网关策略各项硬门槛、命中率与恢复率均达 100%，无显著异常，无需修改配置。",
            skipped_previous_failures=skipped_prev,
        )

    if len(auto_candidates) == 1 and not pareto_conflict and len(findings) == 1:
        prop = auto_candidates[0]
        return ReflectionReport(
            run_kind="gateway",
            run_path=run_path,
            baseline_path=baseline_path,
            divergence_level="low",
            recommended_action="auto_iterate",
            summary=f"发现单一明确网关策略缺陷（{findings[0].finding_id}），可直接单层控制变量迭代验证。",
            findings=findings,
            auto_proposal=prop,
            direction_options=[prop],
            skipped_previous_failures=skipped_prev,
        )

    all_opts = auto_candidates + direction_options
    if not all_opts:
        all_opts.append(
            DirectionOption(
                option_id="opt_switch_to_gated_strategy",
                title="将网关策略从 naive_cheapest 切换至 gated_effective_cost（先过硬门槛再比缓存有效价）",
                layer="gateway_policy",
                mutation_key="gateway_policy:use_gated_effective_cost",
                mutation_spec={"kind": "switch_strategy", "strategy": "gated_effective_cost"},
                expected_upside="硬门槛合规率与故障恢复率拉满至 100%",
                expected_downside="拒绝廉价违规节点后账面均价上升",
                risk="low",
                recommended=True,
            )
        )

    return ReflectionReport(
        run_kind="gateway",
        run_path=run_path,
        baseline_path=baseline_path,
        divergence_level="high",
        recommended_action="need_user_direction",
        summary=(
            f"自审发现 {len(findings)} 项显著差异/权衡，不擅自替用户拍板，请从以下方向中选择一条进入单层迭代。"
        ),
        findings=findings,
        direction_options=all_opts,
        skipped_previous_failures=skipped_prev,
    )


def reflect_on_run(
    run_path: str | Path,
    baseline_path: str | Path | None = None,
    config_path: str | Path | None = None,
    experience_log_path: str | Path = "archive/experience_log.jsonl",
) -> ReflectionReport:
    run_file = Path(run_path)
    run_data = json.loads(run_file.read_text(encoding="utf-8"))
    baseline_data = json.loads(Path(baseline_path).read_text(encoding="utf-8")) if baseline_path else None
    config_data = load_yaml_file(config_path) if config_path else None
    exp_log = ExperienceLog(experience_log_path)

    kind = _detect_run_kind(run_data)
    if kind == "gateway":
        return _reflect_gateway(
            run_data,
            str(run_file),
            baseline_data,
            str(baseline_path) if baseline_path else None,
            config_data,
            exp_log,
        )
    return _reflect_behavior_tree(
        run_data,
        str(run_file),
        baseline_data,
        str(baseline_path) if baseline_path else None,
        config_data,
        exp_log,
    )
