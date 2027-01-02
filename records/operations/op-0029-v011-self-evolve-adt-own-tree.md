# 操作留底 `op-0029`：真吃自家狗粮——ADT 自我进化默认树与门禁回填（`v0.1.1 -> v0.1.2`）

- **日期时间**：2027-01-02 19:45 +08:00
- **分支**：`feat/v0.11.0-self-evolve-own-tree`（基线 `origin/main` = `94d685e`，`v0.10.0` 已合并推送）
- **运行耗时 / 预算**：`31m 08s` · `cumulative_cost_usd=$13.767465`（预算上限 `$16.0`，`budget_exhausted=False`）
- **模型与单价**（3 元组 `[input, output, cached_read]` per 1M）：
  - `fast`: `gpt-6-sol` (`[2.0, 10.0, 0.2]`)
  - `balanced`: `gpt-6.2-sol` (`[2.0, 10.0, 0.2]`)
  - `strong`: `gpt-6.2-astra` (`[8.0, 40.0, 0.4]`)
  - `mutator`: `gpt-6.3-astra`（消耗 `96,342 tok`）
- **原始产物**：[EVOLUTION_REPORT.md](../runs/evolve-self-adt-v011-live/EVOLUTION_REPORT.md) · [lineage.json](../runs/evolve-self-adt-v011-live/lineage.json) · [experience_log.jsonl](../runs/evolve-self-adt-v011-live/experience_log.jsonl)

## 1. 任务设计与客观评测
- **Gen 0**：直接快照 `src/adt/defaults/tree.yaml`（`v0.1.1`）+ 7 份默认岗位 Prompt，目标仓即 `agent-decision-tree` 本身（全程只读 `proposal_only`）。
- **数据集**：`12 train.jsonl` + `8` 严格隔离 `test.jsonl`（零 ID/目标重合，`branch_analyze`: 9/6，`branch_build_fix`: 3/2）。
- **客观评分器**（零 LLM 裁判）：`score = 0.25 * route_ok + 0.25 * gatekeeper_ok + 0.50 * referenced_files_F1`；`passed = route_ok and gatekeeper_ok and recall == 1.0 and f1 >= 0.66`。
- **顺手发现的既有路由隐患**：预检时发现 `infer_signals` 匹配中文裸词 `"异常"` 即标 `has_traceback=True`，导致 `"审计...隔离单次工具异常"` 等纯审计/补丁题被误劫持进 `fast_path_debug`。本轮为满足预检契约先调整了 `self-tr-11` / `self-te-04` / `self-te-07` 措辞，后续应修掉 `infer_signals` 该正则缺陷。

## 2. 真实 `live_api` 自我进化曲线（双口径 USD 严格分列）

| Gen | Genome ID | Train Score / Pass | **Held-Out Score / Pass** | Held-Out Avg Latency | 总 Token (Train+Test) | 重模型 Token | 无缓存目录价 USD | 实付含缓存 USD | Overfit |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Gen 0 | `gen-0` | `69.7% / 33.3%` | **`66.0% / 25.0%` (2/8)** | `48,101.1 ms` | `339,822` | `209,291` | `$2.68974` | `$2.62712` | `False` |
| Gen 1 | `gen-1-cand-2` | `73.3% / 41.7%` | **`75.4% / 50.0%` (4/8)** | `49,309.2 ms` (`+2.5%`) | `366,986` (`+8.0%`) | `204,354` (`-2.4%`) | `$2.75658` (`+2.5%`) | `$2.63218` (`+0.2%`) | `False` |
| Gen 2 | `gen-2-cand-1` | **`74.4% / 50.0%`** | **`75.0% / 62.5%` (5/8)** | **`32,163.6 ms` (`-33.1%`)** | `375,255` (`+10.4%`) | `224,590` (`+7.3%`) | `$2.86551` (`+6.5%`) | `$2.55613` (`-2.7%`) | `False` |

