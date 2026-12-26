# LiteLLM 路由验证框架（litellm-router-bench）

纯 Mock / 可选真实模型的 LiteLLM 路由验证套件，**自包含可运行**（数据集随仓库附带）。无需任何上游大模型 API Key，即可对负载均衡、权重、故障切换、重试与冷却、延迟/成本策略、上下文窗口回退、限流与预算、并发性能做可复现断言。

> 来源：本目录是 `home-infra/apps/litellm/bench` 的独立副本；数据路径、端口（4200/4201）、容器名（`litellm_router_bench*`）与本地密钥均独立，可与 home-infra 的 bench 环境并行运行。

## 1. 目录结构

```
litellm-router-bench/
  README.md                  本手册
  docker-compose.yml         独立 project（profile=bench，默认不自动启动）
  mock_upstream.py           OpenAI 兼容 Mock 上游（标准库；按部署路径注入延迟/错误并记录落点）
  fetch_datasets.py          ModelScope 数据集下载 + SHA-256 校验 + 规范化（仅重下数据时用）
  run_bench.py               路由用例执行器（标准库）+ 报告
  run_quality.py             真实上游质量评测（GSM8K 数值 / MCQ 字母匹配，标准库）
  run_routing_bench.py       路由专项基准抽样与离线矩阵评测（需 pandas/numpy/pyarrow）
  testsets/                  统一路由测试集（324 条）+ mock 评测脚本（build_unified_testset / mock_upstream / graders / run_unified_eval，详见 testsets/README.md）
  configs/                   8 套 LiteLLM 路由配置（01~08）
  datasets/                  随仓库附带：pool.jsonl（670 条）、raw/（原始文件 3.3MB）、datasets_manifest.json
    active.yaml              当前生效配置（运行时生成，gitignore）
    mock_hits.jsonl          落点日志（运行时生成，gitignore）
    postgres/                bench PG 数据（运行时生成，gitignore）
  samples/                   抽样样本：routerbench_100 / routereval_100 / llmrouterbench_100 / routerarena_50（jsonl）
  reports/                   样例报告 sample_report_*、sample_quality_report_*、sample_routing_report_*、sample_unified_*
```

运行时数据全部落 `datasets/`（容器 `./datasets:/app/bench` 挂载读写）；报告落 `reports/report_<ts>.{md,json}`（`report_*` 已 gitignore）。

## 2. 快速开始

前提：Windows + Docker Desktop（已有或可拉取 `ghcr.nju.edu.cn/berriai/litellm:main-stable` 与 `postgres:16-alpine` 镜像）；Python 3.10+，`run_bench.py` 仅用标准库。

```bash
cd D:/dev/repos/ai-learning/litellm-router-bench

# 1) 启动 bench 环境（首次会初始化 PG migration 约 40~60s）
cp configs/01-shuffle.yaml datasets/active.yaml
docker compose --profile bench up -d

# 2) 跑全套（自动按用例切 configs/*.yaml 并重启网关，输出报告）
python run_bench.py --all

# 3) 只跑单个用例
python run_bench.py --case T08

# 4) 针对已有 LiteLLM 实例做只读并发压测（不切换其配置）
python run_bench.py --case T08 --base-url http://127.0.0.1:4000 --master-key-env LITELLM_MASTER_KEY

# 5) 停止 bench 环境
docker compose --profile bench down
```

重新下载 / 刷新数据集（需要 `python -m pip install pyarrow`，默认写入 `datasets/`）：

```bash
python fetch_datasets.py --limit 120
```

**真实上游质量评测**（可选，需要可用的 LiteLLM 网关与上游 Key）：

```bash
# 默认读 D:/data/litellm/litellm.env 的 LITELLM_MASTER_KEY，走 http://127.0.0.1:4000
python run_quality.py
# 自定义网关/密钥/样本；结果默认写 reports/report_<ts>.{md,json}
python run_quality.py --base-url http://127.0.0.1:4000 --env-file <你的 env> \
  --models glm-free,sf-free,ms-free --per-dataset 10 --datasets gsm8k,mmlu_pro,cmmlu,ceval
```

判分口径：GSM8K 最终数字精确匹配；MMLU-Pro/C-MMLU/C-Eval 选项字母匹配；IFEval/HumanEval 暂不计分。
报告同时给「原始准确率」（空答/超时算错）与「有效作答准确率」（排除空答/HTTP 失败），并按响应头归因实际服务的底层模型。

**路由专项基准抽检**（离线矩阵，不调大模型；需 `pip install pandas numpy pyarrow`）：

