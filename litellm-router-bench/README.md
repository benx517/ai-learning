# LiteLLM 路由评测（litellm-router-bench）

本仓库提供一套**自包含、可复现**的 LiteLLM 路由评测：**300 条统一路由测试集**（全部带「模型 × 样本」打分/成本矩阵）+ **3 个命名 mock 部署** + **7 个路由配置** + 离线回放与 mock 网关实跑，不调用任何真实 LLM 上游。

配套文档：
- 设计/口径：[`docs/路由测试集与设计.md`](../docs/路由测试集与设计.md)
- 实施步骤：[`docs/litellm部署及测试集验证.md`](../docs/litellm部署及测试集验证.md)
- 测试脚本与数据：[`testsets/README.md`](testsets/README.md)

## 1. 目录结构

```
litellm-router-bench/
  README.md                      本文件
  testsets/                      统一路由测试集（300 条）+ mock 评测脚本
    build_unified_testset.py     重建 unified/routing_eval.jsonl + manifest.json（11 项自检）
    deployments.py               3 个命名 mock 部署（luna / sol / aster）
    mock_upstream.py             mock 上游（:4120）
    graders.py                   判分器（mcq_letter / numeric / exact / math_expr）
    run_unified_eval.py          offline + mock 运行器（7 配置 + 并发阶梯 + 报告）
    gateway_ctl.py               独立起/停本机网关，配合 --reuse-gateway
    local_env.py                 pip 环境准备：.venv + litellm[proxy] + 便携 PostgreSQL
    paths.py                     路径解析
    config.yaml / litellm.env    网关基础配置（fast / capable / flagship / auto）；litellm.env 已附带测试用本地密钥
    configs/<配置>.yaml          7 个评测配置各一份固定 yaml（启动网关直接用它，不改 config.yaml）
    unified/routing_eval.jsonl   300 条统一测试集（GT 220 / 开放式 80，难度各 100）
    unified/manifest.json        计数 / sha256 / 配额网格 / 部署列映射 / 自检结果
  reports/                       样例报告
  docs/                          设计文档与验证指南（在上级 docs/ 目录）
```

## 2. 快速开始（pip 本机模式）

```bat
cd testsets

:: 1) 一次性准备：.venv（litellm[proxy]==1.115.1 + prisma）+ 便携 PostgreSQL 16.15 + 建库 + config.yaml/litellm.env
python local_env.py setup
python local_env.py start-pg
python local_env.py status

:: 2) 离线回放（不碰网关，零配置）
.venv\Scripts\python.exe run_unified_eval.py --mode offline

:: 3) 冒烟：12 条 single 配置（首次拉起网关约 80~90s）
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process ^
  --configs single --limit 12 --no-ladder --concurrency 4

:: 4) 全量：7 配置 + 并发阶梯（约 11 分钟；配置写到 configs/<配置>.yaml，不改 config.yaml）
.venv\Scripts\python.exe run_unified_eval.py --mode all --gateway-backend process --concurrency 8
```

- POSIX 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`。
- mock 模式默认连接 `http://127.0.0.1:4000`，mock 上游起在 `127.0.0.1:4120`，便携 PostgreSQL 在 `127.0.0.1:55432`。
- 报告输出：`reports/unified_<ts>.{md,json}`（可用 `--out-dir` 覆盖）。

### 单独起网关后反复评测

```bat
.venv\Scripts\python.exe gateway_ctl.py start --config-id single
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process ^
  --configs single --reuse-gateway --limit 12 --no-ladder
.venv\Scripts\python.exe gateway_ctl.py status
.venv\Scripts\python.exe gateway_ctl.py stop
```

`--reuse-gateway` 不切配置、不重启、不停网关；一次只能测一个配置，换配置需 `stop` 后重新 `start --config-id <id>`。

## 3. 测试集（300 条）

| 项 | 值 |
|---|---|
| 来源 | RouterBench 125（gsm8k 25 / mmlu 40 / hellaswag 40 / mtbench 20）+ LLMRouterBench 175（math500 20 / bbh 40 / gpqa 15 / emorynlp 40 / arenahard 20 / arenahard_math 5 / arenahard_creative_writing 5 / tau2 30） |
| 总条数 | 300（全部有 `ref_matrix` 与 `costs`） |
| 答案形态 | 有标准答案 220（GT）/ 开放式 80 |
| 难度 | easy / medium / hard 各 100（各源数据集内按模型池平均通过率三等分，`matrix_pass_tercile`） |
| 类型 | math 50 / logic 40 / knowledge 55 / language 45 / instruction 40 / tool 30 / affective 40 |

完整配额网格、字段说明与来源明细见 `testsets/README.md` 及 `testsets/unified/manifest.json`。

## 4. 部署与配置

3 个命名 mock 部署（`testsets/deployments.py`）读取每行 `ref_matrix.deployment_cols[部署 id]` 指向的真实模型列：

| 部署 | 定位 | 虚拟价格倍数 | latency 注入 |
|---|---|---|---|
| `mock-gpt-6-luna` | fast | 1x | 5ms |
| `mock-gpt-6.1-sol` | capable | 4x | 80ms |
| `mock-gpt-6.1-aster` | flagship | 10x | 250ms |

