# 两版真实数据对比：`engine-0.2.0/tree-0.1.0` vs `engine-0.3.0/tree-0.1.0-exp-0001`

> 本报告由 `src/adt/evolution/comparator.py` 直接读取原始运行 JSON 自动生成；未实测指标严格标为 `N/A`，绝不硬编。

- **基线运行（Base）**：`engine-0.2.0/tree-0.1.0` · 执行模式 `local_deterministic` · 原始数据 `records/runs/v0.1.0/analyze_v1-local.json`
- **候选运行（Target）**：`engine-0.3.0/tree-0.1.0-exp-0001` · 执行模式 `local_deterministic` · 原始数据 `archive/experiments/exp-0001/candidate-run.json`
- **只读基准集**：`analyze_v1`（共 6 题）

---

## 1. 改变了什么（精确配置 Diff）

```diff
--- engine-0.2.0/tree-0.1.0:tree.yaml
+++ engine-0.3.0/tree-0.1.0-exp-0001:tree.yaml
@@ -1,4 +1,4 @@
-version: "0.1.0"
-parent_version: null
+version: "0.1.0-exp-0001"
+parent_version: "0.1.0"
 name: "agent-decision-tree"
 description: "面向代码工作、项目分析与深度学习的行为决策树配置（含快慢路径与并发原语）"
@@ -34,5 +34,5 @@
   description: "规则快筛(<10ms)优先，未命中再走轻量模型分类"
   fast_rules:
-    - match: "has_traceback or has_error_log"
+    - match: "has_traceback or (has_error_log and intent == 'fix_bug')"
       target: "fast_path_debug"
     - match: "intent == 'learn_concept' and not has_repo_path"
```

---

## 2. 实测指标总对比

| 评估维度 | 基线 (`engine-0.2.0/tree-0.1.0`) | 候选 (`engine-0.3.0/tree-0.1.0-exp-0001`) | 变化 |
| :--- | :---: | :---: | :---: |
| 路由准确率 | 83.3% | 100.0% | +16.7 pp |
| 一次通过率 (Pass@1) | 100.0% | 100.0% | 0（持平） |
| 质量闸门通过率 | 100.0% | 100.0% | 0（持平） |
| 文件引用真实率 | 100.0% | 100.0% | 0（持平） |
| 技术栈与主语言识别率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 代码入口识别率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 无查询词源码上下文覆盖率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 手写源码优先率（排除打包产物） | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 平均重试次数 | 0.000 | 0.000 | 0（持平） |
| P50 端到端延迟 (ms) | 28.088 ms | 34.495 ms | +6.407 ms (+22.8%) |
| P95 端到端延迟 (ms) | 48.117 ms | 44.577 ms | -3.540 ms (-7.4%) |
| 平均端到端延迟 (ms) | 28.709 ms | 30.601 ms | +1.892 ms (+6.6%) |
| 平均 LLM 调用次数 | 0.000 | 0.000 | 0（持平） |
| 平均 Token 消耗 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 缓存命中次数 | 2 | 6 | +4 |
| 输出软质量评分 (1~10) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |

---

## 3. 逐题路径与耗时对比

| 任务 ID | `engine-0.2.0/tree-0.1.0` 路由 & 耗时 | `engine-0.3.0/tree-0.1.0-exp-0001` 路由 & 耗时 | 节点轨迹变化 |
| :--- | :--- | :--- | :--- |
| `bench-01-fast-debug` | `fast_path_debug` (`24.746ms`) | `fast_path_debug` (`34.495ms`) | `fast_path_debug` -> `fast_path_debug` |
| `bench-02-fast-tutor` | `fast_path_tutor` (`0.190ms`) | `fast_path_tutor` (`0.205ms`) | `fast_path_tutor` -> `fast_path_tutor` |
| `bench-03-repo-analyze-medium` | `branch_analyze` (`48.117ms`) | `branch_analyze` (`44.577ms`) | `repo_mapper -> dep_scanner -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `bench-04-repo-analyze-fallback` | `fast_path_debug` (`28.088ms`) | `branch_analyze` (`36.224ms`) | `fast_path_debug` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader_lite` |
| `bench-05-repo-audit-deep` | `branch_analyze` (`34.738ms`) | `branch_analyze` (`32.762ms`) | `repo_mapper(cached) -> dep_scanner -> code_reader -> auditor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `bench-06-single-file-trace` | `branch_analyze` (`36.375ms`) | `branch_analyze` (`35.343ms`) | `repo_mapper(cached) -> dep_scanner -> code_reader` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` |

---

## 4. 自动汇总：提升了什么 / 降低了什么 / 暂无数据

### 提升了什么
- **路由准确率**：83.3% -> 100.0%（+16.7 pp）
- **P95 端到端延迟 (ms)**：48.117 ms -> 44.577 ms（-3.540 ms (-7.4%)）
- **缓存命中次数**：2 -> 6（+4）

### 降低了什么
- **P50 端到端延迟 (ms)**：28.088 ms -> 34.495 ms（+6.407 ms (+22.8%)）
- **平均端到端延迟 (ms)**：28.709 ms -> 30.601 ms（+1.892 ms (+6.6%)）

### 持平项
- **一次通过率 (Pass@1)**：保持 100.0%
- **质量闸门通过率**：保持 100.0%
- **文件引用真实率**：保持 100.0%
- **平均重试次数**：保持 0.000
- **平均 LLM 调用次数**：保持 0.000

### 暂无实测数据项（严禁硬编）
- **技术栈与主语言识别率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **代码入口识别率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **无查询词源码上下文覆盖率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **手写源码优先率（排除打包产物）**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **平均 Token 消耗**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
- **输出软质量评分 (1~10)**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
