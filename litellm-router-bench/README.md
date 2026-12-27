# LiteLLM 路由评测（litellm-router-bench）

本仓库提供一套**自包含、可复现**的 LiteLLM 路由评测：**300 条统一路由测试集**（全部带「模型 × 样本」打分/成本矩阵）+ **3 个命名 mock 部署** + **8 个路由配置** + 离线回放与 mock 网关实跑，不调用任何真实 LLM 上游。

配套文档：
- 设计/口径：[`docs/统一路由测试集与评测方案.md`](../docs/统一路由测试集与评测方案.md)
- 实施步骤：[`docs/统一路由测试集与评测实施指南.md`](../docs/统一路由测试集与评测实施指南.md)
- 测试脚本与数据：[`testsets/README.md`](testsets/README.md)

## 1. 目录结构

```
litellm-router-bench/
  README.md                      本文件
  testsets/                      统一路由测试集（300 条）+ mock 评测脚本
    build_unified_testset.py     重建 unified/routing_eval.jsonl + manifest.json（11 项验收）
    deployments.py               3 个命名 mock 部署（luna / sol / aster）
    mock_upstream.py             mock 上游（:4120）
    graders.py                   判分器（mcq_letter / numeric / exact / math_expr）
    run_unified_eval.py          offline + mock 运行器（8 配置 + 并发阶梯 + 报告）
    gateway_ctl.py               独立起/停本机网关，配合 --reuse-gateway
    local_env.py                 pip 环境准备：.venv + litellm[proxy] + 便携 PostgreSQL
    paths.py                     路径解析
    config.yaml / litellm.env    网关基础配置（fast / capable / auto）
    unified/routing_eval.jsonl   300 条统一测试集（GT 220 / 开放式 80，难度各 100）
    unified/manifest.json        计数 / sha256 / 配额网格 / 部署列映射 / 验收结果
  reports/                       样例报告
  docs/                          方案与实施指南（在上级 docs/ 目录）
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

:: 4) 全量：8 配置 + 并发阶梯（约 11 分钟；自动备份/切换/恢复 config.yaml）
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

`--reuse-gateway` 不备份、不切配置、不重启、不停网关；一次只能测一个配置，换配置需 `stop` 后重新 `start --config-id <id>`。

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
- 基础配置 `config.yaml` 为官方 auto_router 三组形态：`fast`（luna）、`capable`（sol）、`auto`（`auto_router/complexity_router`，heuristic，SIMPLE/MEDIUM→fast，COMPLEX/REASONING→capable，默认 capable）。

8 个评测配置：`single`（3 个单部署组各跑全量）、`shuffle`、`least_busy`、`latency`、`cost`、`type_route`（按真值 type 映射逐类最优部署）、`fallback`（sol-primary 429→luna-backup）、`complexity`（fast/capable/auto）。

## 5. 实跑结果（300 条，mock 模拟口径）

实跑：`--mode all --gateway-backend process --concurrency 8`，10m55s，错误率 0%，Link 核对 100%，`restore_ok=True`；报告 `reports/unified_20261227-113725.md`。

**离线（300 条，原始成本）**

| 策略 | 模拟准确率 | 平均成本/请求 | 成本/正确 |
|---|---:|---:|---:|
| Random | 58.8% | $0.014284 | $0.024303 |
| Best-Single（`mock-gpt-6.1-aster`） | 75.1% | — | — |
| Type-Best (in-sample) | 75.1% | — | — |
| Type-Best LOO | 75.1% | $0.032313 | $0.042998 |
| Oracle（同分取最便宜） | 80.6% | $0.018473 | $0.022910 |

**mock 配置（模拟口径）**

| 配置 | 模拟准确率 | 落点 | cost/req | P95 ms |
|---|---:|---|---:|---:|
| single（3 组各 300） | 61.8% | luna/sol/aster 各 300（44.7% / 62.0% / 78.7%） | $0.001344 | 375.3 |
| shuffle | 62.0% | luna 91 / sol 102 / aster 107 | $0.001466 | 394.2 |
| least_busy | 62.3% | luna 100 / sol 104 / aster 96 | $0.001365 | 405.2 |
| latency | 45.0% | luna 283 / sol 7 / aster 10 | $0.000372 | 438.5 |
| cost | 44.7% | luna 300 | $0.000269 | 405.6 |
| type_route | 78.7% | aster 300 | $0.002687 | 388.4 |
| fallback | 44.7% | luna 300（0 错误） | $0.000269 | 599.5 |
| complexity | 49.7% | luna 215 / sol 85 | $0.000624 | 435.3 |

并发阶梯（shuffle）：RPS 22.0→26.8→26.0，P50 44.2→607.8 ms。

**读结论**：在这 300 条与当前三列（各来源 cheap/mid/flagship）口径下，`mock-gpt-6.1-aster` 是 7 个类型的共同最优，`type_route` 无法产生分流收益（全落 aster、78.7%，仅比 Oracle 80.6% 低 1.9pp）；随机/成本/延迟类配置质量降到 44.7%~62.3%，`complexity` heuristic 把 215/300 判给 luna 后只有 49.7%，低于随机对照 `shuffle` 的 62.0%。这轮结果主要说明：机制与统计链路正确、成本/延迟/回退策略按配置生效，但**在当前数据与三列选法下“省钱且质量不降”尚未达成**；要提升需要让 cheap/mid 列更有区分度（或换更贴近目标模型的三列），并同步改进 auto 分类/阈值，且参数只在 train 上拟合、在 holdout 上报告。

## 6. 口径与边界

- 质量均为模拟口径：所选部署对应 `ref_matrix.scores` 列 `>= 0.5` 判对；不代表真实模型能力。
- 成本：mock 用虚拟定价（luna 1x / sol 4x / aster 10x，input 1e-6×倍数、output 2e-6×倍数）乘响应 usage；离线用 `ref_matrix.costs`（基准原始 total_cost）。
- 真实模型质量、真实计费、真实限流/超时/上下文窗口只能接真实上游后测；届时把 3 部署 × 300 条（temperature=0）重跑生成新矩阵，GT 220 条机械判分、开放式 80 条配对 judge，分别报告，不混算。
- 样例报告：`reports/` 目录。