```bash
# 数据根默认 D:/data/litellm/routing_bench（raw/ 原始基准 + extracted/ 解压），脚本在仓库外
python run_routing_bench.py                 # 重新抽样 + 计算指标 + 报告
python run_routing_bench.py --skip-build    # 复用 samples/*.jsonl 重算报告
python run_routing_bench.py --offline-n 100 --online-n 50 --seed 42
```

## 3. 数据集

从 ModelScope 国内源收集 6 个数据集，已随仓库附带 `datasets/raw/`（3.3MB）与 `datasets/pool.jsonl`（670 条，字段 `id/dataset/category/lang/prompt/reference/char_len/est_tokens`）。所有原始文件均按 ModelScope API 的 SHA-256 校验通过，清单见 `datasets/datasets_manifest.json`。

| 类别 | 数据集 | ModelScope ID | 原始文件 | 样本数 | 语言 |
|---|---|---|---|---|---|
| 数学推理 | GSM8K | `AI-ModelScope/gsm8k` | `main/test-00000-of-00001.parquet` | 120 | en |
| 英文知识 | MMLU-Pro | `modelscope/MMLU-Pro` | `data/validation-00000-of-00001.parquet` | 70 | en |
| 中文知识 | C-MMLU | `modelscope/cmmlu` | `cmmlu_v1_0_1.zip` | 120 | zh |
| 中文考试 | C-Eval | `opencompass/ceval-exam` | `ceval-exam.zip` | 120 | zh |
| 指令遵循 | IFEval | `opencompass/ifeval` | `ifeval_input_data.jsonl` | 120 | en |
| 代码生成 | HumanEval | `opencompass/humaneval` | `openai_humaneval/test-00000-of-00001.parquet` | 120 | en |

**Mock 模式定位**：`prompt` 提供真实领域 / 语言 / 长度分布（可作为压测请求体与上下文窗口测试样本）；`reference` 保留但不判分。接真实模型后用 `run_quality.py` 按 `reference` 做数值 / 选项字母提取判分。

## 4. Mock 机制

Mock 上游是 OpenAI 兼容 HTTP 服务（`litellm_router_mock` 容器，:4201 映射到宿主），按 URL 路径 `/deploy/<tag>/v1/chat/completions` 区分部署；部署行为编码在部署段中，避免 `api_base` 查询串与 LiteLLM 路径拼接冲突：

```yaml
api_base: http://litellm_mock:8000/deploy/slow__delay_ms=600/v1
api_base: http://litellm_mock:8000/deploy/primary__fail=429/v1
api_base: http://litellm_mock:8000/deploy/small__max_input_tokens=100/v1
```

| 行为键 | 含义 |
|---|---|
| `delay_ms` | 注入固定延迟 |
| `fail` | 固定错误：`429` / `500` / `context_length_exceeded` / `content_policy` |
| `fail_rate` | 0~1 随机失败概率（默认 1.0） |
| `max_input_tokens` | 超长 prompt 时返回 `context_length_exceeded` |
| `tokens` | 返回 completion_tokens 数量（影响成本统计） |

每次命中记录到 `datasets/mock_hits.jsonl`（`tag/behavior/prompt_chars/est_tokens/status/injected_error`）；管理接口：`GET http://127.0.0.1:4201/stats`（计数）、`GET /reset`。与网关侧 `LiteLLM_SpendLogs` 构成双重观测。

## 5. 测试矩阵

| 编号 | 维度 | 配置 | 判据 |
|---|---|---|---|
| T01 | 简单随机负载均衡 | `01-shuffle.yaml` | 3 部署各占 1/3 ± 15%（N=120） |
| T02 | 权重路由 | `02-weighted.yaml` | 权重 4:1，高权占比 ≥ 65% |
| T03 | 故障切换（429→备用组） | `03-fallback.yaml` | 主组全失败时 100% 回退成功；SpendLogs 含 `attempted_fallbacks ≥ 1` |
| T04 | 组内加权故障转移 + 冷却 | `04-weighted-failover.yaml` | 单部署失败后同组健康节点接管；故障节点进入冷却 |
| T05 | 延迟感知路由 | `05-latency.yaml` | 快节点(30ms)占比显著高于慢节点(600ms) |
| T06 | 成本感知路由 | `06-cost.yaml` | 低成本部署占比 ≥ 60% |
| T07 | 上下文窗口回退 | `07-context-fallback.yaml` | 短 prompt 100% 落 small；超长 prompt 100% 经 `context_window_fallbacks` 落 large |
| T08 | 并发压测与延迟分布 | `01-shuffle.yaml` | 成功率 ≥ 98%，记录 P50/P95/P99 与 rps |
| T09 | 虚拟 Key 预算 / RPM 限流 | `01-shuffle.yaml` + `/key/generate` | 超预算 422 `budget_exceeded`、超 RPM 429 `throttle` |
| T10 | 内容策略违规回退 | `08-content-policy.yaml` | `strict` → `relaxed` 100% 回退成功 |
| T11 | 模型质量（可选） | 真实上游 | 默认 skip（占位）；真实评测用 `run_quality.py`（见快速开始） |

