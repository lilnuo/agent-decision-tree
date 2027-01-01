# 操作留底与版本对比总台账（Operation & Evolution Ledger）

> **项目留底铁律（No-Fabrication Rule）**：
> 1. **逢改必留底**：每一次架构调整、配置迭代、代码改动或基准实测，必须在 `records/operations/` 新增一条操作记录，并登记到本总台账。
> 2. **两版必对比**：任意两个版本（或相邻关键迭代）之间，必须在 `records/comparisons/` 产出结构化对比文档，明确写清：**改变了什么 / 提升了什么 / 降低了什么**。
> 3. **数据必溯源，严禁硬编**：所有性能与质量数值必须来自 `records/runs/` 下的真实运行 JSON 或可复现命令（如 `git diff --stat`、单测输出）。**尚未实测或暂无数据的维度一律如实标注 `N/A（暂无实测数据）`，严禁估算、虚构或编造数字。**

---

## 目录规范

```text
records/
├── LEDGER.md                 # 本总台账（按操作编号递增）
├── DEVLOG.md                 # 项目开发日志（阶段决策、踩坑与实战复盘）
├── ISSUES.md                 # 问题记录与复盘表（ISS-XXX 编号追踪）
├── operations/               # 单次操作留底：op-XXXX-<slug>.md
├── comparisons/              # 两版对比报告：<verA>-vs-<verB>.md
└── runs/                     # 原始实测数据（JSON，后续每次基准运行自动落盘）
```

---

## 操作总台账

