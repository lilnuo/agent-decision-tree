# 开发日志（Development Log）

> 按时间顺序记录 `agent-decision-tree` 从想法到可运行工程的每一步决策、踩坑与实战复盘。

---

## 2026-12-29

### Phase 1：立项与架构收敛（`op-0001` ~ `op-0003`）
- **起点**：目标定位为面向个人日常「代码工作 / 项目分析 / 深度学习」的决策树多智能体框架，并明确提出 **自我迭代（RSI）+ 迭代后说出不同并量化对比** 的核心诉求。
- **调研与吸收**：对比了 GitHub 上的 `Agentic-Behavior-Trees`、`ReAcTree`、`AFlow`、`EvoAgentX`、`ADAS`、`Darwin Gödel Machine (DGM)` 与 `OpenEvolve`，吸收了 5 个关键工程设计：
  1. 行为树控制原语（`sequence` / `parallel` / `fallback` / `decorator` + `Blackboard`）；
  2. 版本档案树（`archive/`），保留有潜力的中间版本；
  3. 经验库与只读评测基准（`benchmarks/`），防 Reward Hacking；
  4. 控制变量分层迭代（`L1 节点 / L2 路由 / L3 拓扑`）；
  5. 调用链速度护栏（规则前置 + 快路径短路 + 并行扇出 + 仓库缓存 + 延迟退化门禁）。
- **立下留底铁律**：专门建立 `records/` 目录（`LEDGER.md` / `operations/` / `comparisons/` / `runs/`），规定**逢改必留底、两版必对比、无实测数据一律标 `N/A` 严禁硬编**。

---

### Phase 2：v0.2 脑子解耦引擎落地与首次真实对比（`op-0004` ~ `op-0005`）
- **关键决策（脑子解耦，双模通吃）**：
  - 讨论后明确：不能把系统绑死在某个弱鸡外部 API 上。因此引擎层只依赖 `NodeExecutor` 抽象协议，同时提供：
    - `LocalDeterministicExecutor`（0 API 成本本地事实基线）
    - `HostBridgeExecutor`（借力当前强模型宿主如 Antigravity / Cursor / Claude Code）
    - `OpenAICompatExecutor`（随时可插独立 API / 本地 Ollama）
- **环境踩坑与务实取舍**：
  - 本机 Python 3.12 的 `pip` 因缺少系统证书链无法安装 `PyYAML`。没有硬折腾环境，而是顺手写了个内置 YAML 子集解析器作为 fallback（装了 PyYAML 自动优先用，没装 0 依赖照样跑），整个项目实现 **零外部依赖**。
- **首次真实基准直接立功（`v0.1.0 -> v0.1.1`）**：
  - 跑 `benchmarks/analyze_v1.json` 第一把就抓出 `v0.1.0` 的真 Bug：`bench-04` 题干含“失败”二字，被 `has_traceback or has_error_log` 误劫持进 `fast_path_debug`，路由准确率掉到 `83.3%`。
  - 只改 L2 路由层 1 行条件升级至 `v0.1.1`，路由准确率回到 `100.0%`，缓存命中 `2 -> 3`，代价是 P50 延迟因不再误短路而从 `28.088 ms` 升至 `35.860 ms`（全部如实入账）。

---

### Phase 3：真实异构仓库（Go 项目）实战压测与 `v0.2.1` 修复（`op-0006`）
- **实战目标**：拉取用户自己的真实 Go 项目 `lilnuo/CQUPT-auto-cpp-train`（27 个 `.go` 文件 + 1 个辅助 Python 脚本 `ocr/ocr_captcha.py`）用 `--executor host` 跑全链路深度分析。
- **残酷但超值的收获**：只拿自己仓库测自己框架永远看不到盲区——异构 Go 项目 36 ms 就把 `engine-0.2.0` 的 **4 个真问题**（`ISS-001` ~ `ISS-004`）全照出来了：
  1. `dep_scanner` 没认出 Go，反把项目认成了 Python；
  2. `detect_entrypoints` 漏掉了 `main.go` 和 `server/main.go`；
  3. 不传 `--search-query` 时 `code_reader` 吐出空搜索，交给宿主的交接包里没有真实源码；
  4. `HostBridgeExecutor` 一次性把 3 个待接管节点全跑完，没有分步暂停接力机制。
- **先留基线再修（拒绝先射箭再画靶）**：
  - 先抽象出独立的 `tests/fixtures/mini_go_repo` 与只读基准 `benchmarks/polyglot_v1.json`，在**未改引擎代码前**先跑出 `engine-0.2.0` 的真实烂成绩（技术栈识别 `0.0%`、代码入口 `50.0%`、无查询词源码上下文 `0.0%`）存进 `records/runs/engine-0.2.0/`；
  - 再一次性修完 `ISS-001` ~ `ISS-004` 升级为 `engine-0.2.1`，复跑两套只读基准 + 复测 `CQUPT-auto-cpp-train`：
    - `polyglot_v1` 三项工具质量指标全部跃升至 **`100.0%`**；
    - `analyze_v1` 回归测试路由与闸门保持 **`100.0%`**；
    - 实测代价也清晰记录：`polyglot_v1` 平均本地耗时 `+14.855 ms`（`41.513 ms -> 56.368 ms`），`analyze_v1` 平均本地耗时 `+9.782 ms`（`31.313 ms -> 41.095 ms`），换来真实的源码读取与结构符号提取。
