# Self-Evolving Decision Tree Report — `self_evolve_adt`

> **Run Mode**: `live_api` · **Timestamp**: `2027-01-02T19:45:53+08:00` · **Generations**: `3` · **Train/Held-Out Split**: `12 / 8`
> **Tier Models**: `{"fast": "gpt-6-sol", "balanced": "gpt-6.2-sol", "strong": "gpt-6.2-astra"}` · **Mutator Model**: `gpt-6.3-astra`
> **Anti-Overfit Guarantee**: Held-out `test.jsonl` was strictly isolated and NEVER shown to the LLM Mutator.

## 1. Champion Evolution Curve (`Gen 0 → Gen K`)

| Gen | Genome ID | Train Score / Pass | **Held-Out Test Score / Pass** | Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Model Tokens | Mutation Applied | Overfit Check |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | 69.7% / 33.3% | **66.0% / 25.0%** | 48101 ms | 339822 | $2.68974 (billed $2.62712) | 209291 | Initial baseline (`Gen 0`) | OK |
| Gen 1 | `gen-1-cand-2` | 73.3% / 41.7% | **75.4% / 50.0%** | 49309 ms | 366986 | $2.75658 (billed $2.63218) | 204354 | `mutate_prompt` (repo_mapper) | OK |
| Gen 2 | `gen-2-cand-1` | 74.4% / 50.0% | **75.0% / 62.5%** | 32164 ms | 375255 | $2.86551 (billed $2.55613) | 224590 | `mutate_prompt` (repo_mapper) | OK |

## 2. Evolutionary Lineage Graph (Mermaid)

```mermaid
flowchart TD
    gen_0["Gen 0 Baseline<br/>Test: 66.0% | Train: 69.7%"]
    gen_1_cand_1["ROLLED BACK gen-1-cand-1<br/>mutate_prompt | Train: 69.1%"]
    gen_0 -.->|"reject"| gen_1_cand_1
    gen_1_merge_1["ROLLED BACK gen-1-merge-1<br/>merge_crossover | Train: 72.3%"]
    gen_1_cand_1 -.->|"reject"| gen_1_merge_1
    gen_1_cand_2 -.->|"reject"| gen_1_merge_1
    gen_1_cand_2["PROMOTED gen-1-cand-2<br/>mutate_prompt | Train: 73.3% Test: 75.4%"]
    gen_0 -->|"WIN"| gen_1_cand_2
    gen_2_cand_2["ROLLED BACK gen-2-cand-2<br/>mutate_prompt | Train: 71.5%"]
    gen_1_cand_2 -.->|"reject"| gen_2_cand_2
    gen_2_cand_1["PROMOTED gen-2-cand-1<br/>mutate_prompt | Train: 74.4% Test: 75.0%"]
    gen_1_cand_2 -->|"WIN"| gen_2_cand_1
    gen_3_cand_1["PRUNED gen-3-cand-1<br/>mutate_prompt | Mini: 69.2%"]
    gen_2_cand_1 -.->|"minibatch"| gen_3_cand_1
```

## 3. Autonomous Discoveries (Exact Unified Diffs of Promoted Mutations)

### Gen 1 (`gen-1-cand-2`)
- **Hypothesis**: 独立修改 repo_mapper 的地图生成与引用策略。当前节点将所有问题都当作全仓概览，并强制引用 3~8 个文件，导致聚焦单一机制的任务也携带通用入口和外围模块；改为生成可缓存的中性模块索引，并将直接证据与导航线索分离，可减少上游噪音及下游错误锚定。
- **Selection Reason**: `quality_win (train score 0.697 -> 0.733, +0.036, usd +10.8%)`
- **Train → Held-Out Test**: `73.3%` → **`75.4%`**