| 操作编号 | 日期时间 | 关联 Commit | 改动范围 / 层级 | 核心变更摘要 | 实测运行数据状态 | 详细留底 / 对比 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `op-0001` | 2026-12-29 09:09 | `bfec384` | 文档 & 配置 (`v0.1.0-draft1`) | 初始化五层架构蓝图、初版 `tree.yaml` 与对比模板 | `N/A`（纯蓝图阶段） | [op-0001](operations/op-0001-init-blueprint.md) |
| `op-0002` | 2026-12-29 21:39 | `f7a8734` | 文档 & 配置 (`v0.1.0-draft2`) | 融入行为树原语、Archive/经验库、快慢路径与可行性设计 | `N/A`（纯蓝图阶段） | [op-0002](operations/op-0002-bt-and-latency-upgrade.md) · [对比 op-0001 vs op-0002](comparisons/op-0001-vs-op-0002.md) |
| `op-0003` | 2026-12-29 21:48 | `9cbf290` | 治理与留底体系 | 建立 `records/` 留底台账、补录历史留底与对比、写入“严禁硬编”铁律 | `N/A`（治理规范建设） | [op-0003](operations/op-0003-establish-records-ledger.md) |
| `op-0004` | 2026-12-29 22:05 | `ae59bd3` | 引擎开发 (`v0.2` MVP) | 落地零依赖脑子解耦行为树引擎（`local`/`host`/`api`）+ 只读基准集 + `v0.1.0` 首轮实测 | 已有实测 (`local_deterministic`, 6题, 路由 83.3%) | [op-0004](operations/op-0004-v02-engine-and-executors.md) · [raw JSON](runs/v0.1.0/analyze_v1-local.json) |
| `op-0005` | 2026-12-29 22:06 | `ae59bd3` | L2 路由层 (`v0.1.0 -> v0.1.1`) | 收紧 `fast_path_debug` 规则修复误劫持，自动产出首份真实数据两版对比 | 已有实测 (`local_deterministic`, 路由 83.3% -> 100.0%) | [op-0005](operations/op-0005-route-fix-v010-to-v011.md) · [对比 v0.1.0 vs v0.1.1](comparisons/v0.1.0-vs-v0.1.1.md) |
| `op-0006` | 2026-12-29 22:22 | `89b8339` | 工具层 & 宿主协同 (`engine-0.2.0 -> 0.2.1`) | 修复 `CQUPT-auto-cpp-train` 实战暴露的 `ISS-001`~`ISS-004` + 建立 `DEVLOG.md`/`ISSUES.md` + 新增 `polyglot_v1` 基准对比 | 已有实测 (`polyglot_v1` 三项识别率 0%/50%/0% -> 100%, 平均延迟 +14.9ms) | [op-0006](operations/op-0006-fix-iss001-to-iss004.md) · [ISSUES](ISSUES.md) · [DEVLOG](DEVLOG.md) · [对比 polyglot](comparisons/engine-0.2.0-vs-0.2.1-polyglot.md) |
| `op-0007` | 2026-12-29 22:36 | `ebc18c9` | 性能与入口降噪 (`engine-0.2.1 -> 0.2.2`) | 修复第二轮实战暴露的 `ISS-005`~`ISS-007`（共享目录索引 + `tool_only` 缓存 + 宿主跳过重复扫盘 + `tools/` 降权） | 已有实测 (`polyglot_v1` 平均延迟 -40.0%, `analyze_v1` -28.8%, 质量全 100%) | [op-0007](operations/op-0007-perf-and-aux-demotion-v022.md) · [对比 polyglot](comparisons/engine-0.2.1-vs-0.2.2-polyglot.md) · [对比 analyze](comparisons/engine-0.2.1-vs-0.2.2-analyze.md) |
| `op-0008` | 2026-12-30 00:10 | `6ec0775` | 前端入口与打包降噪 (`engine-0.2.2 -> 0.2.3`) | 修复 `baozou-plant` 实战暴露的 `ISS-008`~`ISS-009` + 新增 `web_v1` 基准前后对比 | 已有实测 (`web_v1` 三项 0% -> 100%, 延迟 -28.1%) | [op-0008](operations/op-0008-fix-iss008-009-web-and-bundle.md) · [ISSUES](ISSUES.md) · [对比 web](comparisons/engine-0.2.2-vs-0.2.3-web.md) |
| `op-0009` | 2026-12-30 10:15 | `64f1ef1` | LLM 网关路由子层 (`engine-0.2.3 -> 0.2.4`) | 落地 `config/providers.yaml` + `GatewayRouter`（硬门槛/缓存有效价/粘性亲和/Failover/熔断/全轨迹）+ 挂接 `OpenAICompatExecutor` + `gateway_routing_v1` A/B 对比 | 已有实测 (`gateway_routing_v1` 合规 25% -> 100%, 恢复 0% -> 100%, 回归全 100%) | [op-0009](operations/op-0009-llm-gateway-routing-v024.md) · [对比 gateway](comparisons/gateway-naive-vs-gated-v024.md) · [回归 analyze](comparisons/engine-0.2.3-vs-0.2.4-analyze.md) |
| `op-0010` | 2026-12-30 10:45 | `9e3bd04` | 进化层 L5 闭环 (`engine-0.2.4 -> 0.3.0`) | 落地 `Reflector`（小偏差直推 `auto_iterate` / 大分歧暂停给方向选项）+ `ExperienceLog` + `Evolver` 护栏 + `adt reflect`/`evolve` CLI | 已有实测 (`exp-0001` 自动修复 v0.1.0 路由 83.3% -> 100%, 4套基准回归全 100%, 23/23 单测) | [op-0010](operations/op-0010-self-evolution-loop-v030.md) · [exp-0001 对比](../archive/experiments/exp-0001/comparison.md) · [回归 analyze](comparisons/engine-0.2.4-vs-0.3.0-analyze.md) |
| `op-0011` | 2026-12-30 10:55 | `dd4bb45` | 代码主干真闸门 & 网关动态遥测 (`engine-0.3.0 -> 0.4.0`) | 实现 `git_diff_summary` / 安全 `run_tests_safe` / 真实 `tests_pass_if_code_changed` 闸门 + `ProviderTelemetryStore` 滑动窗口 P90 & 质量熔断 + 修复 `ISS-010`~`ISS-011` | 已有实测 (`build_fix_v1` 路由/闸门/拦截全 100%, 5套基准全 100%, 29/29 单测) | [op-0011](operations/op-0011-build-fix-gate-and-telemetry-v040.md) · [ISSUES](ISSUES.md) · [回归 analyze](comparisons/engine-0.3.0-vs-0.4.0-analyze.md) |
| `op-0012` | 2026-12-30 13:45 | `5e2f886` | 宿主一键续跑 & `prompts/` 候选版 (`engine-0.4.0 -> 0.5.0-rc1`) | 落地 `HostSessionStore` + `adt resume`/`sessions`、显式 `proposal_only` 不自动写盘护栏、7 份 `prompts/*.md` 岗位说明书并自动注入交接包 | 已有实测 (CLI `run->resume->sessions` 冒烟通过, 5套基准全 100%, 33/33 单测) | [op-0012](operations/op-0012-host-sessions-prompts-v050rc1.md) · [回归 analyze](comparisons/engine-0.4.0-vs-0.5.0-rc1-analyze.md) |
| `op-0013` | 2026-12-30 23:16 | `941c688` | 8 仓库实测排雷 (`engine-0.5.0-rc1 -> 0.5.0-rc2`) | 修复全量压测挖出的 `ISS-012`~`ISS-016`（隐藏目录截断、按路径隔离防递归锁、降权 `__init__.py`/抓包 HTML、子目录 Monorepo & `pytest`/`cargo` 单测、`.env`/私钥拦截护栏） | 已有实测 (8 仓库全复测通过, 5套基准全 100%, 38/38 单测) | [op-0013](operations/op-0013-fix-iss012-to-iss016-v050rc2.md) · [ISSUES](ISSUES.md) · [回归 analyze](comparisons/engine-0.5.0-rc1-vs-rc2-analyze.md) |
| `op-0014` | 2026-12-30 23:25 | `61adeb7` | 外部开源压测排雷 (`engine-0.5.0-rc2 -> 0.5.0-rc3`) | 修复 4 个跨生态外部开源仓库挖出的 `ISS-017`~`ISS-020`（核心优先遍历防 `docs_src/` 饿死、辅助/教程/`*-tests` 降权、TS 导出符号提取、`package.json` 单测探测） | 已有实测 (hono/fd/typer/bubbletea 全纠偏且提速 8%~41%, 5套基准全 100%, 42/42 单测) | [op-0014](operations/op-0014-fix-iss017-to-iss020-v050rc3.md) · [ISSUES](ISSUES.md) · [回归 analyze](comparisons/engine-0.5.0-rc2-vs-rc3-analyze.md) |
| `op-0015` | 2026-12-31 00:05 | `dca0cee` | 极端异构压测排雷 (`engine-0.5.0-rc3 -> 0.5.0-rc4`) | 修复 Java 深目录 / C++ CMake / `packages/*` Monorepo 挖出的 `ISS-021`~`ISS-023`（`max_depth=8`、源码优先于 README、`bench`/`docs-*` 降权与同名主包优先、`mvn`/`gradle`/`ctest` 探测） | 已有实测 (gson/fmt/zod/mcp-servers 全纠偏, 累计 16 真实仓库验证, 5套基准全 100%, 45/45 单测) | [op-0015](operations/op-0015-fix-iss021-to-iss023-v050rc4.md) · [ISSUES](ISSUES.md) · [回归 analyze](comparisons/engine-0.5.0-rc3-vs-rc4-analyze.md) |
| `op-0016` | 2026-12-31 11:05 | `a191f39` | 真实端到端排雷 & M1 工程可靠性 (`engine-0.5.0-rc4 -> 0.5.0-rc5`) | 修复真仓 E2E 挖出的 `ISS-024`~`ISS-028`：`git_diff` 密钥排除与内联脱敏、严格 `is_within_root`/测试子命令白名单、`ArtifactManager` 大输出落盘与 7x 重复瘦身、上下游靶向读盘(`--next-files`/`--next-query`)、指纹单测复用、原子会话落盘与崩溃/超时断点续跑 + 建立 `records/failures/` | 已有真仓 E2E 实测 (stdout 107.6KB->28.1KB -73.9%, 单测 12.1s->4.6s -62.1%, 核心覆盖 3->9 份, CQUPT `.env` 0泄露, 5套回归门禁全 100%, 53/53 单测) | [op-0016](operations/op-0016-m1-e2e-reliability-security-artifacts-v050rc5.md) · [failures](failures/README.md) · [ISSUES](ISSUES.md) · [回归 analyze](comparisons/engine-0.5.0-rc4-vs-rc5-analyze.md) |
| `op-0017` | 2026-12-31 11:12 | `af2c4a9` | 20 题不可变盲测集 & Hybrid Router 兜底 (`engine-0.5.0-rc5 -> 0.5.0-rc6`, rebased onto `v0.6.0`) | 新建 `e2e_blind_v1` 20 题真实盲测（12 口语/否定路由 + 8 未见异构仓），先裸跑 `rc5` 暴露真实短板，再补齐 `infer_signals` 否定/无仓护栏与 `fallback_model_tier` 异步真兜底（刻意不对未见生态过拟合） | 已有盲测前后实测 (`e2e_blind_v1` 路由 50.0%->95.0%, 整题 20.0%->65.0%, 已知 7 题边界归档 `fail-004`/`ISS-030`, 5套回归门禁全 100%, 57/57 单测) | [op-0017](operations/op-0017-hybrid-router-and-blind-benchmark-v050rc6.md) · [对比 blind](comparisons/engine-0.5.0-rc5-vs-rc6-blind.md) · [fail-004](failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) · [ISSUES](ISSUES.md) |
| `op-0018` | 2026-12-31 11:36 | `a3cc294` + `d8b3a6f` | MCP Server、打包发版与 CI 收口 (`v0.6.0`, PR #1) | 合并 PR #1（零依赖 `adt serve-mcp` stdio 服务端、`adt init`、包内 `defaults/`、MIT LICENSE、GitHub Actions Python 3.10–3.12 CI），变基合入 `e2e_blind_v1` 与 Hybrid Router，并统一 `README.md` 回归门禁 vs 盲测分账口径 | 已有实测 (`62/62` 单测全绿，5 套回归门禁 100%，20 题盲测路由 95.0% / 整题 65.0%) | [README.md](../README.md) · [ci.yml](../.github/workflows/ci.yml) · [fail-004](failures/fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) |
| `op-0019` | 2027-01-01 14:15 | `a5800f8` | M2 真公网 LLM 10 题 Before-vs-After 实测 & `ISS-031`~`ISS-034` 修复 (`v0.6.3`) | 基于真实 `gpt-6.3-astra` API 跑通 10 题 `m2_real_e2e_v1` Before-vs-After 对照：修复 `OpenAICompatExecutor` 跨节点失忆、落地目标相关性排序与分段续读、修正 Fallback 恢复统计与终节点 F1 评估，并填实 README 真实模型实测表 | 已有真 `live_api` 实测 (ADT F1 `33.2%->69.6%` 10/10 胜单轮 `48.9%`, P50 `116.4s->42.4s`, 代价 Token `2.72x` & P95 `321.2s`, `75/75` 单测) | [op-0019](operations/op-0019-m2-live-api-before-vs-after-v063.md) · [三方对比](comparisons/m2-live-before-vs-after-gpt63.md) · [fail-005](failures/fail-005-live-api-amnesia-and-blind-reads.md) · [ISSUES](ISSUES.md) |
| `op-0020` | 2027-01-01 14:45 | *(本次提交)* | 快慢模型混搭 + 最小输入裁剪 + 靶向重试 (`v0.6.4`) | 落地 `_compact_tool_facts`/`_compact_blackboard` 按 tier 裁剪输入、靶向 Gatekeeper 重试复用合法上游节点与分模型 Token 统计；实跑 `gpt-6-sol` + `gpt-6.2-sol` + `gpt-6.3-astra` 10 题真 API 混搭 | 已有真 `live_api` 四方实测 (总 Token `-41.1%`, 输入 `-40.2%`, 重模型 Token `91.4k` 比单轮 `105.4k` 还低 `13.3%`, P50 `34.9s` 快单轮 `32.9%`, P95 `-46.5%`, F1 `61.6%` 仍胜单轮 `+12.7pp`, `78/78` 单测) | [op-0020](operations/op-0020-tiered-models-and-prompt-pruning-v064.md) · [四方帕累托](comparisons/m2-live-4way-pareto-gpt63-tiered.md) · [混搭单轮](comparisons/m2-live-tiered-single-vs-adt.md) |
