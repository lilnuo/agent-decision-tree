"""Strict No-Fabrication version comparator: real run JSONs + exact unified config diff."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

# (key, label, higher_is_better, format_kind)
METRICS_SPEC: list[tuple[str, str, bool, str]] = [
    ("route_accuracy", "路由准确率", True, "pct"),
    ("pass_at_1_rate", "一次通过率 (Pass@1)", True, "pct"),
    ("gatekeeper_pass_rate", "质量闸门通过率", True, "pct"),
    ("referenced_files_valid_rate", "文件引用真实率", True, "pct"),
    ("stack_detection_rate", "技术栈与主语言识别率", True, "pct"),
    ("entrypoint_detection_rate", "代码入口识别率", True, "pct"),
    ("code_context_nonempty_rate", "无查询词源码上下文覆盖率", True, "pct"),
    ("handwritten_context_rate", "手写源码优先率（排除打包产物）", True, "pct"),
    ("test_gate_accuracy", "改码单测闸门拦截准确率", True, "pct"),
    ("avg_retries", "平均重试次数", False, "num"),
    ("p50_latency_ms", "P50 端到端延迟 (ms)", False, "ms"),
    ("p95_latency_ms", "P95 端到端延迟 (ms)", False, "ms"),
    ("avg_latency_ms", "平均端到端延迟 (ms)", False, "ms"),
    ("avg_llm_calls", "平均 LLM 调用次数", False, "num"),
    ("avg_tokens_used", "平均 Token 消耗", False, "num"),
    ("total_cache_hits", "缓存命中次数", True, "int"),
    ("soft_quality_score", "输出软质量评分 (1~10)", True, "num"),
]


def _fmt_val(val: Any, kind: str) -> str:
    if val is None:
        return "`N/A`（未实测）"
    if kind == "pct":
        return f"{val * 100:.1f}%"
    if kind == "ms":
        return f"{val:.3f} ms"
    if kind == "int":
        return str(int(val))
    return f"{val:.3f}" if isinstance(val, float) else str(val)


def _fmt_delta(a: Any, b: Any, higher_is_better: bool, kind: str) -> tuple[str, str]:
    """Returns (delta_text, classification: 'improved' | 'degraded' | 'unchanged' | 'na')."""
    if a is None or b is None:
        return "`N/A`（缺少实测数据）", "na"
    diff = b - a
    if abs(diff) < 1e-9:
        return "0（持平）", "unchanged"

    if kind == "pct":
        text = f"{diff * 100:+.1f} pp"
    elif kind == "ms":
        pct_str = f" ({(diff / a) * 100:+.1f}%)" if a > 0 else ""
        text = f"{diff:+.3f} ms{pct_str}"
    elif kind == "int":
        text = f"{int(diff):+d}"
    else:
        text = f"{diff:+.3f}"

    is_improved = (diff > 0) if higher_is_better else (diff < 0)
    return text, ("improved" if is_improved else "degraded")


def generate_comparison_markdown(
    run_a_path: str | Path,
    run_b_path: str | Path,
    tree_a_path: str | Path | None = None,
    tree_b_path: str | Path | None = None,
    output_md_path: str | Path | None = None,
) -> str:
    run_a = json.loads(Path(run_a_path).read_text(encoding="utf-8"))
    run_b = json.loads(Path(run_b_path).read_text(encoding="utf-8"))

    ver_a = f"engine-{run_a.get('engine_version', '0.2.0')}/tree-{run_a.get('tree_version', 'A')}"
    ver_b = f"engine-{run_b.get('engine_version', '0.2.0')}/tree-{run_b.get('tree_version', 'B')}"
    if run_a.get("engine_version") == run_b.get("engine_version") and run_a.get("tree_version") != run_b.get("tree_version"):
        ver_a = run_a.get("tree_version", "A")
        ver_b = run_b.get("tree_version", "B")
    sum_a = run_a.get("summary", {})
    sum_b = run_b.get("summary", {})

    improved: list[str] = []
    degraded: list[str] = []
    unchanged: list[str] = []
    unmeasured: list[str] = []
    table_rows: list[str] = []

    for key, label, higher_is_better, kind in METRICS_SPEC:
        va = sum_a.get(key)
        vb = sum_b.get(key)
        delta_txt, cls = _fmt_delta(va, vb, higher_is_better, kind)
        table_rows.append(
            f"| {label} | {_fmt_val(va, kind)} | {_fmt_val(vb, kind)} | {delta_txt} |"
        )
        if cls == "improved":
            improved.append(f"- **{label}**：{_fmt_val(va, kind)} -> {_fmt_val(vb, kind)}（{delta_txt}）")
        elif cls == "degraded":
            degraded.append(f"- **{label}**：{_fmt_val(va, kind)} -> {_fmt_val(vb, kind)}（{delta_txt}）")
        elif cls == "unchanged":
            unchanged.append(f"- **{label}**：保持 {_fmt_val(vb, kind)}")
        else:
            if key in ("avg_tokens_used", "soft_quality_score"):
                reason = f"当前执行模式 `{run_b.get('executor_mode')}` 未调用外部大模型/评判器"
            else:
                reason = f"基准集 `{run_b.get('benchmark_suite')}` 未声明该项断言"
            unmeasured.append(f"- **{label}**：`N/A`（{reason}）")

    # Config diff section
    diff_block = "（未提供两版配置文件路径，跳过配置 Diff）"
    if tree_a_path and tree_b_path:
        lines_a = Path(tree_a_path).read_text(encoding="utf-8").splitlines(keepends=True)
        lines_b = Path(tree_b_path).read_text(encoding="utf-8").splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                lines_a,
                lines_b,
                fromfile=f"{ver_a}:{Path(tree_a_path).name}",
                tofile=f"{ver_b}:{Path(tree_b_path).name}",
                n=2,
            )
        )
        diff_block = "".join(diff_lines).strip() if diff_lines else "（两版配置文件完全一致，无 Diff）"

    # Per-task comparison
    tasks_a = {t["task_id"]: t for t in run_a.get("tasks", [])}
    tasks_b = {t["task_id"]: t for t in run_b.get("tasks", [])}
    task_rows: list[str] = []
    for tid in tasks_b:
        ta = tasks_a.get(tid, {})
        tb = tasks_b[tid]
        path_a = " -> ".join(ta.get("route_path", [])) or "-"
        path_b = " -> ".join(tb.get("route_path", [])) or "-"
        lat_a = f"{ta['latency_ms']:.3f}ms" if "latency_ms" in ta else "N/A"
        lat_b = f"{tb['latency_ms']:.3f}ms" if "latency_ms" in tb else "N/A"
        task_rows.append(
            f"| `{tid}` | `{ta.get('actual_route_target', '-')}` (`{lat_a}`) | `{tb.get('actual_route_target', '-')}` (`{lat_b}`) | `{path_a}` -> `{path_b}` |"
        )

    lines = [
        f"# 两版真实数据对比：`{ver_a}` vs `{ver_b}`",
        "",
        "> 本报告由 `src/adt/evolution/comparator.py` 直接读取原始运行 JSON 自动生成；未实测指标严格标为 `N/A`，绝不硬编。",
        "",
        f"- **基线运行（Base）**：`{ver_a}` · 执行模式 `{run_a.get('executor_mode')}` · 原始数据 `{run_a_path}`",
        f"- **候选运行（Target）**：`{ver_b}` · 执行模式 `{run_b.get('executor_mode')}` · 原始数据 `{run_b_path}`",
        f"- **只读基准集**：`{run_b.get('benchmark_suite')}`（共 {sum_b.get('task_count', 0)} 题）",
        "",
        "---",
        "",
        "## 1. 改变了什么（精确配置 Diff）",
        "",
        "```diff",
        diff_block,
        "```",
        "",
        "---",
        "",
        "## 2. 实测指标总对比",
        "",
        f"| 评估维度 | 基线 (`{ver_a}`) | 候选 (`{ver_b}`) | 变化 |",
        "| :--- | :---: | :---: | :---: |",
        *table_rows,
        "",
        "---",
        "",
        "## 3. 逐题路径与耗时对比",
        "",
        f"| 任务 ID | `{ver_a}` 路由 & 耗时 | `{ver_b}` 路由 & 耗时 | 节点轨迹变化 |",
        "| :--- | :--- | :--- | :--- |",
        *task_rows,
        "",
        "---",
        "",
        "## 4. 自动汇总：提升了什么 / 降低了什么 / 暂无数据",
        "",
        "### 提升了什么",
        *(improved if improved else ["- 本次实测无提升项"]),
        "",
        "### 降低了什么",
        *(degraded if degraded else ["- 本次实测无退化项"]),
        "",
        "### 持平项",
        *(unchanged if unchanged else ["- 无"]),
        "",
        "### 暂无实测数据项（严禁硬编）",
        *(unmeasured if unmeasured else ["- 无"]),
        "",
    ]

    md = "\n".join(lines)
    if output_md_path is not None:
        out = Path(output_md_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
    return md