- **下一步观察点**：
  - 当前 `engine-0.2.1` 的核心工具链和宿主分步接力已经靠谱；下一阶段可以进入 `v0.3`：**自动 Reflector 复盘器 + Experience Log 经验库 + Evolver 提案生成**，或者扩展更多语言/实战场景基准集。

---

### Phase 4：反哺真实项目修复 + 第二轮迭代压测与 `v0.2.2` 提速（`op-0007`）
- **先用分析结果反哺真实仓库**：将上一轮审计在 `lilnuo/CQUPT-auto-cpp-train` 挖出的两大高危/中危问题（HTTP API 缺鉴权与公网监听护栏、`ai.generate` 无视上游 `ctx` 取消信号）直接落地修复，新增 4 个 Go 单测并全量通过 `go vet ./...` 与 `go test ./...`，推送至 `master`（`316f483`）。
- **第二轮迭代压测（Step-2 宿主接力 + 复查对比报告）又抓出 3 个真问题（`ISS-005`~`ISS-007`）**：
  1. **重复扫盘**：同一任务里 `os.walk` 最多跑 5 遍，`tool_only` 未走缓存，且宿主接力恢复时已完成的 `repo_mapper` 仍白白花了 `14.693 ms` 重复扫盘；
  2. **入口噪音**：`tools/aitest/main.go` 抢占了 `code_reader` 前 3 个源码读取名额；
  3. **对比器文案瑕疵**：`analyze_v1` 未声明的断言被笼统标成“当前执行模式未产生”。
- **`engine-0.2.2` 一次修完并实测验证（全部指标全绿 + 延迟暴降）**：
  - 共享单次 `list_dir` 索引 + `tool_only` 接入 `RepoCache` + 宿主已完成节点跳过重复磁盘扫描 + `tools/` 等辅助目录降权；
  - **`polyglot_v1` 对比（`0.2.1 -> 0.2.2`）**：三项识别质量保持 **100.0%**，同时平均延迟 **`56.368 ms -> 33.797 ms`（-40.0%）**，P95 **`-44.3%`**；
  - **`analyze_v1` 对比（`0.2.1 -> 0.2.2`）**：全部质量指标保持 **100.0%**，平均延迟 **`41.095 ms -> 29.241 ms`（-28.8%）**，缓存命中 **`3 -> 6`**；
  - **`CQUPT-auto-cpp-train` Step-2 复测**：`repo_mapper` 恢复耗时从 `14.693 ms` 压到 **`0.086 ms`**，`code_reader` 自动读取的核心源码从 `tools/aitest/main.go` 升级为 **`['main.go', 'server/main.go', 'ai/ai.go']`**。

---

## 2026-12-30

### Phase 5：前端/JS 异构仓库（`baozou-plant`）实战与 `v0.2.3` 修复（`op-0008`）
- **实战目标**：拉取用户纯原生 Web 游戏仓库 `lilnuo/baozou-plant`（`index.html` + `app.js` + `coop.js` + 5,533 行自动打包的 `bundle.js`）进行实战审计，一边抓出该游戏 5 处真 Bug，一边把 `engine-0.2.2` 的 2 个前端盲区（`ISS-008`、`ISS-009`）当场照出：
  1. `detect_entrypoints` 返回 `[]`，漏掉 `index.html` 和 `app.js`；
  2. `bundle.js` / `*.min.js` 这类打包产物抢占了手写源码读取与符号提取名额。
- **先留烂基线再修**：新增自包含前端夹具 `tests/fixtures/mini_web_repo` 与只读基准 `benchmarks/web_v1.json`，先用未改动的 `engine-0.2.2` 跑出真实基线（技术栈 `0.0%`、入口 `0.0%`、手写源码优先率 `0.0%`、延迟 `41.368 ms`）；修完升至 `engine-0.2.3` 后复跑：
  - `web_v1` 三项前端识别与降噪指标全部跃升至 **`100.0%`**，同时延迟反降到 **`29.756 ms`（-28.1%）**；
  - `polyglot_v1` 与 `analyze_v1` 回归全部保持 **100.0%** 满分；
  - `baozou-plant` 复测精准抓出入口 `["app.js", "index.html"]` 与核心手写源码 `["app.js", "index.html", "coop.js"]`。

---

