# 两版真实数据对比：`engine-0.3.0/tree-0.1.1` vs `engine-0.4.0/tree-0.1.1`

> 本报告由 `src/adt/evolution/comparator.py` 直接读取原始运行 JSON 自动生成；未实测指标严格标为 `N/A`，绝不硬编。

- **基线运行（Base）**：`engine-0.3.0/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.3.0/analyze_v1-local.json`
- **候选运行（Target）**：`engine-0.4.0/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.4.0/analyze_v1-local.json`
- **只读基准集**：`analyze_v1`（共 6 题）

---

## 1. 改变了什么（精确配置 Diff）

```diff
（未提供两版配置文件路径，跳过配置 Diff）
```

---

## 2. 实测指标总对比

| 评估维度 | 基线 (`engine-0.3.0/tree-0.1.1`) | 候选 (`engine-0.4.0/tree-0.1.1`) | 变化 |
| :--- | :---: | :---: | :---: |
| 路由准确率 | 100.0% | 100.0% | 0（持平） |
| 一次通过率 (Pass@1) | 100.0% | 100.0% | 0（持平） |
| 质量闸门通过率 | 100.0% | 100.0% | 0（持平） |
| 文件引用真实率 | 100.0% | 100.0% | 0（持平） |
| 技术栈与主语言识别率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 代码入口识别率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 无查询词源码上下文覆盖率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 手写源码优先率（排除打包产物） | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 改码单测闸门拦截准确率 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 平均重试次数 | 0.000 | 0.000 | 0（持平） |
| P50 端到端延迟 (ms) | 31.790 ms | 27.425 ms | -4.365 ms (-13.7%) |
| P95 端到端延迟 (ms) | 45.154 ms | 45.900 ms | +0.746 ms (+1.7%) |
| 平均端到端延迟 (ms) | 30.436 ms | 28.784 ms | -1.652 ms (-5.4%) |
| 平均 LLM 调用次数 | 0.000 | 0.000 | 0（持平） |
| 平均 Token 消耗 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 缓存命中次数 | 6 | 6 | 0（持平） |
| 输出软质量评分 (1~10) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |

---

## 3. 逐题路径与耗时对比

| 任务 ID | `engine-0.3.0/tree-0.1.1` 路由 & 耗时 | `engine-0.4.0/tree-0.1.1` 路由 & 耗时 | 节点轨迹变化 |
| :--- | :--- | :--- | :--- |
| `bench-01-fast-debug` | `fast_path_debug` (`37.591ms`) | `fast_path_debug` (`34.805ms`) | `fast_path_debug` -> `fast_path_debug` |
| `bench-02-fast-tutor` | `fast_path_tutor` (`0.213ms`) | `fast_path_tutor` (`0.201ms`) | `fast_path_tutor` -> `fast_path_tutor` |
| `bench-03-repo-analyze-medium` | `branch_analyze` (`45.154ms`) | `branch_analyze` (`45.900ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `bench-04-repo-analyze-fallback` | `branch_analyze` (`31.790ms`) | `branch_analyze` (`27.425ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader_lite` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader_lite` |
| `bench-05-repo-audit-deep` | `branch_analyze` (`30.386ms`) | `branch_analyze` (`27.276ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `bench-06-single-file-trace` | `branch_analyze` (`37.481ms`) | `branch_analyze` (`37.097ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` |

---

## 4. 自动汇总：提升了什么 / 降低了什么 / 暂无数据

### 提升了什么
- **P50 端到端延迟 (ms)**：31.790 ms -> 27.425 ms（-4.365 ms (-13.7%)）
- **平均端到端延迟 (ms)**：30.436 ms -> 28.784 ms（-1.652 ms (-5.4%)）

### 降低了什么
- **P95 端到端延迟 (ms)**：45.154 ms -> 45.900 ms（+0.746 ms (+1.7%)）

### 持平项
- **路由准确率**：保持 100.0%
- **一次通过率 (Pass@1)**：保持 100.0%
- **质量闸门通过率**：保持 100.0%
- **文件引用真实率**：保持 100.0%
- **平均重试次数**：保持 0.000
- **平均 LLM 调用次数**：保持 0.000
- **缓存命中次数**：保持 6

### 暂无实测数据项（严禁硬编）
- **技术栈与主语言识别率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **代码入口识别率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **无查询词源码上下文覆盖率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **手写源码优先率（排除打包产物）**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **改码单测闸门拦截准确率**：`N/A`（基准集 `analyze_v1` 未声明该项断言）
- **平均 Token 消耗**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
- **输出软质量评分 (1~10)**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