- 每个来源显式选 cheap / mid / flagship 三列（RouterBench：`gpt-3.5-turbo-1106` / `claude-v2` / `gpt-4-1106-preview`；LLM 小模型组：`Llama-3.1-8B-Instruct` / `Qwen3-8B` / `DeepSeek-R1-0528-Qwen3-8B`；LLM 混合组：`Llama-3.1-8B-Instruct` / `Qwen3-8B` / `gpt-5`；tau2：`gemini-2.5-flash` / `deepseek-v3.1-terminus` / `gpt-5`）。
- 基础配置 `config.yaml` 为官方 auto_router 三档形态：`fast`（luna）、`capable`（sol）、`flagship`（aster），外加 `auto`（`auto_router/complexity_router`，heuristic，SIMPLE/MEDIUM→fast，COMPLEX→capable，REASONING→flagship，默认 capable）。

7 个评测配置：`single`（3 个单部署组各跑全量）、`shuffle`、`least_busy`、`latency`、`cost`、`fallback`（sol-primary 429→luna-backup）、`complexity`（fast/capable/flagship/auto）。

## 5. 实跑结果（300 条，mock 模拟口径）

实跑：`--mode all --gateway-backend process --concurrency 8`，9m50s，错误率 0%，Link 核对 100%；报告 `reports/unified_20261227-204700.md`。

**离线（300 条，原始成本）**

| 策略 | 模拟准确率 | 平均成本/请求 |
|---|---:|---:|
| Random | 58.8% | $0.014284 |
| Best-Single（`mock-gpt-6.1-aster`） | 75.1% | — |
| Type-Best (in-sample) | 75.1% | — |
| Type-Best LOO | 75.1% | $0.032313 |
| Oracle（同分取最便宜） | 80.6% | $0.018473 |

**mock 配置（模拟口径）**

| 配置 | 模拟准确率 | 答对题数 | 落点（部署:请求数） | cost/req | P95 ms |
|---|---:|---:|---|---:|---:|
| single · luna | 44.7% | 134/300 | luna 300 | $0.000269 | 554 |
| single · sol | 62.0% | 186/300 | sol 300 | $0.001075 | 380 |
| single · aster | 78.7% | 236/300 | aster 300 | $0.002687 | 377 |
| shuffle | 61.3% | 184/300 | aster 105 / luna 102 / sol 93 | $0.001441 | 740.1 |
| least_busy | 64.0% | 192/300 | luna 100 / aster 100 / sol 100 | $0.001296 | 560.2 |
| latency | 44.7% | 134/300 | luna 266 / sol 25 / aster 9 | $0.000417 | 373.1 |
| cost | 44.7% | 134/300 | luna 300 | $0.000269 | 595.7 |
| fallback | 44.7% | 134/300 | luna 300（0 错误） | $0.000269 | 738.6 |
| complexity | 51.3% | 154/300 | luna 215 / sol 4 / aster 81 | $0.001308 | 643.5 |

分难度模拟准确率（各配置，按实际落点部署判对）：easy / medium / hard 分别为 luna 73.0/46.0/15.0%、sol 89.0/66.0/31.0%、aster 99.0/84.0/53.0%、shuffle 85.0/64.0/35.0%、least_busy 87.0/73.0/32.0%、latency 71.0/47.0/16.0%、cost 与 fallback 73.0/46.0/15.0%、complexity 75.0/54.0/25.0%；每个配置明细里另有各难度档的落点分布与各部署落点统计（请求数 / 答对题数）。

并发阶梯（shuffle）：RPS 22.2→26.4→26.5→25.4→22.8，P50 40.6→709.8 ms。

**读结论**：在这 300 条与当前三列（各来源 cheap/mid/flagship）口径下，`mock-gpt-6.1-aster` 在 7 个题型上都是离线最优部署（按题型分流没有额外收益），单部署 aster 78.7% 仅比 Oracle 80.6% 低 1.9 个百分点；随机/成本/延迟类配置质量降到 44.7%~64.0%，`complexity` 启发式规则把 215/300 判给 luna、81 条判给 aster 后只有 51.3%，低于随机对照 `shuffle` 的 61.3%（`least_busy` 64.0%），且 hard 档仍有 72 条落在 luna。这轮结果主要说明：机制与统计链路正确、成本/延迟/回退策略按配置生效，但**在当前数据与三列选法下“省钱且质量不降”尚未达成**；要提升需要让 cheap/mid 列更有区分度（或换更贴近目标模型的三列），并同步改进 auto 分类/阈值，且参数只在 train 上拟合、在 holdout 上报告。

## 6. 口径与边界

- 质量均为模拟口径：所选部署对应 `ref_matrix.scores` 列 `>= 0.5` 判对；不代表真实模型能力。
- 成本：mock 用虚拟定价（luna 1x / sol 4x / aster 10x，input 1e-6×倍数、output 2e-6×倍数）乘响应 `usage` 算出（`prompt_tokens` 为输入、`completion_tokens` 为输出、mock 默认 8 个 token）；表中 `cost/req` 是该配置总成本 ÷ 请求数得到的**平均每请求成本**（美元），不是固定单价；离线用 `ref_matrix.costs`（基准原始 total_cost）。
- 真实模型质量、真实计费、真实限流/超时/上下文窗口只能接真实上游后测；届时把 3 部署 × 300 条（temperature=0）重跑生成新矩阵，GT 220 条机械判分、开放式 80 条配对 judge，分别报告，不混算。
- 样例报告：`reports/` 目录。