### Phase 6：落地多供应商 LLM 网关路由子层与旧方案 A/B 实测对比（`op-0009`，`engine-0.2.4`）
- **起点**：结合 2026-12-30 AI 日报工程观察（OpenRouter 百度 DeepSeek V4.1 Flash 限时 1 折高 P90 延迟/未标量化与机房、Kimi K3.2 Flash 低缓存读单价与 max 档 38s TTFT、PrimaLabs/Tenstorrent 突发涨价），把“先过硬门槛 -> 再算缓存敏感有效价 -> 有序 Failover 与熔断 -> 每步留轨迹”沉淀为 `agent-decision-tree` 的正交网关决策子层，不污染上层业务行为树。
- **关键工程设计**：
  1. `config/providers.yaml` + `src/adt/gateway/router.py`（零外部依赖）：硬门槛（熔断/P90/TTFT/量化/机房/JSON/上下文）+ 有效账单公式 + 多轮会话前缀缓存粘性（`sticky_provider_id`，避免跨供应商抖动把 KV 缓存打成 0% 命中）；
  2. 挂接 `OpenAICompatExecutor` 与 `NodeTrace`/`TaskState`，记录每跳 `gateway_trace`、token 拆分（`prompt/cached/completion`）与实际成本；
  3. 新增只读基准 `benchmarks/gateway_routing_v1.json`（10 题）并在同套考题下跑通 `naive_cheapest` vs `gated_effective_cost` 实测对比。
- **实测结论与诚实记账**：
  - 最优供应商命中率 `10.0% -> 100.0%`，硬门槛合规率 `25.0% -> 100.0%`，可恢复请求成功率 `77.8% -> 100.0%`，故障 Failover 恢复率 `0.0% -> 100.0%`，熔断零浪费直跳率 `0.0% -> 100.0%`，路由器 CPU 开销仅 `0.0395 ms`；
  - 同等合规前提下，高缓存命中场景（`gw-02`，85% 命中）新方案比“只看标称输入价”实省 **13.8%**（`\$0.008600 -> \$0.007410`）；
  - 全集平均单次成本从 `\$0.001719` 升至 `\$0.004660`，真实原因是旧方案把 6 题违规塞进了 `int4` 陷阱节点且 2 题直接报错，新方案拒绝违规低比特并兜底救活故障请求；
  - 既有 `analyze_v1`、`polyglot_v1`、`web_v1` 回归质量全部保持 **100.0%**，单测 `11 -> 17` 全部通过。

---

### Phase 7：`v0.3.0` 离线自我迭代闭环落地（`op-0010`）
- **核心设计原则（双轨自审，不瞎改）**：
  - `Reflector` 读完真实跑分 JSON 与 `archive/experience_log.jsonl` 后先自审分流：
    - **小偏差、单一明确配置层问题** -> `auto_iterate`，`Evolver` 生成保留注释的单层 YAML 候选、跑只读基准、出无硬编对比报告、过延迟与质量门禁才晋级候选（否则 `auto_rollback`）；
    - **大分歧、多目标权衡（如成本 vs 合规/延迟）或触及 `engine_code` 边界** -> `paused_for_direction`，绝不越权乱改，暂停输出结构化方向选项，等用户通过 `--choose <option_id>` 拍板后再执行单层实验。
- **端到端实证**：
  - 对历史 `v0.1.0` 运行数据执行 `adt evolve`，引擎全自动抓出 `bench-04` 误劫持并自动产出 `0.1.0-exp-0001`（路由准确率 `83.3% -> 100.0%`，P95 `-7.4%`，`promote_candidate`），自动入账 `archive/experience_log.jsonl`；
  - 对 `gateway_v1-gated` vs `gateway_v1-naive` 执行 `adt evolve`，准确识别多目标权衡并干净暂停吐出 3 条可选方向；
  - 四套只读基准全 100% 回归通过，总单测增至 `23/23`。

---

### Phase 8：`v0.4.0` 代码主干真闸门、网关动态遥测与 `ISS-010`~`ISS-011` 修复（`op-0011`）
- **补齐两处硬伤**：
  1. 堵死此前挂羊头卖狗肉的 `tests_pass_if_code_changed`（[gatekeeper.py](../src/adt/engine/gatekeeper.py)），在 [repo_tools.py](../src/adt/tools/repo_tools.py) 落地真实 `git_diff_summary()` 与白名单/防递归的 `run_tests_safe()`，并新增只读基准 `benchmarks/build_fix_v1.json`（含正向通过与负向强制拦截用例）；
  2. 新增 `ProviderTelemetryStore`（[telemetry.py](../src/adt/gateway/telemetry.py)），支持滑动窗口实测 P90 动态覆盖静态 `providers.yaml` 配置（可 JSONL 持久化），并与 `BehaviorTreeEngine` 的 `gatekeeper` 质检结果打通，供应商幻觉/格式失败率超标自动触发质量熔断。
- **实战再挖出 2 个真 Bug 并当场修完**：
  - `ISS-010`：节点 `use_cache: true` 在 `gatekeeper` 校验前就写进 `RepoCache`，导致质检失败重试时复读脏缓存；已补 `invalidate_agent_nodes()` 解决；
  - `ISS-011`：`build_fix_v1` 首跑抓出 `infer_signals()` 漏识别“修复/修改/bug”且被名词“项目”抢占“实现”意图（首跑路由仅 `50.0%`）；调整动词优先后 `build_fix_v1` 路由与单测拦截全部升至 **`100.0%`**。