## 6. 实测基线（2026-12-24）

样例报告：`reports/sample_report_20261224-205920.md`。10/10 路由用例 PASS（T11 默认 skip）：

| 用例 | 关键实测 |
|---|---|
| T01 | 120 请求 100% 成功，a/b/c = 36/39/45 |
| T02 | a=83 / b=17 |
| T03 | primary 429 ×60 → backup 200 ×30 |
| T04 | bad 失败 4 次后 healthy-a 26 / healthy-b 34 接管 |
| T05 | fast 60/60 |
| T06 | cheap 60/60 |
| T07 | 短 20 全落 small；长 20 全落 large |
| T08 | 25.5 rps，P50 310.7ms / P95 401.8ms / P99 409.7ms |
| T09 | 预算超限 422 ×6（另次实测 RPM 429 `throttle`） |
| T10 | strict 20 → relaxed 20 |

### 真实上游质量评测（2026-12-24）

样例报告：`reports/sample_quality_report_20261224-223224.md`。3 个模型组 × 4 数据集 × 每集 10 条（seed=42，max_tokens=1024，并发 4，共 120 请求，走生产网关 :4000）：

| 模型组 | 原始准确率 | 有效作答准确率 | 空答 | HTTP 错误/超时 | 回退次数 |
|---|---|---|---|---|---|
| glm-free | 82.5%（33/40） | 94.3%（33/35） | 4 | 1 超时 | 13/40 |
| sf-free | 87.5%（35/40） | 92.1%（35/38） | 0 | 2 超时 | 0 |
| ms-free | 82.5%（33/40） | 86.8%（33/38） | 2 | 0 | 0 |

- 分数据集原始准确率：gsm8k 100% / 90% / 100%；mmlu_pro 90% / 80% / 80%；cmmlu 70% / 90% / 70%；ceval 70% / 90% / 80%。
- 按实际服务模型（小样本汇总）：DeepSeek-R1-0528-Qwen3-8B 12/12、Qwen2.5-7B-Instruct 13/14、Qwen3.8-Flash-Next 10/11、DeepSeek-V4.1-Flash-1017 13/15、GLM-4-9B-0414 8/10、glm-4.5-flash 16/21、Mistral-Large-Instruct-2407 10/14。
- 空答主要是推理模型把 1024 completion token 耗在 reasoning；`glm-free` 回退 13 次源于 `glm-4.7-flash` 拥堵重试后转 `sf-free`；`ms-free` 延迟最低（均约 3s），`sf-free` 被 DeepSeek-R1 拉高（单次最高约 99s，另 2 次 180s 超时）。
- 小样本抽检且部分题目跨组一致答错（疑似样本/参考答案噪声），仅用于看量级，不等同官方 benchmark 分数；IFEval / HumanEval 暂未判分。
- 接入免费上游（智谱/硅基流动/魔搭）的实测记录与限制见 `../docs/LiteLLM 免费上游接入与质量评测.md`。

### 路由专项基准抽检（2026-12-25）

样例报告：`reports/sample_routing_report_20261225-200335.md`，样本文本在 `samples/`。三个离线基准各抽 100 条（按类型均衡，seed=42），在线 RouterArena 抽 50 条可自动判分选择题（9 领域均衡）。

| 基准 | 类型数 | 模型池 | Random | Type-Best (in-sample) | Type-Best LOO | Oracle |
|---|---|---|---|---|---|---|
| RouterBench | 9 | 11 | 52.8% | 74.2% | 62.6% | 88.9% |
| RouterEval | 12 | 10/任务 | 69.7% | 82.3% | 60.3% | 97.0% |
| LLMRouterBench | 7 | 12~38 | 52.2% | 83.0% | 70.0% | 96.0% |