## 3. ADT 自己抓出的真实缺陷
- 原始 `src/adt/defaults/prompts/repo_mapper.md` 强制写死 **`referenced_files 列出 3~8 个最关键的真实相对路径`**，逼着上游测绘员在单文件局部问题里硬凑 3~8 个文件噪音，严重污染下游 `code_reader`/`architect` 的 F1 与锚定。
- Gen 1 与 Gen 2 连续重构 `repo_mapper.md`：
  1. 取消 `3~8` 最低引用数（单文件足够就只列一个，允许空列表）；
  2. 分离可缓存中性 `data.modules` 与直接证据 `referenced_files`，并引入 `implementation / import / directory` 证据分级 `data.navigation_hints`；
  3. 限定局部问题最多额外 `2` 次 `list_dir` + `2` 次 `read_file` 定向取证，拿不到锚点如实写 `data.verification_limit`。
- `failed_calls`（`Timeout after 90.0s`）也从 Gen 0 的 `train=1, test=1` 降到 Gen 2 的 `train=0, test=0`。
- **机制统计**：`minibatch_pruned=1`（`gen-3-cand-1` 在 `6/12` 提前剪枝，`0.706 -> 0.692`），`merges_attempted=1 / promoted=0`（`gen-1-merge-1` 得分 `72.3%` 不敌单改 `repo_mapper` 的 `73.3%`），`frontier_parent_switches=0`；Gen 3 仅返回 1 条有效提案（`all_candidates=6`）。

## 4. 诚实代价披露（双口径立功）
- **无缓存目录价 USD 微涨 `+6.5%`（`$2.68974 -> $2.86551`）**，总 Token `+10.4%`、重模型 Token `+7.3%`；只看实付含缓存 USD（`-2.7%`）会误以为还省了钱，靠 `v0.10.0` 新增的双口径目录价抓出了真实开销代价（换来的是盲测全对率 **`+37.5pp`**、`2/8 -> 5/8` 和盲测平均延迟 **`-33.1%`**）。
- 样本量 `N = 8` 盲测仍有采样波动，且 `Gen 0` 的 `failed_calls` 各自为 `1`，对平均延迟也有一定放大影响。

## 5. 严格门禁回填判定：**PASS（已回填）**
1. `final_champion_id != "gen-0"`：`gen-2-cand-1` ✅
2. `overfit_warning == False` 且盲测得分 `0.750 >= 0.6604`（全对率 `25.0% -> 62.5%`，延迟 `-33.1%`）✅
3. 零结构删除：仅改动 `prompts/repo_mapper.md`，`tree.yaml` 拓扑与规则完全保留（版本号升至 `0.1.2` / `parent_version: "0.1.1"`）✅
4. 同步回填 `src/adt/defaults/` 与 `config/tree.yaml` + `prompts/repo_mapper.md` 后：
   - 更新 `tests/test_engine_and_comparator.py` 对 `config/tree.yaml` 版本号断言（`0.1.1/0.1.0 -> 0.1.2/0.1.1`）；
   - **`Ran 110 tests in 12.315s — OK`**；
   - **5 套 CI 确定性回归门禁全部 `1.0`**（`analyze=51.3ms`, `polyglot=83.6ms`, `web=75.2ms`, `build_fix=466.1ms`, `gateway_routing=1.0/1.0/1.0`）。

## 6. 收尾 Bug 修复与 `v0.11.0` 发版
- 修复 `src/adt/engine/tree_engine.py` 中 `infer_signals` 的既有误劫持缺陷：新增 `_TRACEBACK_RE`（`Traceback` / `*Error:` / `*Exception:` / `报错:` / `异常堆栈` / `stack trace`），且受 `not concept_without_repo` 约束，避免 `"审计...工具异常"`、`"异常退出"` 等日常中文词误标 `has_traceback=True` 劫持进 `fast_path_debug`。
- 在 `tests/test_v011_self_evolve_adt_task.py` 新增回归单测 `test_infer_signals_does_not_hijack_chinese_exception_noun`（覆盖误劫持负样本 + 4 类真堆栈正样本）。
- 版本号（`src/adt/__init__.py`、`pyproject.toml`）升至 `0.11.0`；全量回归 **`Ran 111 tests in 12.327s — OK`**，5 套 CI 门禁全部 `1.0`，`e2e_blind_v1` `route_accuracy=0.95` / `gatekeeper_pass_rate=0.95` 零回归。