- **全量验收**：5 套只读基准全部 **100.0%**，既有 3 套本地分析基准延迟均略有下降（-5.4% ~ -8.7%），总单测 **`29/29`** 通过。下一步（最终轮 `v1.0` 收口范围）暂不急于定版，待与用户讨论后决策。

---

### Phase 9：`v0.5.0-rc1` 候选版落地——宿主优先一键续跑 + `proposal_only` + `prompts/` SOP（`op-0012`）
- **产品定调确认**：与用户对齐后明确核心路线——日常优先宿主协作模式（API 仅作可选）、代码修改阶段目前严格只给修改方案不自动写盘、拆分独立 `prompts/` 岗位说明书、先发候选版 `v0.5.0-rc1` 经真实项目实战打磨后再定 `v1.0.0`。
- **核心落地**：
  1. `HostSessionStore`（`.adt/sessions/`）+ `adt resume <session_id> --summary ... --refs ...` + `adt sessions`，彻底干掉手拼 `resp.json`；
  2. `edit_file` / `write_file` 显式锁定 `proposal_only`，交接包自动给 `coder`/`debugger` 附加 `patch_proposal` 结构指引；
  3. 落地 7 份 `prompts/*.md` 专职岗位说明书并自动注入宿主交接包与 API 系统提示词。
- **验收**：总单测 **`33/33`** 通过，真实 CLI `run -> resume -> sessions` 冒烟与 5 套只读基准全部 **100.0%**。

---

### Phase 10：本机 8 仓库全量压测排雷与 `v0.5.0-rc2` 加固（`op-0013`）
- **压测价值凸显**：将 `v0.5.0-rc1` 对本机 8 个真实仓库一次性全量跑了一遍，当场照出 5 个单元测试测不出来的实战问题（`ISS-012` ~ `ISS-016`）：
  1. 隐藏点目录（如 `.chrome-profile`）排在 `a-z` 前吃光 `max_files=300` 导致 `CQUPT-auto-c-train` 核心目录全盲；
  2. `run_tests_safe` 全局递归锁错杀 `agent-decision-tree` 自身的子夹具单测；
  3. `__init__.py`、`_state.py`、抓包 HTML 抢占核心源码槽，且 `tests/fixtures/` 污染主技术栈；
  4. `CQUPT-auto-cpp-train` 双目录 `mac/go.mod` 单测漏探测、`memory-vault` 插件清单与 `mcp_server.py` 漏识别；
  5. 缺少 `.env` / 私钥防泄露读取护栏。
- **一次性修完并复测**：升级 `v0.5.0-rc2` 后，8 仓库全量复测全数纠偏（`c-train` Go 识别 `2 -> 30`、延迟 `-33.2%`，`adt` 自测单测转绿、延迟 `-25.3%`，`cpp-train` `go test` 跑通），5 套基准全 **100.0%**，单测 **`38/38`** 通过。下一步可引入外部异构开源仓库（TS/Rust/pytest）继续压测。

---

### Phase 11：4 个外部主流开源仓库跨生态压测与 `v0.5.0-rc3` 加固（`op-0014`）
- **跨生态盲区曝光**：浅克隆 `honojs/hono`（TypeScript）、`sharkdp/fd`（Rust）、`fastapi/typer`（Python）与 `charmbracelet/bubbletea`（Go 纯库）实测，`sharkdp/fd` 一次满分，其余 3 个暴露 4 个大仓库真问题（`ISS-017` ~ `ISS-020`）：
  1. `fastapi/typer` 因 `docs_src/` 字母靠前吃满 300 槽导致核心 `typer/` 目录被饿死；
  2. `hono` 的 `runtime-tests/` 与 `bubbletea` 的 `tutorials/` 抢占核心源码槽；
  3. `hono` 131 个 TS 文件符号提取归零（漏 `export type/const/barrel`）；
  4. `package.json` 的 `scripts.test` 未纳入单测计划探测。
- **修完原地复测全过**：升级 `v0.5.0-rc3` 后，4 个外部仓库全部精准命中核心业务源码且分析延迟全线下降 **8.4% ~ 41.4%**，5 套只读基准全 **100.0%**，总单测 **`42/42`** 全绿。目前已具备与用户共同审阅并拍板是否封 `v1.0.0` 的工程底气。

---

### Phase 12：4 个极端异构开源仓库压测与 `v0.5.0-rc4` 收口（`op-0015`）
- **专打死穴补齐基数**：拉取 `google/gson`（Java 7 层深目录）、`fmtlib/fmt`（C++ CMake）、`colinhacks/zod`（TS `packages/*` Monorepo）与 `modelcontextprotocol/servers`（TS+Py 混合仓），当场炸出 `ISS-021` ~ `ISS-023`（`max_depth=4` 把 Java 截瞎、纯库项目多 `README.md` 占满源码槽、`packages/bench` 与 `packages/docs-v3` 抢槽、`support/build.gradle` 污染技术栈）。
- **修完原地复测全绿**：`google/gson` Java 识别 `2 -> 79` 并读出核心源码、`colinhacks/zod` 精准锁定 `packages/zod/src/index.ts`、`fmtlib/fmt` 读满 3 份核心 C++ 文件并识别 `ctest`。累计 **16 个跨 8 大生态真实仓库** 全部过关，总单测 **`45/45`**，5 套基准全 **100.0%**。静态工具层压测正式收口，可平稳转入 `ROADMAP_v1.0.md` 的端到端阶段（M1/M2）。

