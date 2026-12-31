# `fail-001`：`git_diff_summary` 绕过 `ISS-016` 密钥护栏直接裸吐 `.env` 明文

- **发现日期**：2026-12-31
- **关联 Issue**：`ISS-024`（P0 安全缺陷）
- **基线版本**：`v0.5.0-rc4`（commit `dca0cee`）
- **触发场景**：准备在包含 `M .env` 的真实 Go 仓库（`CQUPT-auto-c-train`）上执行 `branch_build_fix` 端到端测试前的源码审计。

## 1. 故障现象
- `v0.5.0-rc2`（`ISS-016`）仅在 `read_file_safe()` 与 `search_code()` 中拦截了 `.env` / `*.pem` / `*.key` 等敏感文件；
- `git_diff_summary()` 直接调用裸命令 `git diff --unified=2` 与 `git diff --stat`，未排除敏感路径也未过滤 diff hunk，只要目标仓库存在未提交的 `.env` 改动，明文密钥会被直接灌入 `diff_excerpt`、CLI stdout 与 `.adt/sessions/` 持久化文件。

## 2. 技术根因
- 密钥拦截只做在了读文件/搜索入口，遗漏了同样读取仓库文件内容的 `git diff` 子进程工具；
- 同时 `read_file_safe()` 与 `gatekeeper.py` 使用 `str(target).startswith(str(root))` 做越界判断，存在 `/path/repo` 匹配 `/path/repo_evil` 的前缀碰撞风险。

## 3. 修复与回归验证（`v0.5.0-rc5`）
- `git_diff_summary()` 解析 `git status --porcelain` 时先剥离 `_is_secret_file()` 命中的路径，向 `git diff --stat` / `git diff --unified=2` 追加 `:(exclude)<path>`，并叠加 `_filter_secret_diff_hunks()` 二次过滤与 `_redact_inline_secrets()`（私钥块 / `sk-*` / `ghp_*` / `AKIA*` 脱敏）；
- 统一引入 `is_within_root()`（基于 `Path.relative_to()`）替换所有 `str.startswith` 越界判定，并收紧 `_is_safe_test_cmd()` 拒绝 `python3 -c` / `node -e` / `go run` 等非测试子命令；
- **真实仓库复测（`CQUPT-auto-c-train`）**：`redacted_secret_files=['.env']`，`diff_stat`、`diff_excerpt`、`_full_diff` 中 `.env` 出现次数全部为 `0`；
- **回归单测**：`tests/test_v05_rc5_m1_reliability_and_e2e.py::test_iss024_git_diff_excludes_secret_files_and_redacts_inline_secrets`、`test_fail_closed_path_prefix_collision_and_command_whitelist`。
