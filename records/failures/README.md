# 真实端到端失败样例库（Sanitized Real-World Failure Cases）

> **建立原则（遵循 `records/LEDGER.md` 严禁硬编铁律）**：
> 本目录归档在**真实本地/开源仓库端到端运行**中实际撞出的失败、安全漏洞、上下文退化与性能缺陷（全部脱敏，绝不含真实密钥或隐私数据）。每条样例必须包含：**复现环境、故障现象（带实测数据）、技术根因、修复方案与回归单测**。

## 失败样例索引

| 编号 | 日期 | 触发仓库 / 场景 | 关联 Issue | 严重度 | 故障摘要 | 回归验证 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [fail-001](fail-001-git-diff-secret-leak.md) | 2026-12-31 | `CQUPT-auto-c-train`（`M .env` 脏工作区） | `ISS-024` | P0 | `git_diff_summary` 绕过 `ISS-016` 密钥护栏，直接裸吐 `.env` 明文 | `test_iss024_git_diff_excludes_secret_files_and_redacts_inline_secrets` + 真仓复测 |
| [fail-002](fail-002-107kb-handoff-bloat-and-truncated-diff.md) | 2026-12-31 | `memory-vault`（`branch_build_fix`, `+1158/-58`） | `ISS-025` / `ISS-027` | P1 | 单步 CLI 输出因 3x~7x 重复暴涨至 `107.6 KB`，真实 467 行 diff 静默丢失且单测白跑 3 遍（12.1s） | `test_iss025_*` / `test_iss027_*` + 真仓前后对比 |
| [fail-003](fail-003-blind-downstream-header-repeats.md) | 2026-12-31 | `memory-vault`（`branch_analyze`, `depth=deep`） | `ISS-026` | P1 | `repo_mapper -> code_reader -> auditor` 三节点盲目复读相同 3 个文件的 60 行 import 头，漏读核心 `lib/store.py` | `test_iss026_*` + 真仓覆盖率 `3 -> 9` 文件 |
| [fail-004](fail-004-blind-suite-scope-negation-and-unseen-ecosystems.md) | 2026-12-31 | `e2e_blind_v1`（20 题不可变盲测集） | `ISS-029` / `ISS-030` | P1/边界 | 盲测暴露口语/否定路由初测仅 `50%`（修后 `95%`，局部否定仍挂 1 题）+ 5 个未见生态与 `Makefile` 诚实掉分（整题 `65.0%`） | `test_v05_rc6_*` + `rc5-vs-rc6` 对比 |
| [fail-005](fail-005-live-api-amnesia-and-blind-reads.md) | 2027-01-01 | `m2_real_e2e_v1`（`gpt-6.3-astra` 10 题真 API） | `ISS-031` ~ `ISS-034` | P0/P1 | 首个真 API 10 题实测暴露 `OpenAICompatExecutor` 节点失忆与盲目读入口导致 ADT 败给单轮（F1 `33.2%` vs `43.2%`，通过率 `50%`） | `test_v063_*` + 同题真 API 复测反超（F1 `69.6%` vs `48.9%`, 10/10 胜） |
