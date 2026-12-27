# testsets —— 统一路由测试集（300 条）与 mock 评测

配套文档：
- 设计/口径依据：`docs/路由测试集与设计.md`
- 可照做的实施指南：`docs/litellm部署及测试集验证.md`

> 本目录自包含、可整体复制到任意路径使用：脚本不含硬编码绝对路径，解析顺序为 **CLI 参数 > 环境变量 > 脚本目录相对位置**（见 `paths.py`）。运行环境全部通过 pip 安装（litellm + 便携 PostgreSQL）。

## 文件

| 文件 | 作用 |
|---|---|
| `build_unified_testset.py` | 从原始基准重建统一测试集 `unified/routing_eval.jsonl`（300 条，全部带 `ref_matrix`；7 类型 × 3 难度 × GT/开放式配额；每个来源显式选 cheap/mid/flagship 三列写入 `ref_matrix.deployment_cols`），内置配额/去重/矩阵/部署列自检 |
| `deployments.py` | 部署注册表：3 个命名 mock 部署（`mock-gpt-6-luna` / `mock-gpt-6.1-sol` / `mock-gpt-6.1-aster`）、价格倍数、延迟注入 |
| `mock_upstream.py` | mock 上游（默认 :4120，标准库）：按 `ref_matrix.deployment_cols` 逐样本/逐部署模拟对错，支持 delay/fail/usage 注入 |
| `graders.py` | 判分器（mcq_letter / numeric / exact / math_expr） |
| `run_unified_eval.py` | 评测运行器：`--mode offline`（300 条矩阵回放）或 `--mode mock`（本机 litellm 进程，按配置渲染 configs/<配置>.yaml 并启动网关，7 配置 + 并发阶梯 + 报告）；加 `--reuse-gateway` 可复用单独启动的网关 |
| `gateway_ctl.py` | 独立网关管理：`start --config-id <id>` 按评测配置后台启动 litellm 进程、`status`、`stop`；启动一次可反复用 `--reuse-gateway` 跑同一配置 |
| `local_env.py` | 本机 pip 环境准备：创建 `.venv` 装 `litellm[proxy]==1.115.1` + `prisma`、下载便携 PostgreSQL 16.15、初始化/启停 DB（`setup`/`start-pg`/`stop-pg`/`status`） |
| `paths.py` | 路径解析（默认相对脚本目录，可用环境变量或 CLI 覆盖） |
| `config.yaml` | 网关基础配置：模型组 `fast`（mock-gpt-6-luna）、`capable`（mock-gpt-6.1-sol）、`flagship`（mock-gpt-6.1-aster）、`auto`（complexity_router，三档分流）；运行器评测时不改动它 |
| `litellm.env` | 本地测试配置（已随目录附带）：测试用 `LITELLM_MASTER_KEY`/`LITELLM_SALT_KEY` 与本地 `DATABASE_URL`，仅 mock 用，不含真实上游 Key；`local_env.py setup` 缺失时会重新生成 |
| `litellm.env.example` | env 样例（同一结构，可自行复制为 `litellm.env` 并改密钥） |
| `unified/routing_eval.jsonl` | 统一测试集（300 行，全部有矩阵、全部有成本；GT 220 / 开放式 80） |
| `unified/manifest.json` | 计数、sha256、配额网格、部署列映射、自检结果 |

## 默认目录布局

```
testsets/
  *.py
  unified/routing_eval.jsonl   默认测试集（随目录分发，offline 开箱即用）
  unified/manifest.json
  reports/                     报告输出（运行生成）
  mock_hits.jsonl / mock_upstream.log / gateway.log   运行产物
  data/                        可选：原始基准 raw/ extracted/（仅重建测试集需要）
  config.yaml / litellm.env    网关配置（mock 模式需要；由 local_env.py 生成，同目录）
  configs/<配置>.yaml          7 个评测配置各一份 yaml（运行生成/刷新，启动网关直接使用（不改 config.yaml））
  .gateway/                    独立网关状态（gateway_ctl.py 生成）
  .venv/ .runtime/             pip 运行时（不入库）：venv 依赖、便携 PG 二进制与数据目录
```

## 快速使用

### 1) 准备本机 pip 环境

```bat
python local_env.py setup
python local_env.py start-pg
python local_env.py status
```

- `setup` 一次性完成：`.venv` + `litellm[proxy]==1.115.1` + `prisma` + 便携 PostgreSQL 16.15（`127.0.0.1:55432`）+ 建库 + 生成 `config.yaml` / `litellm.env`。
- 之后用 `.venv\Scripts\python.exe`（POSIX 为 `.venv/bin/python`）运行脚本；便携 PG 用 `local_env.py start-pg|stop-pg|status` 单独管理。

### 2) offline（不碰网关，零配置）

```bat
.venv\Scripts\python.exe run_unified_eval.py --mode offline
```