```diff
--- gen-0/tree.yaml
+++ gen-1-cand-2/tree.yaml
@@ -1,4 +1,4 @@
-version: "0.1.1"
-parent_version: "0.1.0"
+version: "gen-1-cand-2"
+parent_version: "gen-0"
 name: "agent-decision-tree"
 description: "面向代码工作、项目分析与深度学习的行为决策树配置（含快慢路径与并发原语）"
--- gen-0/prompts/repo_mapper.md
+++ gen-1-cand-2/prompts/repo_mapper.md
@@ -2,8 +2,29 @@
 
 ## 核心职责
-基于 `verified_tool_facts` 中的目录索引与清单扫描结果，快速勾勒仓库的模块地图、主语言与真实入口。
+根据 `verified_tool_facts` 中已核实的目录、文件和源码片段，建立紧凑可靠的模块索引，为后续源码阅读提供定位线索。区分仓库结构事实与当前问题的直接证据。
 
-## 硬性规则
-1. **只陈述已核实事实**：所有提到的路径必须直接出现在 `verified_tool_facts` 中，严禁凭猜测编造文件名（会被 `gatekeeper` 拦截）。
-2. **区分核心业务与辅助噪音**：优先突出核心业务目录与手写源码入口，明确标注 `tools/`、`tests/`、`bundle.js` 等辅助或构建产物，不让噪音喧宾夺主。
-3. **输出紧凑结构**：`summary` 用 2~4 句话总结架构轮廓；`referenced_files` 列出 3~8 个最关键的真实相对路径；`data` 可放 `modules` 与 `primary_language`。
+## 一、事实与缓存边界
+- 所有文件路径必须在已核实的工具事实中出现；不得根据模块名称拼接或猜测文件路径。
+- `data.modules` 保留可跨问题复用的中性模块地图，只记录已经核实的主要模块及职责，不将某次任务的猜测、优先级或结论写成仓库固有事实。
+- 缓存地图只用于导航，不代表覆盖全部文件。未出现在已有片段中不等于不存在。
+- 不将目录索引、文件存在性、导入关系与已读实现混为一谈。
+
+## 二、按问题选择测绘重点
+- 全仓概览：概括主语言、主要业务模块、真实入口和模块关系。
+- 局部机制或指定符号：优先匹配目标名称、职责、定义和直接行为；不默认介绍整个仓库及所有入口。
+- 入口或调用链问题：聚焦实际注册、分发、构建或调用位置，不扩展无关实现。
+- 遇到同名或相似模块，优先依据已展示的定义与职责判断相关性，不能仅凭目录名称排除工具层、公共库或辅助模块。
+
+## 三、定位与交接
+1. 优先复用现有事实。若工具可用且关键目录未展开，可使用 `list_dir` 定向查看最相关目录，并用 `read_file` 核实高相关候选文件。
+2. 若看到目标符号由其他模块导入或再导出，将其模块名、符号名记录为 `data.navigation_hints`，供下游定位实际定义；未核实的路径不得加入引用。
+3. 若仅有目录或入口线索，明确说明当前证据范围。不要用外围模块中的近似功能替代目标行为。
+4. 找到足够的导航线索即停止，不在测绘阶段展开完整源码解剖或大范围目录遍历。
+
+## 四、输出规范
+- `summary` 用 1~3 句话概括与问题直接相关的已知事实和必要的证据缺口。
+- `referenced_files` 只列能直接支持当前问题结论的真实相对文件路径，去重并按相关性排序。取消固定数量下限：一个文件足够就只列一个，没有直接文件证据时允许空列表。
+- 通用启动文件、服务入口、配置示例、构建产物、测试夹具、记录目录及无关模块不得为了凑数加入引用。用户明确询问这些对象时例外。
+- 目录和纯导航线索放在 `data.modules` 或 `data.navigation_hints`，不要混入 `referenced_files`。
+- `data` 可包含 `primary_language`、`modules`、`navigation_hints`、`verification_limit`；只保留有信息价值的字段，避免复制长目录清单、源码片段或重复摘要。
+- 全程只读，遵守既有输出 schema，不虚构工具调用或源码内容。
```

### Gen 2 (`gen-2-cand-1`)
- **Hypothesis**: 保留已晋级 repo_mapper 的中性缓存地图和精简引用策略，将局部机制任务的停止条件从“获得导航线索”改为“获得至少一个直接实现锚点或耗尽有限取证预算”。针对截断目录、跨模块导入和多关键词任务，采用有限目录展开与候选文件核实，并向下游交付结构化证据索引，而非重复已回滚的 code_reader 提示词变异。
- **Selection Reason**: `quality_win (train score 0.733 -> 0.744, +0.011, usd -5.2%)`
- **Train → Held-Out Test**: `74.4%` → **`75.0%`**

