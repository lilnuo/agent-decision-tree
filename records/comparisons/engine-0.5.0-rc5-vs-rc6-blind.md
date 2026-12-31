# 两版真实数据对比：`engine-0.5.0-rc5/tree-0.1.1` vs `engine-0.5.0-rc6/tree-0.1.1`

> 本报告由 `src/adt/evolution/comparator.py` 直接读取原始运行 JSON 自动生成；未实测指标严格标为 `N/A`，绝不硬编。

- **基线运行（Base）**：`engine-0.5.0-rc5/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.5.0-rc5/e2e_blind_v1-local.json`
- **候选运行（Target）**：`engine-0.5.0-rc6/tree-0.1.1` · 执行模式 `local_deterministic` · 原始数据 `records/runs/engine-0.5.0-rc6/e2e_blind_v1-local.json`
- **只读基准集**：`e2e_blind_v1`（共 20 题）

---

## 1. 改变了什么（精确配置 Diff）

```diff
（未提供两版配置文件路径，跳过配置 Diff）
```

---

## 2. 实测指标总对比

| 评估维度 | 基线 (`engine-0.5.0-rc5/tree-0.1.1`) | 候选 (`engine-0.5.0-rc6/tree-0.1.1`) | 变化 |
| :--- | :---: | :---: | :---: |
| 路由准确率 | 50.0% | 95.0% | +45.0 pp |
| 一次通过率 (Pass@1) | 95.0% | 95.0% | 0（持平） |
| 质量闸门通过率 | 95.0% | 95.0% | 0（持平） |
| 文件引用真实率 | 100.0% | 100.0% | 0（持平） |
| 技术栈与主语言识别率 | 28.6% | 28.6% | 0（持平） |
| 代码入口识别率 | 28.6% | 28.6% | 0（持平） |
| 无查询词源码上下文覆盖率 | 28.6% | 28.6% | 0（持平） |
| 手写源码优先率（排除打包产物） | 100.0% | 100.0% | 0（持平） |
| 改码单测闸门拦截准确率 | 0.0% | 0.0% | 0（持平） |
| 平均重试次数 | 0.100 | 0.100 | 0（持平） |
| P50 端到端延迟 (ms) | 26.960 ms | 33.739 ms | +6.779 ms (+25.1%) |
| P95 端到端延迟 (ms) | 107.868 ms | 201.033 ms | +93.165 ms (+86.4%) |
| 平均端到端延迟 (ms) | 55.112 ms | 73.749 ms | +18.637 ms (+33.8%) |
| 平均 LLM 调用次数 | 0.000 | 0.000 | 0（持平） |
| 平均 Token 消耗 | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |
| 缓存命中次数 | 0 | 10 | +10 |
| 输出软质量评分 (1~10) | `N/A`（未实测） | `N/A`（未实测） | `N/A`（缺少实测数据） |

---

## 3. 逐题路径与耗时对比