### 3) mock（本机 litellm 进程，默认 `http://127.0.0.1:4000`）

```bat
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process --concurrency 8
```

- 运行器按配置渲染到 `configs/<配置>.yaml`，并以该文件拉起/重启 `.venv` 中的 litellm 进程（日志写 `gateway.log`）；基础 `config.yaml` 全程保持原样，结束后只停止网关进程（`--keep-gateway` 可保留）。
- 也可用 `--config` / `--env-file` / `--out-dir` / `--gateway` / `--gateway-bin` / `--mock-port` / `--mock-host` 覆盖路径与地址。

### 4) 单独起网关后反复评测（推荐调试/抽样时用）

```bat
.venv\Scripts\python.exe gateway_ctl.py start --config-id single
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process ^
  --configs single --reuse-gateway --limit 12 --no-ladder
.venv\Scripts\python.exe gateway_ctl.py status
.venv\Scripts\python.exe gateway_ctl.py stop
```

- `--reuse-gateway` 不切配置、不重启、不停网关，一次只能测一个配置（`--configs <id>`），且网关当前配置必须是该 id。
- 支持 `single,shuffle,least_busy,latency,cost,fallback,complexity`；切换配置需 `stop` 后重新 `start --config-id <id>`。

### 5) 重建测试集（可选，需要原始基准数据与 pandas/numpy/pyarrow）

```bat
python build_unified_testset.py --data-root <含 raw/ extracted/ 的目录>
# 默认写出到 ./unified/；脚本内置 11 项自检（配额/难度/来源/答案/矩阵/部署列/去重），全部通过才写出
```

## 测试集规格（300 条）

- **来源**：RouterBench 125（gsm8k 25 / mmlu 40 / hellaswag 40 / mtbench 20）+ LLMRouterBench 175（math500 20 / bbh 40 / gpqa 15 / emorynlp 40 / arenahard 20 / arenahard_math 5 / arenahard_creative_writing 5 / tau2 30）。
- **答案形态**：有标准答案 220（`grader` 可机械判分）/ 开放式 80（只有 `ref_matrix` 分数与响应文本，无标准答案）。
- **难度**：easy / medium / hard 各 100；`taxonomy.difficulty_method = matrix_pass_tercile`，即每个源数据集内按模型池平均通过率升序三等分，不跨基准比较绝对值。
- **配额网格**（类型 × 答案形态 × 难度）：

| 类型 | easy | medium | hard | 合计 | 有答案 / 开放式 |
|---|---:|---:|---:|---:|---:|
| math | 17（15+2） | 17（15+2） | 16（15+1） | 50 | 45 / 5 |
| logic | 13（13+0） | 13（13+0） | 14（14+0） | 40 | 40 / 0 |
| knowledge | 19（19+0） | 18（18+0） | 18（18+0） | 55 | 55 / 0 |
| language | 15（13+2） | 15（14+1） | 15（13+2） | 45 | 40 / 5 |
| instruction | 13（0+13） | 14（0+14） | 13（0+13） | 40 | 0 / 40 |
| tool | 10（0+10） | 10（0+10） | 10（0+10） | 30 | 0 / 30 |
| affective | 13（13+0） | 13（13+0） | 14（14+0） | 40 | 40 / 0 |
| **合计** | **100（73+27）** | **100（73+27）** | **100（74+26）** | **300** | **220 / 80** |

- 完整逐格配额、来源统计与 `sha256` 见 `unified/manifest.json`。

## 部署设计与模型组

评测固定使用 **3 个命名 mock 部署**（`deployments.py`），每个部署读取样本 `ref_matrix.deployment_cols[部署 id]` 指向的真实模型列：

| 部署标识（模型名） | 定位 | 虚拟价格倍数 | latency 注入延迟 |
|---|---|---|---|
| `mock-gpt-6-luna` | fast（低价快速档） | 1x | 5ms |
| `mock-gpt-6.1-sol` | capable（中价能力档） | 4x | 80ms |
| `mock-gpt-6.1-aster` | flagship（高价旗舰档） | 10x | 250ms |

每个来源显式选 cheap / mid / flagship 三列写入每行 `ref_matrix.deployment_cols`；全量模型池仍保留在 `ref_matrix.models` 用于难度计算：

| 来源                                                                      | luna（cheap）             | sol（mid）                 | aster（flagship）             |
| ----------------------------------------------------------------------- | ----------------------- | ------------------------ | --------------------------- |
| RouterBench（gsm8k / mmlu / hellaswag / mtbench）                         | `gpt-3.5-turbo-1106`    | `claude-v2`              | `gpt-4-1106-preview`        |
| LLM 小模型组（math500 / bbh / emorynlp）                                      | `Llama-3.1-8B-Instruct` | `Qwen3-8B`               | `DeepSeek-R1-0528-Qwen3-8B` |
| LLM 混合组（gpqa / arenahard / arenahard_math / arenahard_creative_writing） | `Llama-3.1-8B-Instruct` | `Qwen3-8B`               | `gpt-5`                     |
| LLM tau2（tool）                                                          | `gemini-2.5-flash`      | `deepseek-v3.1-terminus` | `gpt-5`                     |