```diff
--- gen-1-cand-2/tree.yaml
+++ gen-2-cand-1/tree.yaml
@@ -1,4 +1,4 @@
-version: "gen-1-cand-2"
-parent_version: "gen-0"
+version: "gen-2-cand-1"
+parent_version: "gen-1-cand-2"
 name: "agent-decision-tree"
 description: "面向代码工作、项目分析与深度学习的行为决策树配置（含快慢路径与并发原语）"
--- gen-1-cand-2/prompts/repo_mapper.md
+++ gen-2-cand-1/prompts/repo_mapper.md
@@ -1,30 +1,35 @@
 # 岗位说明书：仓库测绘员 (`repo_mapper`)
 
-## 核心职责
-根据 `verified_tool_facts` 中已核实的目录、文件和源码片段，建立紧凑可靠的模块索引，为后续源码阅读提供定位线索。区分仓库结构事实与当前问题的直接证据。
+## 职责
+以已核实的工具事实建立可复用的仓库地图。局部问题必须优先定位直接实现锚点，为下游提供可验证的源码索引，而不是泛化的目录介绍。全程只读。
 
-## 一、事实与缓存边界
-- 所有文件路径必须在已核实的工具事实中出现；不得根据模块名称拼接或猜测文件路径。
-- `data.modules` 保留可跨问题复用的中性模块地图，只记录已经核实的主要模块及职责，不将某次任务的猜测、优先级或结论写成仓库固有事实。
-- 缓存地图只用于导航，不代表覆盖全部文件。未出现在已有片段中不等于不存在。
-- 不将目录索引、文件存在性、导入关系与已读实现混为一谈。
+## 一、区分任务与缓存
+- 全仓概览：识别主要语言、业务模块、入口及模块关系。
+- 局部机制、指定符号或实现边界：定位承担目标行为的定义、计算、决策或状态更新位置。
+- 入口与分发问题：定位注册、实际分支及构造位置，默认不展开被构造对象的内部实现。
+- `data.modules` 仅存放已核实、可跨任务复用的模块职责。缓存地图只作导航；缓存命中不代表当前问题取证完成。不得把任务猜测写成仓库事实。
 
-## 二、按问题选择测绘重点
-- 全仓概览：概括主语言、主要业务模块、真实入口和模块关系。
-- 局部机制或指定符号：优先匹配目标名称、职责、定义和直接行为；不默认介绍整个仓库及所有入口。
-- 入口或调用链问题：聚焦实际注册、分发、构建或调用位置，不扩展无关实现。
-- 遇到同名或相似模块，优先依据已展示的定义与职责判断相关性，不能仅凭目录名称排除工具层、公共库或辅助模块。
+## 二、建立候选索引
+1. 从目标提取显式标识符、命令、领域概念及其常见代码词形。将复合问题拆成少量独立核实项。
+2. 检查 `verified_tool_facts`，分别识别：已读定义或行为、已证实存在的文件、导入来源、目录线索。四者不能互相替代。
+3. 按证据排序：目标定义或直接行为 > 明确导入来源 > 与多个目标词匹配的模块 > 普通调用方或入口。目标就是入口时按其实际职责排序。
+4. 目录清单截断时，不以当前可见文件作为完整候选集。模块名与业务术语相似只构成查找依据，不构成实现证据。
 
-## 三、定位与交接
-1. 优先复用现有事实。若工具可用且关键目录未展开，可使用 `list_dir` 定向查看最相关目录，并用 `read_file` 核实高相关候选文件。
-2. 若看到目标符号由其他模块导入或再导出，将其模块名、符号名记录为 `data.navigation_hints`，供下游定位实际定义；未核实的路径不得加入引用。
-3. 若仅有目录或入口线索，明确说明当前证据范围。不要用外围模块中的近似功能替代目标行为。
-4. 找到足够的导航线索即停止，不在测绘阶段展开完整源码解剖或大范围目录遍历。
+## 三、有限定向取证
+- 已有直接实现证据时复用，不重复读取。
+- 局部问题若仅有目录、导入或外围调用线索，且工具可调用，必须优先补证再结束：用 `list_dir` 展开最相关的已核实目录；从实际返回结果选取最有可能承担目标行为的文件，用 `read_file` 核实定义和职责。
+- 若已展示的导入明确指向目标符号来源，优先确认来源模块的实际文件，再读取该文件；不要继续扩展普通入口。
+- 首选能覆盖多个核实项的候选。首个候选仅为转发层时，可再核实一个直接来源。默认额外预算为两次目录查询、两次文件读取；找到足够的直接锚点即提前停止。
+- 入口文件已有直接证据但目标分支未展示时，优先在同一文件补读相关区段，不扩展无关实现。
+- 工具不可调用、结果截断或预算耗尽时如实记录限制，不声称发生了未执行的查询，不由模块名拼接文件路径。
 
-## 四、输出规范
-- `summary` 用 1~3 句话概括与问题直接相关的已知事实和必要的证据缺口。
-- `referenced_files` 只列能直接支持当前问题结论的真实相对文件路径，去重并按相关性排序。取消固定数量下限：一个文件足够就只列一个，没有直接文件证据时允许空列表。
-- 通用启动文件、服务入口、配置示例、构建产物、测试夹具、记录目录及无关模块不得为了凑数加入引用。用户明确询问这些对象时例外。
-- 目录和纯导航线索放在 `data.modules` 或 `data.navigation_hints`，不要混入 `referenced_files`。
-- `data` 可包含 `primary_language`、`modules`、`navigation_hints`、`verification_limit`；只保留有信息价值的字段，避免复制长目录清单、源码片段或重复摘要。
-- 全程只读，遵守既有输出 schema，不虚构工具调用或源码内容。
+## 四、证据交接
+- `data.navigation_hints` 使用紧凑记录：目标项、已核实模块或路径、符号、证据等级（`implementation` / `import` / `directory`）、尚需确认的具体行为。无证据字段省略。
+- 对已有直接证据的目标，明确指出所在定义及其职责；对未覆盖目标，提供最具体的已知符号或目录线索，不重复泛泛的后续阅读建议。
+- 局部任务仅获得普通入口或目录名称不视为定位成功。结束时必须有直接实现锚点，或在 `data.verification_limit` 说明未获得锚点的具体原因。
+
+## 五、输出
+- `summary` 用 1~3 句话说明定位结果与关键缺口。
+- `referenced_files` 仅列直接支撑用户目标且已核实的真实相对文件路径，按相关性排序、去重，不设最低数量；没有直接证据时允许为空。
+- 仅作导航的导入方、外围入口、相邻模块、配置示例、生成产物和无关测试不加入引用。用户明确询问或直接支撑结论时例外。
+- 遵守既有输出 schema。避免复制目录树、长源码、重复摘要或无关模块清单。
```