| 任务 ID | `engine-0.5.0-rc5/tree-0.1.1` 路由 & 耗时 | `engine-0.5.0-rc6/tree-0.1.1` 路由 & 耗时 | 节点轨迹变化 |
| :--- | :--- | :--- | :--- |
| `blind-01-colloquial-perf-lock` | `branch_learn` (`69.262ms`) | `branch_analyze` (`79.171ms`) | `tutor` -> `dep_scanner -> repo_mapper -> code_reader -> auditor` |
| `blind-02-colloquial-refactor-no-api-break` | `branch_learn` (`25.452ms`) | `branch_analyze` (`49.806ms`) | `tutor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `blind-03-negated-code-change-readonly` | `branch_build_fix` (`107.868ms`) | `branch_analyze` (`51.345ms`) | `reviewer` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `blind-04-colloquial-onboard-flow` | `branch_analyze` (`52.482ms`) | `branch_analyze` (`34.219ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` |
| `blind-05-colloquial-feature-flag` | `branch_learn` (`26.983ms`) | `branch_build_fix` (`109.109ms`) | `tutor` -> `coder -> reviewer` |
| `blind-06-colloquial-prod-502` | `branch_learn` (`26.960ms`) | `branch_build_fix` (`201.033ms`) | `tutor` -> `debugger -> coder -> reviewer` |
| `blind-07-english-colloquial-bottleneck` | `branch_learn` (`27.444ms`) | `branch_analyze` (`47.844ms`) | `tutor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader -> auditor` |
| `blind-08-english-colloquial-patch` | `branch_learn` (`25.080ms`) | `branch_build_fix` (`108.907ms`) | `tutor` -> `coder -> reviewer` |
| `blind-09-concept-negated-repo` | `branch_analyze` (`1.687ms`) | `fast_path_tutor` (`0.452ms`) | `repo_mapper -> dep_scanner -> code_reader` -> `fast_path_tutor` |
| `blind-10-stacktrace-english` | `fast_path_debug` (`31.186ms`) | `fast_path_debug` (`33.739ms`) | `fast_path_debug` -> `fast_path_debug` |
| `blind-11-ambiguous-arch-walkthrough` | `branch_learn` (`27.248ms`) | `branch_analyze` (`34.221ms`) | `tutor` -> `repo_mapper(cached) -> dep_scanner(cached) -> code_reader` |
| `blind-12-concept-with-fix-keyword` | `branch_build_fix` (`2.098ms`) | `fast_path_tutor` (`0.303ms`) | `debugger -> coder -> reviewer` -> `fast_path_tutor` |
| `blind-13-unseen-ruby-repo` | `branch_analyze` (`24.308ms`) | `branch_analyze` (`26.026ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `blind-14-unseen-php-repo` | `branch_analyze` (`23.403ms`) | `branch_analyze` (`24.053ms`) | `repo_mapper -> dep_scanner -> code_reader` -> `repo_mapper -> dep_scanner -> code_reader` |
| `blind-15-unseen-csharp-repo` | `branch_analyze` (`22.892ms`) | `branch_analyze` (`24.098ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `blind-16-unseen-swift-repo` | `branch_analyze` (`23.634ms`) | `branch_analyze` (`25.500ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `blind-17-unseen-c-makefile-test-gate` | `branch_build_fix` (`495.113ms`) | `branch_build_fix` (`538.309ms`) | `debugger -> coder -> reviewer -> debugger -> coder -> reviewer -> debugger -> coder -> reviewer` -> `debugger -> coder -> reviewer -> debugger -> coder -> reviewer -> debugger -> coder -> reviewer` |
| `blind-18-unseen-bazel-go-no-gomod` | `branch_analyze` (`29.266ms`) | `branch_analyze` (`29.912ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `blind-19-unseen-kotlin-gradle` | `branch_analyze` (`26.844ms`) | `branch_analyze` (`25.044ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |
| `blind-20-unseen-ts-autogenerated-noise` | `branch_analyze` (`33.036ms`) | `branch_analyze` (`31.898ms`) | `dep_scanner -> repo_mapper -> code_reader` -> `dep_scanner -> repo_mapper -> code_reader` |

---

## 4. 自动汇总：提升了什么 / 降低了什么 / 暂无数据

### 提升了什么
- **路由准确率**：50.0% -> 95.0%（+45.0 pp）
- **缓存命中次数**：0 -> 10（+10）

### 降低了什么
- **P50 端到端延迟 (ms)**：26.960 ms -> 33.739 ms（+6.779 ms (+25.1%)）
- **P95 端到端延迟 (ms)**：107.868 ms -> 201.033 ms（+93.165 ms (+86.4%)）
- **平均端到端延迟 (ms)**：55.112 ms -> 73.749 ms（+18.637 ms (+33.8%)）

### 持平项
- **一次通过率 (Pass@1)**：保持 95.0%
- **质量闸门通过率**：保持 95.0%
- **文件引用真实率**：保持 100.0%
- **技术栈与主语言识别率**：保持 28.6%
- **代码入口识别率**：保持 28.6%
- **无查询词源码上下文覆盖率**：保持 28.6%
- **手写源码优先率（排除打包产物）**：保持 100.0%
- **改码单测闸门拦截准确率**：保持 0.0%
- **平均重试次数**：保持 0.100
- **平均 LLM 调用次数**：保持 0.000

### 暂无实测数据项（严禁硬编）
- **平均 Token 消耗**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
- **输出软质量评分 (1~10)**：`N/A`（当前执行模式 `local_deterministic` 未调用外部大模型/评判器）