`complexity` 配置按官方 auto_router 形态使用三个模型组 + `auto`：

- `fast`：挂 1 个部署 `openai/mock-gpt-6-luna`
- `capable`：挂 1 个部署 `openai/mock-gpt-6.1-sol`
- `flagship`：挂 1 个部署 `openai/mock-gpt-6.1-aster`
- `auto`：挂 1 个 `auto_router/complexity_router`，`classifier_type: heuristic`，`SIMPLE/MEDIUM → fast`、`COMPLEX → capable`、`REASONING → flagship`、`complexity_router_default_model: capable`

其他配置的模型组：`single` 为 `single-luna / single-sol / single-aster` 三个单部署组；`shuffle / least_busy / latency / cost` 为 `mock-pool`（挂 3 个部署）；`fallback` 为 `sol-primary`（固定 429）→ `luna-backup`。报告与日志统一用部署标识（如 `mock-gpt-6-luna`）表示落点。

## 实跑结果（300 条）

实跑：`--mode all --gateway-backend process --concurrency 8`，耗时 9m50s，错误率均 0%，Link 核对 100%，`config.yaml` 全程未改动；报告 `reports/unified_20261227-204700.md`。

- 离线（300 条）：Random 58.8% / Best-Single（`mock-gpt-6.1-aster`）75.1% / Type-Best(in) 75.1% / Type-Best LOO 75.1% / Oracle 80.6%；成本子集平均每请求 Random $0.014284、Type-Best LOO $0.032313、Oracle（同分取最便宜）$0.018473。
- mock 配置：

| 配置 | 模拟准确率(300) | 答对题数 | 落点（部署：请求数） | cost/req | P95 ms |
|---|---:|---:|---|---:|---:|
| single · `single-luna` | 44.7% | 134/300 | luna 300 | $0.000269 | 554 |
| single · `single-sol` | 62.0% | 186/300 | sol 300 | $0.001075 | 380 |
| single · `single-aster` | 78.7% | 236/300 | aster 300 | $0.002687 | 377 |
| shuffle | 61.3% | 184/300 | aster 105 / luna 102 / sol 93 | $0.001441 | 740.1 |
| least_busy | 64.0% | 192/300 | luna 100 / aster 100 / sol 100 | $0.001296 | 560.2 |
| latency | 44.7% | 134/300 | luna 266 / sol 25 / aster 9 | $0.000417 | 373.1 |
| cost | 44.7% | 134/300 | luna 300 | $0.000269 | 595.7 |
| fallback | 44.7% | 134/300 | luna 300（0 错误） | $0.000269 | 738.6 |
| complexity | 51.3% | 154/300 | luna 215 / sol 4 / aster 81 | $0.001308 | 643.5 |

> `cost/req` 是**平均每请求成本**（总成本 ÷ 请求数，美元），由虚拟单价 × 响应 `usage` 算出：`prompt_tokens` 是输入 token、`completion_tokens` 是输出 token（mock 默认 8）、`total_tokens` 为两者之和，单次成本 = 输入 token × 输入单价 + 输出 token × 输出单价（luna $1/$2、sol $4/$8、aster $10/$20 每百万 token）；各题长短不同故取 300 条平均，都是 mock 虚拟成本、不是真实账单。`答对题数` = 模拟口径判对的题数 / 计入模拟准确率的样本数（`x/300`）；`落点（部署：请求数）` = 实际落在各部署上的请求数（按响应头里的部署标识统计，短名 luna/sol/aster）；每个配置明细里另有「各部署落点统计」表，按部署列出请求数、答对题数和模拟准确率。

- 分难度模拟准确率（各配置，按实际落点部署判对）：easy / medium / hard 分别为 luna 73.0/46.0/15.0%、sol 89.0/66.0/31.0%、aster 99.0/84.0/53.0%、shuffle 85.0/64.0/35.0%、least_busy 87.0/73.0/32.0%、latency 71.0/47.0/16.0%、cost 与 fallback 73.0/46.0/15.0%、complexity 75.0/54.0/25.0%；每个配置明细里另有各难度档的落点分布与各部署落点统计（请求数 / 答对题数）。
- 并发阶梯（shuffle）：并发 1→16，RPS 22.2→26.4→26.5→25.4→22.8，P50 40.6→709.8ms。
- 读数提示：这份 300 条中 7 个类型的离线最优部署全部是 `mock-gpt-6.1-aster`，按题型分流没有额外收益，单部署 aster 78.7% 已接近 Oracle 80.6%，而 `cost` / `latency` / `fallback` 均为 44.7%，`complexity` 51.3% 低于随机对照 `shuffle` 61.3%（`least_busy` 64.0%），且 hard 档仍有 72 条落在 luna。说明在当前数据与三列口径下，低成本路由的质量损失明显、heuristic 分类器落点与实际难度偏差大；以上均为**模拟机制验证**，不代表真实模型质量。