- 口径：利用基准自带的逐 prompt × 逐模型分数矩阵做离线路由对比，不调用真实模型；`Type-Best (in-sample)` 存在小样本乐观偏差，`Type-Best LOO` 为留一估计（每条用同类型其余样本选模型，并列按低成本 + 行哈希随机打破）。
- RouterEval 的 LOO 低于 Random，源于其 12 个任务各仅 8~9 条、池内 10 个模型分数高度同质且大量并列（同分时选对无区分度）；该基准在 100 条量级仅适合观察「同质模型下路由选择无增益」。
- RouterBench 成本：Random 52.8% / $0.001405，LOO 62.6% / $0.003036，Oracle（同分取最便宜）88.9% / $0.000584。LLMRouterBench 成本含 0 成本开源模型：Random 52.2% / $0.016621，LOO 70.0% / $0.011511，Oracle 96.0% / $0.006842。
- 在线 RouterArena 50 条只覆盖可自动判分选择题子集（5,946/8,400），未含开放问答；难度 easy 31 / medium 17 / hard 2。本次仅抽样、未用生产网关实跑，报告预留 RouterArenaLive 展示位。

### 统一测试集 + mock 路由评测（2026-12-26）

把 4 个基准合并成单个 `testsets/unified/routing_eval.jsonl`（324 条：去 code，RB89+RE100+LLM85+Arena50；274 条内嵌 `ref_matrix`、140 条有 GT），在当前 `:4000` 网关上用本地 mock 上游做**不调真实 LLM** 的路由评测。完整步骤见 `../docs/统一路由测试集与评测实施指南.md`，样例报告 `reports/sample_unified_20261226-203322.md`。

评测使用 3 个命名 mock 部署（`testsets/deployments.py`）：`mock-gpt-6-luna`（fast，ref_matrix 列 0）、`mock-gpt-6.1-sol`（capable，列 3）、`mock-gpt-6.1-aster`（flagship，列 9）；`complexity` 按官方三组形态使用 `fast` / `capable` / `auto`（`complexity_router` heuristic）。

```bash
cd testsets
python build_unified_testset.py              # 生成 unified/routing_eval.jsonl + manifest.json
python run_unified_eval.py --mode offline    # 离线矩阵回放（274 条）
python run_unified_eval.py --mode mock --concurrency 8   # 8 配置 mock 实跑（自动备份/恢复 :4000 配置，约 8~12 分钟）
```

实测（mock 模拟口径，`simulated_quality=true`；每配置 324 条，错误率均 0%）：

| 配置 | 模拟准确率(274) | 落点 | 说明 |
|---|---|---|---|
| single（3 组×324） | 64.5% | luna/sol/aster 各 324 | 单部署基线（58.0% / 67.2% / 68.2%） |
| shuffle | 66.1% | luna 119 / sol 100 / aster 105 | 随机对照基线 |
| least_busy | 62.0% | luna 111 / sol 109 / aster 104 | 最短队列 |
| latency | 58.0% | luna 306 / sol 7 / aster 11 | 注入 5/80/250ms |
| cost | 58.0% | luna 324/324 | 虚拟定价 1x/4x/10x |
| type_route | 72.3% | aster 163 / sol 161 | 按统一 type 路由（+6.2pp） |
| fallback | 58.0% | 全 luna，0 错误 | sol-primary 429 自动回退 |
| complexity | 58.4% | fast(luna) 277 / capable(sol) 47 | fast/capable/auto heuristic |

- 离线（274 条）：Random 62.7% / Best-Single（`mock-gpt-6.1-aster`）65.9% / Type-Best(in) 69.4% / LOO 63.8% / Oracle 83.9%。
- 并发阶梯（shuffle）：并发 1→16 RPS 22.5→26.8→23.3，P50 42.5→679.4ms（单请求网关开销约 42ms）。
- 边界：mock 只验证路由/网关机制；真实模型质量、真实延迟/限流/计费必须 live。T01~T10 机制回归仍由 `run_bench.py` 独立承担（不并入统一报告）。

## 7. 配置要点

- 网关 `litellm_router_bench` 通过 `--config /app/bench/active.yaml` 读取当前配置；`run_bench.py` 切用例时复制 `configs/<case>.yaml` 到 `datasets/active.yaml` 并 `docker restart litellm_router_bench`。
- `LITELLM_LOCAL_MODEL_COST_MAP=True` 绕开 `raw.githubusercontent.com` 超时；`DATABASE_URL` 用项目内 `litellm_router_bench_db`（PostgreSQL 16）。
- 1.115.0 不支持 SQLite；预算超限返回 422、RPM 超限返回 429；`enable_pre_call_checks` 按 tiktoken 计数，短样本需 <120 字符才能稳定落小窗口。
