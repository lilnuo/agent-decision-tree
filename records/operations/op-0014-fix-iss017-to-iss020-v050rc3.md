# 操作留底：`op-0014` — 4 个外部开源仓库跨生态压测修复 `ISS-017`~`ISS-020`（`engine-0.5.0-rc2 -> 0.5.0-rc3`）

- **时间**：2026-12-30 23:25 +08:00
- **操作类型**：跨生态外部大仓库压测排雷（TypeScript / Rust / Python / Go 纯库） / `v0.5.0-rc3` 候选版更新
- **关联问题记录**：[ISSUES.md](../ISSUES.md)（`ISS-017` ~ `ISS-020`）
- **关联对比报告**：
  - 主引擎回归对比：[engine-0.5.0-rc2-vs-rc3-analyze.md](../comparisons/engine-0.5.0-rc2-vs-rc3-analyze.md)

---

## 1. 改变了什么（客观记录）

- **核心优先遍历与辅助目录识别 (`src/adt/tools/repo_tools.py`)**：
  - 修复 `ISS-017`：`list_dir()` 引入 `_dir_walk_priority()`，优先遍历 `src/`、`lib/`、`pkg/`、`core/` 及仓库同名源码目录，将 `docs/`、`docs_src/`、`examples/`、`tutorials/`、`tests/` 置后，彻底杜绝文档/示例目录吃满 `max_files` 饿死核心源码；
  - 修复 `ISS-018`：扩展 `AUX_DIR_NAMES` 及后缀匹配（`*-tests`、`*_tests`、`*-examples`、`docs/`、`docs_src/`、`tutorials/`、`demos/`、`e2e/`）；
  - 修复 `ISS-019`：`SYMBOL_PATTERNS` 补齐现代 TS/JS 的 `export type/enum`、`export const/let/var` 与 Barrel re-export (`export { ... } from`)；
  - 修复 `ISS-020`：新增 `_detect_js_test_cmd()` 解析 `package.json` 的 `scripts.test`（支持 `pnpm`/`bun`/`yarn`/`npm test` 并纳入命令白名单）。
- **版本与单测**：
  - 版本同步升级至 `0.5.0-rc3`；
  - 新增 4 个外部生态回归单测 `tests/test_v05_rc3_external_repo_fixes.py`（总单测 `38 -> 42`，全部通过）。

---

## 2. 提升了什么（全部来自 4 个外部开源仓库前后实测与 5 套基准）

- **4 个外部主流开源仓库复测前后对比（`rc2 -> rc3`）**：
  - **`fastapi/typer`（Python 库）**：核心源码由 `["docs_src/.../main.py", "docs/js/custom.js", "docs/js/termynal.js"]` 逆转为 **`["typer/__main__.py", "typer/cli.py", "typer/main.py"]`**，技术栈彻底净化，延迟 **`108.350 ms -> 63.465 ms`（-41.4%）**；
  - **`honojs/hono`（TypeScript 框架）**：核心源码剔除 `runtime-tests/` 变为 **`["src/index.ts", "src/client/index.ts", "src/jsx/index.ts"]`**，符号命中 **`0 -> 12`**，单测计划 **`null -> ["pnpm", "test"]`**，延迟 **`132.133 ms -> 84.618 ms`（-36.0%）**；
  - **`charmbracelet/bubbletea`（Go 纯库）**：核心源码剔除 `tutorials/` 变为 **`["clipboard.go", "color.go", "commands.go"]`**，延迟 **`83.334 ms -> 76.331 ms`（-8.4%）**；
  - **`sharkdp/fd`（Rust CLI）**：保持 **`["src/main.rs", "src/cli.rs", "src/config.rs"]`** + `cargo test` 满分，延迟 **`51.356 ms -> 40.525 ms`（-21.1%）**。
- **5 套只读基准全量回归（`engine-0.5.0-rc3`）**：
  - `analyze_v1`、`polyglot_v1`、`web_v1`、`build_fix_v1`、`gateway_routing_v1` 全部质量、合规与单测拦截保持 **`100.0%`**。

---

## 3. 降低了什么 / 暂无数据项（严禁硬编）

- **未实测项（严禁硬编）**：`平均 Token 消耗`、`公网真实 API P90 延迟`、`输出软质量评分` 保持 `N/A`。
