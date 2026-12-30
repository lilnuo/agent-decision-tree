# agent-decision-tree `v1.0.0` 上线与打磨路线图

> **当前基线**：`v0.5.0-rc1`（commit `5e2f886`，已完成行为树引擎、多供应商 `GatewayRouter` 与滑动窗口熔断、`HostSessionStore` 一键续跑、`proposal_only` 写盘护栏、`git diff` + 安全单测闸门、7 份 `prompts/*.md`、33 个单测与 12 条 `LEDGER.md` 留底）
> **本阶段目标**：聚焦最核心的实用场景，补齐真实 LLM + 真实代码仓库端到端验证与标准 CLI 打包，推动项目稳定发布 **`v1.0.0`**；个人材料与简历提炼放上线完成后再收口。

---

## 核心定位收口

为了让产品对外清晰可用、避免功能发散，向 `v1.0.0` 推进时明确以下边界：

1. **主场景聚焦**：定位为 **“面向代码库分析与缺陷修复的可控任务编排与多模型路由引擎”**，核心打磨两条主能力：
   - **可控编排与质量闸门**：基于声明式行为树的节点分工、上下文隔离、结构化交付包、`proposal_only` 护栏与真实 `git diff`/单测闸门；
   - **多供应商 LLM 路由网关**：能力/上下文硬门槛、缓存感知有效成本定价、粘性亲和、滑动窗口 P90 延迟/质量熔断与自动 Failover。
2. **非主干降级**：将“深度学习”主干从主卖点降级为扩展配置示例（如移入 `examples/`）；将 L5 能力明确表述为“基于不可变基准集的受控配置迭代与回归对比”，避免泛化宣称。
3. **测试口径严格分账**：坚守 `records/LEDGER.md` 铁律——**离线确定性验证（`local`）与真实模型实测（`api` / `host`）严格分表标注**，严禁混为一谈。

---

## 里程碑拆分

### M1 · 运行时硬核可靠性补齐（恢复、输出预算与边界）

涉及模块：`src/adt/engine/session.py`、`src/adt/engine/tree_engine.py`、`src/adt/tools/repo_tools.py`、`src/adt/executors/`

- **中断与超时可恢复性**
  - 节点执行超时、API 断流或用户中断时，确保会话账本（`.adt/sessions/`）落盘一致状态，不留悬空未结算节点；支持 `adt resume` 从最近已提交节点幂等续跑，避免重复执行副作用。
- **大工具输出落盘与上下文预算**
  - 当命令报错日志、大目录树或大段 `git diff` 超过预算阈值时，完整原文落盘到当前会话 artifacts 目录，仅向上下文注入结构化摘要与文件路径引用，避免噪音输出撑爆上下文。
- **安全边界与显式失效关闭（Fail-Closed）**
  - 维持默认 `proposal_only` 不直接改写目标仓库；为 `repo_tools.py` 路径访问与 `run_tests_safe` 命令执行明确白名单与工作区越界拒止行为，并补充负例回归测试。

### M2 · 真实 LLM + 真实代码仓库端到端评测与失败样例库

涉及模块：`benchmarks/`、`src/adt/evolution/`、`records/runs/`、`records/comparisons/`、`records/failures/`

- **构建真实代码仓库评测集（15–20 题）**
  - 从真实本地/开源仓库（例如 `memory-vault`、多语言工具仓、真实 Bug 修复与架构分析任务）抽取 15–20 个有明确验收标准（单测通过 / 关键缺陷定位 / 改动范围受控）的真实任务。
- **跑通真实模型对照实验**
  - **实验 A（编排与闸门价值）**：同底座模型下，对比「单轮/单代理直跑」vs「行为树上下文隔离 + 结构化交接 + `git diff`/单测闸门」，记录真实任务达成率、Token 消耗、P95 延迟与错误改动拦截率。
  - **实验 B（多供应商网关价值）**：在真实 API 调用（含限流/高延迟波动场景）下，对比「单一供应商或朴素低价路由」vs「`GatewayRouter` 硬门槛 + 缓存有效价 + P90 熔断」，记录单位成本、可用率与切换恢复率。
- **建立真实失败样例库（`records/failures/`）**
  - 归档 `>= 3` 条脱敏后的真实失败轨迹（如模型走偏、工具报错刷屏、路由降级或闸门拦截案例），写清故障现象、根因与修复回归 commit，取代单一“离线 100%”叙事。

### M3 · 标准 CLI 打包与 3 分钟上手发布

涉及模块：新增 `pyproject.toml`、更新 `src/adt/__main__.py`、`README.md`、`config/`

- **标准 Python 包与命令入口**
  - 新增 `pyproject.toml` 注册 `adt` 命令行入口（支持 `pip install -e .` / `pipx` / `uvx` 直接执行 `adt run / resume / sessions / bench / compare`），彻底告别 `PYTHONPATH=src python3 -m adt ...`。
  - 增加 `adt init` 或清晰的配置模板（脱敏 `providers.yaml.example` + `.env.example`），让新用户 3 分钟内可在自己的仓库跑通首条任务。
- **重写公开发布版 `README.md`**
  - 首屏直接展示核心问题、清晰架构图、3 分钟快速开始命令，以及真实对照实验结果摘要表（明确标出模型 ID、样本量、日期与失败样例链接）。
  - 保留 `records/LEDGER.md` 留底体系作为工程可信度加分项。

### M4 · 验收与 `v1.0.0` 发布标准（Definition of Done）

- [ ] `python3 -m unittest discover -s tests -v` 全量通过（含 M1 崩溃恢复、输出落盘与安全越界测试）。
- [ ] 完成至少 1 轮真实 LLM + 真实仓库的端到端对照实验，原始 JSON 落盘 `records/runs/`，对比报告落盘 `records/comparisons/`，失败样例落盘 `records/failures/`，全部登记 `records/LEDGER.md`。
- [ ] 在干净虚拟环境中 `pip install .` 后用 `adt` 命令 3 分钟内跑通快速开始 Demo。
- [ ] 提交最终变更，打 `v1.0.0` Git Tag 并整理 GitHub Release 说明。

---

## 推进顺序备注

1. 建议先完成 `memory-vault` `v1.4.0` 上线，再集中推进本项目 `v1.0.0`。
2. 每次迭代继续遵循 `records/LEDGER.md` 留底与两版对比铁律；全量上线后再做简历与对外技术总结提炼。