---

### Phase 13：首次真仓端到端实战排雷 + M1 工程级可靠性全量收口（`v0.5.0-rc5`, `op-0016`）
- **先拿真仓裸跑炸出 5 条离线单测测不到的真雷（`ISS-024` ~ `ISS-028`）**：
  - 在真实工作区 `memory-vault`（含 5 文件 `+1158/-58` 未提交改动 + 真 `unittest`）走通 `branch_analyze --depth deep` 与 `branch_build_fix` 两条完整 `host` 端到端链路，并审计 `CQUPT-auto-c-train`（含 `M .env`），当场抓出：
    1. **P0 安全漏洞**：`git_diff_summary` 绕过 `ISS-016` 裸吐 `.env` 明文；`read_file_safe`/`gatekeeper` 存在 `str.startswith` 前缀碰撞；`_is_safe_test_cmd` 未拦 `python3 -c` / `node -e` / `go run`；
    2. **上下文爆炸与静默丢信息**：Step 2 (`debugger`) 单步 stdout 因 3x~7x 重复膨胀到 **`107,566 B`**，同时 467 行真实 diff 被截断在 120 行且未落盘 artifact；
    3. **下游盲目复读**：`repo_mapper -> code_reader -> auditor` 连读 3 遍相同 3 个文件的 60 行 import 头，漏读核心 `lib/store.py` / `lib/facets.py`；
    4. **单测白跑 3 遍**：同工作区未改盘却跑了 3 遍 4 秒 `unittest`（总 `12.1s`），且 `final_gatekeeper` 耗时未入 `traces`；
    5. **状态与崩溃恢复缺口**：暂停态误报 `gatekeeper_passed: True`，`HostSessionStore` 裸写非原子且无中途异常断点保护。
- **一次性工程级打穿并真仓原样复测**：
  - 落地 `src/adt/engine/artifacts.py`（原子写盘 + 大输出自动落盘 `.adt/sessions/<sid>/artifacts/`）、严格路径/命令/diff 密钥防线、跨步靶向读盘（含 `--next-files`/`--next-query`）、`working_tree_fingerprint()` 安全单测复用、`on_checkpoint` 异常中断可幂等 `resume`，并建立 `records/failures/` 首批 3 条真实脱敏失败样例。
  - **同仓同链路前后实测结果**：
    - `branch_build_fix` Step 2 stdout：**`107.6 KB -> 28.1 KB`（`-73.9%`）**；完整 467 行 diff（`39.1 KB`）与完整测试日志自动落盘；总测试耗时 **`12.15s -> 4.60s`（`-62.1%`）**；
    - `branch_analyze` 峰值 stdout：**`58.4 KB -> 22.6 KB`（`-61.3%`）**；覆盖不重复核心文件 **`3 -> 9` 份（`3.0x`）**；
    - `CQUPT-auto-c-train` `.env` 密钥泄露：**`0`**；总单测 **`53/53`** 全绿；5 套不可变只读基准全 **`100.0%`**。
  - **M1 工程级可靠性正式达标收口**，接下来可推进 M2（真实模型对照评测集）与 M3（CLI 打包与公开发布版 README）。

---

### Phase 14：打破“100% 幻觉”——20 题不可变盲测集与真实 Hybrid Router 兜底（`v0.5.0-rc6`, `op-0017`）
- **直面工程真相**：复盘发现此前 5 套离线基准仅 23 道确定性回归用例（属于 CI 回归门禁，本就该 100% 绿），绝不能冒充真实泛化能力。新建 20 题不可变盲测集 `benchmarks/e2e_blind_v1.json`（12 口语/否定/对抗路由 + 8 未见异构生态仓）。
- **零提前调参裸跑 `v0.5.0-rc5` 现原形**：路由准确率骤降至 **`50.0%` (10/20)**（口语 12 题仅 `2/12`），未见生态识别 `28.6%`，整题全维度通过率仅 **`20.0%` (4/20)**，同时挖出 `tree.yaml` 里的 `fallback_model_tier: "fast"` 一直是死配置。
- **补齐真实 Hybrid Router（`v0.5.0-rc6`）且刻意不对未见生态过拟合**：落地否定词/无仓概念护栏、`route_confidence` 与异步 `_route_async` 真调用 `fallback_model_tier`；原地复测 `e2e_blind_v1` 路由由 **`50.0% -> 95.0%`**（唯一未过 `blind-02` 为局部否定 `"别动对外接口签名"`），整题通过率 **`20.0% -> 65.0%`**（其余 6 题为 Ruby/PHP/C#/Swift/Kotlin 与 `Makefile` 已知生态边界，已坦诚登记 `ISS-030` 与 `fail-004`）。总单测 **`57/57`** 全绿，5 套回归门禁维持 `100.0%`。

---

