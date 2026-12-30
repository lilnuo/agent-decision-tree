# 操作留底：`op-0015` — 4 个极端异构开源仓库压测修复 `ISS-021`~`ISS-023`（`engine-0.5.0-rc3 -> 0.5.0-rc4`）

- **时间**：2026-12-31 00:05 +08:00
- **操作类型**：极端异构生态压测排雷（Java 深目录 / C++ CMake / `packages/*` Monorepo / TS+Py 混合仓） / `v0.5.0-rc4`
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-021` ~ `ISS-023`）
- **关联对比报告**：
  - 主引擎回归对比：[engine-0.5.0-rc3-vs-rc4-analyze.md](../comparisons/engine-0.5.0-rc3-vs-rc4-analyze.md)

---

## 1. 改变了什么（客观记录）

- **深目录与跨生态工具升级 (`src/adt/tools/repo_tools.py`, `src/adt/engine/tree_engine.py`)**：
  - 修复 `ISS-021`：默认 `max_depth` 由 `4 -> 8`（配合核心优先遍历与 `max_files=300` 上限），解决 Java/JVM 深目录漏扫；`read_entrypoints_bundle()` 严格让真实源码优先于文档 `README.md`；新增 Java/C++ 符号正则与 `mvn test` / `gradle test` / `ctest` 探测及白名单；
  - 修复 `ISS-022`：`AUX_DIR_NAMES` 补齐 `bench`/`benches`/`support`/`site`/`blog` 与 `docs-*`/`bench-*` 前缀降权；`CORE_DIR_NAMES` 补齐 `packages`/`include`；新增 `_matches_repo_name()` 提升与仓库同名的核心包优先级；
  - 修复 `ISS-023`：`scan_manifests()` 禁止非根目录辅助清单注入 0 文件语言，并在已有 TS/JS 文件时不冗余注入 `Node/JS: 0`。
- **版本与单测**：
  - 版本升级至 `0.5.0-rc4`；
  - 新增 3 个极端生态回归单测 `tests/test_v05_rc4_extreme_repo_fixes.py`（总单测 `42 -> 45`，全部通过）。

---

## 2. 提升了什么（全部来自 4 个极端开源仓库前后实测与 5 套基准）

- **4 个极端异构开源仓库前后对比（`rc3 -> rc4`，累计实测达 16 个跨 8 大生态真实仓库）**：
  - **`google/gson`（Java Maven 深目录）**：Java 文件识别 **`2 -> 79`**，核心源码 **`[] -> 3 份核心 .java`**，符号命中 **`0 -> 7`**，单测计划 **`null -> ["mvn", "test"]`**；
  - **`colinhacks/zod`（TS `packages/*` Monorepo）**：核心源码由 `packages/bench/` + `packages/docs-v3/` 逆转为 **`["packages/zod/src/index.ts", "packages/zod/src/locales/index.ts", "packages/zod/src/mini/index.ts"]`**；
  - **`fmtlib/fmt`（C++ CMake）**：技术栈去掉伪 `Java`/`Python` 噪音，核心源码读满 3 份（`src/fmt.cc`、`include/fmt/args.h`、`include/fmt/base.h`），单测计划 **`null -> ["ctest", "--output-on-failure"]`**；
  - **`modelcontextprotocol/servers`（TS+Py 混合 Monorepo）**：持续保持满分（`["src/everything/index.ts", "src/filesystem/index.ts", "src/filesystem/server.ts"]`，符号 12，`npm test`，`63.7 ms`）。
- **5 套只读基准全量回归（`engine-0.5.0-rc4`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部 **`100.0%`**。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 保持 `N/A`（接下来转入端到端 M1/M2 阶段补齐真实宿主/模型实测）。
