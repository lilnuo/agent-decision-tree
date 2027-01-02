# 操作留底 `op-0023`：`.env` 自动加载 + macOS CA 证书兜底 + Gen 0 快速失败 + `strong_baseline` 真实美元帕累托实测

- **日期时间**：2027-01-02 13:21 +08:00
- **分支**：`feat/v0.8.0-refocus-self-evolving-engine`
- **关联进化报告**：
  - [EVOLUTION_REPORT.md](../runs/evolve-issue-triage-strong-live/EVOLUTION_REPORT.md)
  - [lineage.json](../runs/evolve-issue-triage-strong-live/lineage.json)

## 1. 工程修复（实跑前顺手抓出 3 个真问题）

1. **零依赖 `.env` 自动加载**（`src/adt/utils/paths.py:load_dotenv_if_present` + `src/adt/__main__.py`）：在 `argparse` 构造前读取 `<cwd>/.env` 与 `<cwd>/.adt/.env`，仅补充缺失环境变量（永不覆盖已有值、永不打印密钥值）。
2. **macOS Python 3.12 CA 证书兜底**（`src/adt/utils/paths.py:build_ssl_context`）：当 OpenSSL 默认 `cafile`/`capath` 为空时，依次回退 `/etc/ssl/cert.pem`、`/etc/ssl/certs/ca-certificates.crt` 或 `certifi`，始终强制 `ssl.CERT_REQUIRED`。接入 `OpenAICompatExecutor._call_sync_endpoint` 与 `LLMMutator._call_llm`。
3. **Gen 0 全军覆没快速失败**（`src/adt/evolution/auto_evolve.py`）：`evaluate_genome_on_split` 统计 `failed_calls` 与 `sample_errors`；当 Gen 0 训练集 `total_tokens == 0` 且 `failed_calls > 0` 且 `avg_score == 0.0` 时立即抛 `RuntimeError`，杜绝 401/网络故障下盲调 Mutator。

## 2. 真实 `live_api` 强基线美元帕累托实测（`examples/issue_triage_strong_baseline`）

- **运行方式**：全程零手动 `source .env`、零手动 `SSL_CERT_FILE`，耗时 `14m 50s`。
- **模型与标准档公开单价（USD / 1M tokens，未计缓存折扣）**：
  - `fast`: `gpt-6-sol`（`[2.0, 10.0]`）
  - `balanced`: `gpt-6.2-sol`（`[2.0, 10.0]`）
  - `strong`: `gpt-6.2-astra`（`[8.0, 40.0]`）
  - `mutator`: `gpt-6.3-astra`（消耗 `20,848` tokens）
- **Gen 0 → Gen 3 实测曲线（`30 train / 20 strictly held-out test`）**：

| Gen | Genome ID | Train Score / Pass | Held-Out Test / Pass | Test Avg Latency | Total Tokens (Train+Test) | Cost (USD) | Heavy Tokens | 变异与结果 | Overfit |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| Gen 0 | `gen-0` | `90.0% / 70.0%` | **`95.0% / 85.0%`** | `12,049 ms` | `329,607` | **`$3.05100`** | `329,607` | 手写 3 阶段全 `strong` 基线 | OK |
| Gen 1 | `gen-1-cand-1` | `96.7% / 90.0%` | **`100.0% / 100.0%`** | `13,322 ms` | `321,389` | `$2.99454` | `321,389` | `mutate_prompt` (`severity_assessor`) | OK |
| Gen 3 | `gen-3-cand-2` | `95.8% / 90.0%` | **`100.0% / 100.0%`** | `12,624 ms` (`+4.8%`) | **`317,854` (`-3.6%`)** | **`$2.14844` (`-29.6%`)** | **`201,000` (`-39.0%`)** | `mutate_model_tier` (`policy_verifier`: `strong` → `balanced`) | OK |

- **回滚与被拒变异（诚实留底）**：
  - `gen-1-cand-2` (`rolled_back`)：`usd +25.8%, tok +31.3%`；
  - `gen-2-cand-1` (`invalid`)：`new_prompt > 4500 chars`；
  - `gen-2-cand-2` (`rolled_back`)：`mutate_topology` 删节点后 Train 退化 `0.967 -> 0.950`；
  - `gen-3-cand-1` (`rolled_back`)：Train 退化 `0.967 -> 0.950`。
- **亮点与代价诚实记账**：
  - Gen 3 Mutator 显式引用了 `gen-2-cand-2` 删节点掉分的回滚记忆，改成保留 `policy_verifier` 但降级为 `balanced`，实现 **USD `-29.6%` 且总 Token `-3.6%`**，完全未重演 `v0.7.0` Gen 3 的 Token 暴涨。
  - 代价与局限：盲测平均延迟微升 `+4.8%`（`12,049 ms -> 12,624 ms`），Mutator 本身消耗 `20,848` tokens，盲测集规模 `N = 20`。