### Phase 15：M2 首个真实公网 LLM（`gpt-6.3-astra`）10 题 Before-vs-After 实测与逆转（`v0.6.3`, `op-0019`）
- **先裸跑 Before 暴露真雷（绝不跳过失败）**：接通真实 `gpt-6.3-astra` API 跑完 `benchmarks/m2_real_e2e_v1.json` 全部 10 题，Before 版 ADT 竟在 F1（`33.2%` vs 单轮 `43.2%`）和通过率（`50%` vs `90%`）上反被单轮直跑压制，顺藤摸瓜抓出 4 条仅在真实多跳 API 才暴露的硬伤（`ISS-031`~`ISS-034`：API 模式漏传 `upstream_blackboard` 跨节点失忆、盲目读入口且排重藏掉目标文件、Fallback 恢复误算失败、侦察并集稀释 Precision），全量归档至 `records/failures/fail-005-live-api-amnesia-and-blind-reads.md`。
- **精准修复后同题同模型跑 After 全面反超**：修复上述 4 项并补齐 `test_v063_*`（总单测 **`75/75`**），在完全相同的 10 题与 `gpt-6.3-astra` 上重跑 After 对照：
  - **ADT Before → After**：通过率 **`50.0% -> 100.0%`**，Precision **`20.5% -> 55.0%`**，F1 **`33.2% -> 69.6%`（`+36.4pp`）**，P50 延迟 **`116.4s -> 42.4s`（`-63.5%`）**；
  - **ADT After vs Fair Single-Agent Direct**：F1 **`69.6%` vs `48.9%`（`+20.7pp`，10/10 题全胜）**，Recall **`100.0%` vs `95.0%`**，P50 延迟 **`42.4s` vs `52.0s`（`-18.4%`）**；
  - **诚实记录工程代价**：总 Token 为单轮 **`2.72x`**（`287,208` vs `105,433`），4 跳 `branch_build_fix` P95 尾延迟 `321.2s` vs `94.2s`，为后续快慢分层模型路由优化指明方向。README 最后一行 `N/A` 正式填实为真实 `live_api` 数据。

---

### Phase 16：面向生产成本的快慢模型混搭 + 最小输入裁剪 + 靶向重试（`v0.6.4`, `op-0020`）
- **先剖析热点**：定位到 `m2-08`/`m2-10` 两道 4 跳题吃掉 `55.4%` 总 Token（Gatekeeper 重试清表重跑整树）与 180+ 文件目录刷屏。
- **工程降本落地**：`openai_compat.py` 增加按 tier 的最小输入裁剪与分模型 `provider_id` 记账；`tree_engine.py` 实现靶向重试复用已合法上游节点；跑通 `fast=gpt-6-sol` + `balanced=gpt-6.2-sol` + `strong=gpt-6.3-astra` 10 题真 API 混搭实测：
  - 总输入 Token **`-40.2%`**、总 Token **`-41.1%`**、重模型 `gpt-6.3-astra` 消耗 **`-68.2%`**（`91.4k`，比单轮直跑 `105.4k` 还低 `13.3%`）；
  - P50 延迟 **`34.9s`**（比单轮 `52.0s` 快 **`32.9%`**），P95 **`321.2s -> 172.0s`（`-46.5%`）**；
  - 质量折损诚实记录：F1 从全重模型 `69.6%` 温和回落至 **`61.6%`**，仍领先单轮 **`+12.7pp`**。总单测 **`78/78`** 全绿。

---

### Phase 17：方向回正 `v0.7.0`——真正的领域无关自进化决策树引擎（`op-0021`）
- **自我纠偏**：复盘发现此前 15 个版本外围基建越修越重，真正的 `Reflector/Evolver` 仍停留在 2 条死 `if` 规则。果断拉回初心，落地领域无关的自进化核心 `src/adt/evolution/auto_evolve.py` + `adt evolve-loop`（`TreeGenome` + 4 类 LLM 自主变异算子 + Train/Held-Out 严格防过拟合隔离 + 帕累托择优 + Mermaid 谱系图与逐代 `diff`）。
- **零人工干预真 API 首秀（`examples/issue_triage`, `30 train / 20 held-out`, 7分51秒）**：
  - 决策树自主走完 `Gen 0 → Gen 3`：盲测 Held-Out 得分 **`35.0% -> 95.0%`**（4 字段全对率 **`0.0% -> 90.0%`**），第 2 代自己从第 1 代被拦截的回滚经验里学会紧缩 SOP，第 3 代自己把 `classifier` 降级为 `fast` 模型（延迟 **`-30.9%`**、重模型 Token **`-38.5%`**），`OVERFIT=False`；
  - 顺手修掉首跑暴露的 `pareto_compare` 两处阈值边界并补单测，总单测达 **`86/86`**，同步重塑 `README.md` 首屏。

---

## 2027-01-02

