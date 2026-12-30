# 两版真实数据对比：`engine-0.4.0/tree-0.1.1` vs `engine-0.5.0-rc1/tree-0.1.1`

> 本报告由 `src/adt/evolution/comparator.py` 直接读取原始运行 JSON 自动生成；未实测指标严格标为 `N/A`，绝不硬编。

- **基线运行（Base）**：`engine-0.4.0/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.4.0/analyze_v1-local.json`
- **候选运行（Target）**：`engine-0.5.0-rc1/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.5.0-rc1/analyze_v1-local.json`
- **只读基准集**：`analyze_v1`（共 6 题）

---

## 1. 改变了什么（精确配置 Diff）

```diff
（未提供两版配置文件路径，跳过配置 Diff）
```

---

## 2. 实测指标总对比

| 评估维度 | 基线 (`engine-0.4.0/tree-0.1.1`) | 候选 (`engine-0.5.0-rc1/tree-0.1.1`) | 变化 |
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
| P50 端到端延迟 (ms) | 27.425 ms | 35.717 ms | +8.292 ms (+30.2%) |
| P95 端到端延迟 (ms) | 45.900 ms | 43.935 ms | -1.965 ms (-4.3%) |
| 平均端到端延迟 (ms) | 28.784 ms | 31.476 ms | +2.692 ms (+9.4%) |
| 平均 LLM 调用次数 | 0.000 | 0.000 | 0（持平） |
| 平均 Token 消耗 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 缓存命中次数 | 6 | 6 | 0（持平） |
| 输出软质量评分 (1~10) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |

---

## 3. 逐题路径与耗时对比

| 任务 ID | `engine-0.4.0/tree-0.1.1` 路由 & 耗时 | `engine-0.5.0-rc1/tree-0.1.1` 路由 & 耗时 | 节点轨迹变化 |
| :--- | :--- | :--- | :--- |
| `bench-01-fast-debug` | `fast_path_debug` (`34.805ms`) | `fast_path_debug` (`39.462ms`) | `fast_path_debug` -> `fast_path_debug` |
| `bench-02-fast-tutor` | `fast_path_tutor` (`0.201ms`) | `fast_path_tutor` (`0.205ms`) | `fast_path_tutor` -> `fast_path_tutor` |
| `bench-03-repo-analyze-medium` | `branch_analyze` (`45.900ms`) | `branch_analyze` (`43.935ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `bench-04-repo-analyze-fallback` | `branch_analyze` (`27.425ms`) | `branch_analyze` (`35.717ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader_lite` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader_lite` |
| `bench-05-repo-audit-deep` | `branch_analyze` (`27.276ms`) | `branch_analyze` (`30.926ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `bench-06-single-file-trace` | `branch_analyze` (`37.097ms`) | `branch_analyze` (`38.613ms`) | `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` |

---

## 4. 自动汇总：提升了什么 / 降低了什么 / 暂无数据

### 提升了什么
- **P95 端到端延迟 (ms)**：45.900 ms -> 43.935 ms（-1.965 ms (-4.3%)）

### 降低了什么
- **P50 端到端延迟 (ms)**：27.425 ms -> 35.717 ms（+8.292 ms (+30.2%)）
- **平均端到端延迟 (ms)**：28.784 ms -> 31.476 ms（+2.692 ms (+9.4%)）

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
