# 操作留底：`op-0008` — 修复前端入口漏识别与打包产物降噪（`ISS-008`~`ISS-009`，`engine-0.2.2 -> 0.2.3`）

- **时间**：2026-12-30 00:10 +08:00
- **操作类型**：多语言工具层扩展（Web/HTML/JS） / 打包产物降噪 / 新增前端只读基准
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-008`、`ISS-009`）
- **关联对比报告**：
  - 前端基准对比：[engine-0.2.2 vs engine-0.2.3 (web_v1)](../comparisons/engine-0.2.2-vs-0.2.3-web.md)
  - 多语言回归对比：[engine-0.2.2 vs engine-0.2.3 (polyglot_v1)](../comparisons/engine-0.2.2-vs-0.2.3-polyglot.md)

---

## 1. 改变了什么（客观记录）

- **工具层 (`src/adt/tools/repo_tools.py`)**：
  - 修复 `ISS-008`：扩展 `EXT_TO_LANG`（补齐 `.html`/`.htm`/`.css`/`.scss`/`.mjs`/`.cjs`）与 `CODE_ENTRYPOINT_NAMES`（补齐 `index.html`、`app.js`/`app.ts`、`main.js`/`main.ts`、`server.js`/`server.ts`），并在主语言判定中让编程语言优先于 `HTML`/`CSS`/`SQL`；
  - 修复 `ISS-009`：新增 `_is_bundled_or_generated()`，自动降权 `bundle.js`、`*.bundle.*`、`*.min.*`、`*.chunk.js`、`*_pb2.py`、`*.pb.go`、`*.generated.*` 等构建/生成产物。
- **基准与回归**：
  - 新增前端夹具 `tests/fixtures/mini_web_repo`、只读基准 `benchmarks/web_v1.json` 与 `handwritten_context_rate` 指标统计；
  - 新增回归单测 `test_iss008_009_web_entrypoints_and_bundle_demotion`（总单测 `10 -> 11`，全部通过）。

---

## 2. 提升了什么（全部来自真实跑分 JSON）

- **`benchmarks/web_v1.json`（`records/runs/engine-0.2.2/` vs `records/runs/engine-0.2.3/`）**：
  - **技术栈与主语言识别率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **代码入口识别率**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **手写源码优先率（排除打包产物）**：`0.0%` -> **`100.0%`**（**+100.0 pp**）
  - **端到端延迟**：`41.368 ms` -> **`29.756 ms`**（**-11.612 ms / -28.1%**）
- **真实前端仓库 `baozou-plant` 复测**：
  - `code_entrypoints`：`[]` -> **`["app.js", "index.html"]`**；
  - `code_reader.source_files_read`：**`["app.js", "index.html", "coop.js"]`**（完美避开 5,533 行 `bundle.js`）。
- **既有基准回归**：
  - `analyze_v1` 全部质量 **100.0%**，平均延迟 `25.485 ms`（较 `0.2.2` 的 `29.241 ms` 进一步下降）；
  - `polyglot_v1` 全部质量 **100.0%**，平均延迟 `34.869 ms`。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **`polyglot_v1` 轻微延迟波动**：P50 `29.033 ms` -> `32.063 ms`（`+3.030 ms`，属单机毫秒级波动，P95 反而从 `38.561 ms` 降至 `37.675 ms`）。
- **未实测项（严禁硬编）**：`平均 Token 消耗`、`输出软质量评分` 均为 `N/A`（本地无 API 模式未调用外部大模型）。