### Phase 18：挥刀瘦身 `v0.8.0`——All-in 白盒自进化引擎 + 真实美元成本帕累托（`op-0022`）
- **审计拍板（Option A）**：确认旧版 `reflector.py`/`evolver.py` 与 `auto_evolve.py` 重复躺尸、`pr_review.py` 完全未接决策树内核，且 `v0.7.0` `Gen 3` 虽降了重模型 Token 但总 Token 暴涨至 `114,004`（Train `+205.4%`）。基于 `origin/main` 拉出干净分支 `feat/v0.8.0-refocus-self-evolving-engine`，保留原 `feat/v0.7.2-pr-review-pros-cons` 不动。
- **核心落地**：
  1. 清理 7 个冗余/跑题文件（`reflector.py`、`evolver.py`、`pr_review.py` 及对应单测/工作流），移除 `reflect` / `evolve` / `review-pr` 子命令，净减 `1,889` 行；
  2. 将 `GatewayRouter` 与真实 USD 成本定价（`--providers` / `--gateway-strategy` / `--tier-prices`）接进 `auto_evolve.py` 与 `adt evolve-loop`，升级 `pareto_compare` 支持美元成本择优与 Token 防爆上限，`EVOLUTION_REPORT.md` 新增 `Cost (USD)` 列；
  3. 双语 README 诚实补记 `v0.7.0` `Gen 3` 总 Token 异常注记（不动原始 JSON、不虚构新 `live_api` 数字），将仓库审计/MCP/`memory` 清晰定位为可选扩展。
- **验证**：`83/83` 单测全绿，5 套 CI 确定性回归门禁全部 `100.0%`；待配置 `ADT_API_KEY` 后补跑 `examples/issue_triage_strong_baseline` 真实美元帕累托实测。

### Phase 19：强基线真实美元帕累托实测收口（`op-0023`）
- **排雷修复**：首跑发现并修掉 3 个真实使用痛点——零依赖自动加载 `.env`（不覆盖已有变量）、macOS Python 3.12 CA 证书兜底（强制 `CERT_REQUIRED`）、Gen 0 全调用失败立即抛错不再盲调 Mutator。
- **反稻草人实测（`examples/issue_triage_strong_baseline`, `30/20`, 14m50s）**：手写 3 阶段全 `strong` 基线（起点 `95.0%/85.0%`, `$3.05100`）经 3 代进化后，Gen 1 细化 `severity_assessor` 推升盲测至 `100.0%/100.0%`，Gen 2 删节点掉分回滚，Gen 3 读取回滚经验改把 `policy_verifier` 降级为 `balanced`，最终盲测稳守 **`100.0%/100.0%`**、成本 **`$2.14844`（`-29.6%`）**、总 Token **`-3.6%`**、重模型 Token **`-39.0%`**、延迟微升 `+4.8%`、`OVERFIT=False`。

### Phase 20：GitHub 开源对标与 `v0.9.0` 进化内核升级（`op-0024`）
- **调研吸收**（MIT / Apache-2.0 友好开源，只学思想不抄代码）：对比 `gepa-ai/gepa`、`ShinkaEvolve`/`OpenEvolve` 与 FrugalGPT cascade，定位到 `v0.8.0` 的 4 处短板（Mutator 看不到中间节点轨迹、全量评估无剪枝与无预算熔断、单冠军贪心无血统交叉合并、静态切档无法运行时智能升档）。
- **核心落地**：逐节点 `node_traces` 精准归因、两阶段 Minibatch 级联快筛 + `--max-budget-usd` 硬熔断、非支配帕累托前沿池 + 零 LLM 成本 `try_lineage_merge`、以及运行时 `escalate_to_tier` / `escalate_when` 智能升档（含 `NodeTrace.model_tier` 按档精确计费）。本阶段零 API 花费，全量单测与 5 套回归门禁全绿。

### Phase 21：`v0.9.0` 零重跑 Minibatch 修复与强基线真 API 消融对比（`op-0025`）
- **实跑前堵漏**：给 `evaluate_genome_on_split` 补 `precomputed_by_index`，消除 Stage-1/Stage-2 重复评估并修正增量 USD 累计口径。
- **真 API 消融验证（`14m 42s`, `$12.58706` vs budget `$12.0`）**：
  - `gen-2-merge-1` 首次在真 API 触发并直接双杀双亲（`mutate_prompt` + `mutate_model_tier(escalate_to_tier=strong)` 合成 Train `96.7%` / USD `-30.9%`，0 额外 Mutator 调用）；
  - Gen 3 依据 `node_traces` 归因删掉冗余 `classifier`，终版 `gen-3-cand-2` 达成 **USD `$3.33006 → $1.89290`（`-43.2%`）、Token `-46.7%`、盲测延迟 `-25.7%`、Held-Out `91.2%/70% → 92.5%/80%`**；
  - 诚实暴露 3 处待微调点：2/6 提案超 `4,500` 字符限制失效（需写入 Mutator system prompt）、`minibatch_pruned=0` 未提速、预算检查未为最终 Held-Out test 预留缓冲（微超 `$0.587`）。