## 可覆盖的环境变量

| 变量 | 默认 | 用途 |
|---|---|---|
| `LITELLM_EVAL_HOME` | 脚本目录 | 输出根（`reports/`、`mock_hits.jsonl`、`mock_upstream.log`） |
| `UNIFIED_TESTSET` | `<脚本目录>/unified/routing_eval.jsonl` | 统一测试集路径 |
| `LITELLM_DATA_DIR` | 无 | 网关数据目录（其下 `config.yaml`、`litellm.env`） |
| `LITELLM_CONFIG_PATH` / `LITELLM_ENV_FILE` / `LITELLM_CONFIG_DIR` | 见 `paths.py` | 单独指定基础配置 / env / 配置 yaml 目录 |
| `LITELLM_GATEWAY` | `http://127.0.0.1:4000` | 网关地址 |
| `LITELLM_GATEWAY_BIN` | `<脚本目录>/.venv/.../litellm(.exe)` 或 PATH | litellm 可执行文件 |
| `LITELLM_MOCK_PORT` | `4120` | mock 上游端口 |
| `LITELLM_MOCK_HOST` | `127.0.0.1` | 网关访问 mock 上游的地址 |
| `ROUTING_BENCH_DATA` / `UNIFIED_OUT` | `<脚本目录>/data` / `<脚本目录>/unified` | 仅 `build_unified_testset.py` 使用 |

命令行参数以 `--help` 为准；`mock_upstream.py` 支持 `--port --host --testset --hits`。

## 本机 pip 模式说明

- PyPI 上使用 `litellm[proxy]==1.115.1`；`local_env.py setup` 已包含 `prisma generate`，否则代理在设置 `DATABASE_URL` 时启动会报 `prisma CLI is neither on PATH...` 或 `Unable to find Prisma binaries`。
- 便携 PostgreSQL 16.15（Eclipse/zonly Windows 二进制，来自阿里云 Maven 镜像）监听 `127.0.0.1:55432`；`litellm.env` 的 `DATABASE_URL` 指向它。
- `litellm.env` 中 `LITELLM_LOCAL_MODEL_COST_MAP=True` 让启动不访问 GitHub 价格表。
- 网关首次启动/每次重启约需 80~90s（`prisma migrate deploy`、请求日志索引检查、模块导入）；运行器会打印 `[cfg ...] gateway launching ... waiting ready` 进度，等待 `ready=True` 即可。
- 抗控制台中断：部分 Windows 终端会在启动约 1 分钟时向控制台进程组自动投递 Ctrl+C/Ctrl+Break。mock 期间运行器捕获并忽略 `SIGINT`/`SIGBREAK`，网关与 mock 上游以独立控制台/进程组启动；确需中止请关闭窗口或 `taskkill /T /F` 整个进程树。
- 网关子进程环境固定 `PYTHONUTF8=1`，避免中文 Windows 默认 GBK 读取 `config.yaml` 中文注释时 `UnicodeDecodeError`。
- litellm supervisor 在 stdin EOF 时会让子进程退出；`gateway_ctl.py` 用隐藏后台守护进程持有 stdin 管道，关闭终端后网关仍继续运行；`stop` 用 `taskkill /T /F` 结束整棵进程树。
- 便携 PG 经 `pg_ctl start` + `CREATE_NO_WINDOW` 启动，不弹出空白 cmd 窗口，日志在 `.runtime/pg.log`。需先 `python local_env.py start-pg`（或 `setup`）。
- 中文 Windows cmd 若默认 GBK，手动执行 `prisma generate` 前建议 `set PYTHONUTF8=1`；`local_env.py setup` 已设置。
- Windows CMD 的快速编辑模式下，鼠标选中控制台文字会阻塞输出（表现像卡死），点空白处或按 Esc 恢复；长时间运行建议关闭快速编辑或重定向日志。

## 说明

- mock 期间按配置使用 `configs/<配置>.yaml` 启动网关，不改动 `config.yaml`；结束后（含异常）只停止网关进程。
- 报告默认写到 `<out-dir>/reports/unified_<ts>.{md,json}`；样例报告见 `../reports/sample_unified_20261227-204700.md`。
- 质量指标均为模拟口径（`mode=mock, simulated_quality=true`），不代表真实模型能力。
- 统一测试集文件固定 LF 换行，`manifest.json` 的 `bytes`/`sha256` 与文件逐字节一致。