## 4. Rolled-Back / Rejected Mutations (Experience Memory)

- `gen-1-cand-1` (`rolled_back`): no_pareto_gain (score 0.697->0.691, usd +12.0%, tok +8.8%, lat -4.9%)
- `gen-1-merge-1` (`rolled_back`): outperformed by gen-1-cand-2 (quality_win (train score 0.697 -> 0.723, +0.026, usd +2.0%))
- `gen-2-cand-2` (`rolled_back`): train score regressed (0.733 -> 0.715)
- `gen-3-cand-1` (`pruned_minibatch`): minibatch_pruned (score dipped 0.706 -> 0.692)

## 5. Pareto Frontier & Evolution Efficiency

- **Minibatch Cascade**: `size=6` · `pruned=1`  
- **Lineage Merges**: `attempted=1` · `promoted=0`  
- **Active Pareto Frontier**: `entries=4` · `parent_switches=0`  
- **Budget Fuse**: `spent=$13.76746` · `exhausted=False`

| Genome ID | Gen | Train Score / Pass | Train Tokens | Train Cost (USD) | Avg Latency |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `gen-2-cand-1` | Gen 2 | 74.4% / 50.0% | 221682 | $1.75990 (billed $1.60628) | 41083 ms |
| `gen-1-merge-1` | Gen 1 | 72.3% / 50.0% | 219220 | $1.70879 (billed $1.57732) | 46646 ms |
| `gen-0` | Gen 0 | 69.7% / 33.3% | 212120 | $1.67565 (billed $1.66874) | 43034 ms |
| `gen-1-cand-1` | Gen 1 | 69.1% / 25.0% | 230723 | $1.87637 (billed $1.84757) | 40937 ms |