### Phase 22：`v0.10.0` P0+P1 加固、模块化拆分、异常收紧与 100 题多分支基准（`op-0027`）
- **Phase A (`a7d10bf`)**：补齐 AST `_` 私有属性拦截、升档契约自动注入与 `__escalation_draft__` 草稿透传、`--tier-prices` 3 元组缓存命中计费，以及激活 `pareto_frontier`（`pareto_inspirations` + 停滞切亲）。
- **Phase B**：
  1. 将 `1,920` 行 `auto_evolve.py` 拆分为 `genome.py` / `pareto.py` / `mutator.py` / `report.py` / `runner.py` 五个无环模块，`auto_evolve.py` 瘦身为 65 行向后兼容门面；
  2. 顺手抓出并修掉 Phase A 潜伏兼容 Bug：`runner.py` 用 `inspect.signature` 检测自定义 `mutator_override.propose` 是否接受 `pareto_inspirations`，消除 `test_v070` 在 `gen-0` 留存前沿时的偶发 `TypeError`；
  3. 收紧 `utils/paths.py`、`engine/tree_engine.py`、`genome.py`、`pareto.py`、`runner.py` 的非隔离宽泛 `except Exception`；
  4. 新增 `examples/support_router_multibranch/`（`50 train / 50 held-out`，`1` 快路径 + `3` 异构分支 + 动态升档，含对抗路由陷阱，`live_api` 如实标 `N/A`）。
- **验证**：`105/105` 单测全绿（`12.394s`），5 套 CI 确定性回归门禁全部 `100.0%`，`.env` 未跟踪；留本地分支待拍板合入/推送或补跑真 API。

### Phase 23：`v0.10.0` 多分支 100 题基准真 API 首跑（`op-0028`）
- **实跑前堵漏（`2e427bf`）**：发现非仓库链路 `_compact_blackboard` 丢掉了上游结构化 `data`、且多分支数据集缺少 `input_context`，先修完并通过 `106/106` 单测后再花钱开跑。
- **全机制真实触发（`14m 38s`, `$9.360239 / $16.0`）**：
  - `0/6` 提案失效；`gen-1-merge-1` 零成本合并双亲达成 Train `100.0%` / Held-Out `98.8% (98.0% pass)` / Train USD `-40.2%`；
  - `minibatch_pruned=2`（`gen-2-cand-1` 与 `gen-3-cand-1` 在 `16/50` 提前剪枝）；
  - `frontier_parent_switches=1`（Gen 3 切至被拒前沿节点 `gen-2-cand-2`，演化出 `gen-3-cand-2`）；
  - 运行时动态升档在 `incident_classifier` / `tech_triager` / `incident_commander` 均有真实触发；
  - 终版 `gen-3-cand-2`：Held-Out **`98.4%/94.0% → 98.8%/98.0%`**，重模型 Token **`-51.9%`**，含缓存 USD **`$2.71173 → $1.25017`（`-53.9%`）**，延迟 `+12.6%`，`OVERFIT=False`。
- **诚实短板**：含缓存 USD 降幅混入了网关缓存预热差（`billing_policy_checker` `$0.0093 → $0.0031/1k tok`），且 Gen 0 起点偏高（`96.4%/98.4%`）；后续可补“无缓存理论 USD”口径消除预热干扰。

### Phase 24：推送 `v0.10.0` 并完成 ADT 自我进化与门禁回填（`op-0029`）
- **发版推送**：`v0.10.0`（含双口径 USD 补丁 `cc9eea3`）合并进 `main` 并经 SSH 推送远端（`94d685e`）。
- **自家默认树进化（`examples/self_evolve_adt/`, `12/8`, `31m08s`, `$13.767465 / $16.0`）**：
  - ADT 自主发现出厂 `repo_mapper.md` 硬写 `referenced_files 列出 3~8 个文件` 的真实凑数缺陷，两代演进取消下限并加入中性缓存地图与有限定向取证（`2 list_dir + 2 read_file`）；
  - Held-Out `66.0%/25.0% (2/8) → 75.0%/62.5% (5/8)`，平均延迟 `48,101 ms → 32,164 ms`（`-33.1%`），`failed_calls` `1/1 → 0/0`，`OVERFIT=False`；
  - 双口径 USD 诚实披露真实代价：无缓存目录价 `$2.68974 → $2.86551`（`+6.5%`）、总 Token `+10.4%`、重模型 `+7.3%`（实付含缓存 `-2.7%`）；
  - 预检另暴露 `infer_signals` 匹配中文 `"异常"` 误触发 `has_traceback=True` 的既有缺陷（待下轮修复）。
- **门禁回填**：4 项门禁全过，已回填 `src/adt/defaults/`、`config/tree.yaml`（`0.1.2`）与 `prompts/repo_mapper.md`；`110/110` 单测 + 5 套 CI 回归门禁 `100.0%`，留本地分支 `feat/v0.11.0-self-evolve-own-tree` 待人工审阅 diff 后合并。
- **Bug 修复与发版（`v0.11.0`）**：新增 `_TRACEBACK_RE` 修复 `infer_signals` 中文裸词 `"异常"` 误触发 `has_traceback=True` 劫持审计/补丁题进 `fast_path_debug` 的漏洞，补齐回归单测；全量 `111/111` 单测 + 5 套 CI 门禁 `100.0%` + `e2e_blind_v1` `95.0%` 零回归，合入 `main` 并推送远端。
