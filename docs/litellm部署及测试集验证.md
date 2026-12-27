# LiteLLM 部署及测试集验证

## 0. 这份指南做什么

本指南只讲**怎么把评测跑起来、验证和读报告**：环境准备 → 启动/切换配置 → offline/mock 执行 → 报告解读 → 排障。测试集的构成、字段、难度与部署列，以及部署/模型组设计和指标定义，见《路由测试集与设计》。

评测分两类，全程不调用真实 LLM：

1. **offline 离线矩阵回放**：读取每条样本自带的 `ref_matrix`，直接算离线基准；
2. **mock 网关实跑**：用 3 个命名 mock 部署跑 7 个路由配置和并发阶梯，验证网关路由机制、配置渲染、指标统计与网关启停。

> 质量数字均为**模拟口径**（`mode=mock, simulated_quality=true`，判定规则见《路由测试集与设计》开头的 `ref_matrix` 说明）；不代表任何真实模型能力。mock 阶段只回答“机制是否按配置工作、数据是否支持路由差异”。

下面的命令都在 `testsets` 目录（仓库内为 `home-infra/apps/litellm/bench/testsets/`）里执行，路径参数全部用相对路径，不依赖本机绝对路径。

## 1. 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11（cmd / PowerShell 均可）；Linux/macOS 用同样脚本，把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python` |
| Python | 3.10+（实测 3.13） |
| 网络 | 首次 `setup` 需要 pip 源（默认阿里云 PyPI 镜像）和便携 PostgreSQL 下载（默认阿里云 Maven 镜像） |
| 端口 | `4000`（LiteLLM 网关）、`4120`（mock 上游）、`55432`（便携 PostgreSQL） |
| 启动前 | 无遗留 `litellm` / `mock_upstream` 进程占用上述端口；`config.yaml` 与 `litellm.env` 已生成 |

**环境准备（全部 pip 安装）：**

```bat
cd testsets
python local_env.py setup        :: 创建 .venv + 安装 litellm[proxy]==1.115.1 与 prisma + 下载/初始化便携 PG 16.15 + 建库 + 写 config.yaml/litellm.env
python local_env.py start-pg     :: 启动便携 PostgreSQL（127.0.0.1:55432）
python local_env.py status       :: 查看 venv / PG / 配置文件状态
```

`local_env.py setup` 做的事：

- `.venv` 内安装 `litellm[proxy]==1.115.1` 与 `prisma<1.0,>=0.11.0`；
- 对 `litellm/proxy/schema.prisma` 执行 `prisma generate`；
- 下载并解压便携 PostgreSQL 16.15 到 `.runtime/pg`，初始化数据目录 `.runtime/pgdata`，监听 `127.0.0.1:55432`，创建业务库；
- 生成 `config.yaml`（模型组 `fast`→luna、`capable`→sol、`flagship`→aster、`auto`→complexity_router，auto 按难易在 fast / capable / flagship 三档间分流）与 `litellm.env`（`LITELLM_MASTER_KEY`、`DATABASE_URL`、`LITELLM_LOCAL_MODEL_COST_MAP=True`）。

> 便携 PG 默认用 `LOCAL_PG_PORT=55432`、`LOCAL_PYPI`、`LOCAL_PG_JAR_URL` 可覆盖；`setup` 之后 PG 用 `start-pg` / `stop-pg` / `status` 单独管理，不随评测命令启停。

## 2. 目录与产物

```
testsets/
  build_unified_testset.py       重建 300 条测试集（需要 pandas/numpy/pyarrow 与原始基准）
  deployments.py                 3 个命名部署注册表（列号由样本 deployment_cols 指定）
  mock_upstream.py               mock 上游（:4120）
  graders.py                     判分器（mcq_letter / numeric / exact / math_expr）
  run_unified_eval.py            offline + mock 评测运行器
  gateway_ctl.py                 独立启动/管理网关进程（start/status/stop）
  local_env.py                   pip 环境准备与便携 PG 管理
  paths.py                       路径解析
  config.yaml / litellm.env      网关基础配置（不入库，由 local_env.py 生成；评测不改动 config.yaml）
  configs/<配置>.yaml            每个评测配置一份固定 yaml（single / shuffle / least_busy / latency / cost / fallback / complexity）
  unified/routing_eval.jsonl     300 条统一测试集（随目录分发）
  unified/manifest.json          计数 / 指纹 / 配额网格 / 自检结果
  reports/                       报告输出（unified_<ts>.{md,json}）
```

> 评测时不再复制/覆盖 `config.yaml`：每个配置直接按配置 id 渲染到 `configs/<配置>.yaml`，网关以该文件启动，结束后只停进程；因此没有配置备份与恢复步骤。

## 3. 照做流程（4 步）

### Step 1：构建统一测试集（可选，仓库已附带成品）

```bat
python build_unified_testset.py --data-root data
```

- 原始基准默认读取本目录下的 `data/`（`raw/routerbench`、`extracted/llmrouterbench`）；若放在别处，用相对路径（如 `--data-root ..\routing_bench`）或环境变量 `ROUTING_BENCH_DATA` 指定；
- 输出：`unified/routing_eval.jsonl` + `unified/manifest.json`；
- 脚本自带 11 项自检，全部通过才写出并正常退出（自检项与数据集设计见《路由测试集与设计》的「数据集构建与自检」）；
- 已随目录分发成品时无需重跑。

### Step 2：离线回放（不切配置、不重启网关）

```bat
.venv\Scripts\python.exe run_unified_eval.py --mode offline
```

- 输出报告：`reports/unified_<ts>.{md,json}`；终端打印 `random / loo / oracle`；
- 不访问网络，也不需要网关/PG。

### Step 3：冒烟（只跑一个配置 + 12 条，约 1~2 分钟）

```bat
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process ^
  --configs single --limit 12 --no-ladder --concurrency 4
```

首次拉起网关约 80~90s（Prisma migration、日志索引检查、模块导入）；看到 `[cfg single] ... ready=True` 与 `[done single] ... err=0` 即通过。检查报告里 `Link 核对` 为 100%。

### Step 4：全量 mock 评测（7 配置 + 并发阶梯，约 11 分钟）

```bat
.venv\Scripts\python.exe run_unified_eval.py --mode all --gateway-backend process --concurrency 8
```

- 顺序：offline → `single` → `shuffle`（+并发阶梯 1/2/4/8/16）→ `least_busy` → `latency` → `cost` → `fallback` → `complexity` → 停止网关；
- 每个配置写入 `configs/<配置>.yaml` 并用它启动网关，`config.yaml` 全程保持原样，不做备份/替换/恢复；
- 输出：`reports/unified_<ts>.md` 与 `.json`；终端 `===== SUMMARY =====` 汇总每个配置的请求数、错误数、模拟准确率、落点分布、P95；
- 收尾检查：`netstat -ano | findstr ":4000 :4120"` 无监听，便携 PG 仍在 `127.0.0.1:55432`；如默认停止网关后还需要自用网关，再单独 `gateway_ctl.py start` 或按自己的部署方式启动。

## 3.1 独立网关 + 复用评测（同一配置反复跑）

```bat
:: 1) 单独起网关（渲染到 configs/<id>.yaml，隐藏后台守护进程，关掉窗口不退出）
.venv\Scripts\python.exe gateway_ctl.py start --config-id single
.venv\Scripts\python.exe gateway_ctl.py status

:: 2) 复用已运行网关跑评测（不切配置/不重启/不停网关，mock 上游自动拉起并清理）
.venv\Scripts\python.exe run_unified_eval.py --mode mock --gateway-backend process ^
  --configs single --reuse-gateway --limit 12 --no-ladder

:: 3) 换配置要先停再起
.venv\Scripts\python.exe gateway_ctl.py stop
.venv\Scripts\python.exe gateway_ctl.py start --config-id shuffle
```

`--reuse-gateway` 一次只能测一个配置，且读取 `.gateway/meta.json` 校验当前配置 id；不匹配会提示先 stop 再 start。

## 4. mock 上游协议（`mock_upstream.py`）

- 端点：`http://127.0.0.1:4120/deploy/<部署标识>[__参数]/v1/chat/completions`，另提供 `/health`、`/stats`、`/reset`；
- 对每条样本，按路径中的部署标识查 `ref_matrix.deployment_cols[部署 id]`，得到列号 `k`；`scores[k] >= 0.5` 判对：
  - 有标准答案的 220 条：按 `grader` 类型返回“正确/错误”的具体答案文本（`mcq_letter` 返回字母、`numeric`/`math_expr` 返回数值、`exact` 返回参考答案或错值）；
  - 开放式的 80 条：返回 `[mock:<部署>][mock-correct|mock-wrong]` 标记文本（没有标准答案，不参与判分核对）；
- 行为参数可注入：`delay_ms=30`（延迟）、`fail=429|500|context_length_exceeded|content_policy`（固定失败）、`fail_rate=0.5`（随机失败）、`tokens=80`（影响 token 用量与成本）；
- 每次请求写入 `mock_hits.jsonl`（部署、行为、样本 id、模拟对错、状态码）。

## 5. 内置评测配置矩阵（7 个）

各配置的模型组与路由参数见《路由测试集与设计》的「各评测配置的模型组」；运行器内置以下 7 个配置，用来验证路由机制是否按配置生效：

| 配置 id | 请求数 | 验证点 |
|---|---:|---|
| `single` | 900 | 三个单部署组各跑全量，分别统计质量/延迟/成本作为基线（不合并平均） |
| `shuffle` | 300 | 随机对照基线 + 并发阶梯 |
| `least_busy` | 300 | 在途最少优先 |
| `latency` | 300 | 延迟感知路由（各部署注入 5/80/250ms） |
| `cost` | 300 | 成本感知路由（虚拟定价 1x/4x/10x） |
| `fallback` | 300 | 主组 429 时跨组回退是否生效、请求最终落到哪 |
| `complexity` | 300 | auto complexity 分类（启发式规则）落点 |

## 6. 报告结构与指标解读

报告文件：`reports/unified_<ts>.{md,json}`。指标定义见《路由测试集与设计》的「指标定义」，这里只列报告结构与阅读要点。

**报告结构**（md 依次）：

1. 部署列映射表；
2. 离线回放：Random、Best-Single、Type-Best（样本内 / 留一验证）、Oracle + 成本 + 分难度模拟准确率（直接按三个部署列静态统计，不经过网关）；
3. mock 配置汇总与各配置明细：`single` 的三个单部署组分行列出，其余配置一行；汇总表给模拟准确率、答对题数、延迟、成本、Link 核对与落点（部署:请求数）；明细里给各部署落点统计（请求数 / 答对题数）、各题型模拟准确率、分难度模拟准确率（附该难度档的落点分布）、延迟、Link 核对；
4. 并发阶梯；
5. 口径与限制。

**读报告注意**：

- `模拟准确率` = 正确数 / 300（HTTP 失败记错），按所选部署对应列 `ref_matrix.scores >= 0.5` 判断对错，不代表真实模型能力。
- `single` **必须看三个单部署组各自的结果**（`single-luna` / `single-sol` / `single-aster`），不要把它们合成一个平均值；汇总表里已拆成三行，明细里另有独立的成本/延迟/Link 表。
- `Link 核对` 只统计**有标准答案的 220 条**：mock 上游对每条有答案样本返回具体答案文本（正确或故意返回错答案），`graders.py` 再判一次，与矩阵里 `scores >= 0.5` 的标记比对；220/220 表示链路一致。开放式 80 条没有标准答案、不判分，所以不会出现在分子分母里。
- `cost/req` 是**平均每请求成本**（该配置总成本 ÷ 请求数，单位美元），不是固定单价，也不是真实账单。每次请求的 `usage` 里 `prompt_tokens` 是输入 token、`completion_tokens` 是输出 token（mock 默认 8 个 token）、`total_tokens` 为两者之和；单次成本 = 输入 token × 输入单价 + 输出 token × 输出单价（虚拟单价：luna 输入 $1 / 输出 $2 每百万 token，sol $4 / $8，aster $10 / $20）。各题 prompt 长度不同，故单次费用略有差异，表里是 300 条的平均值。举例：`single · luna` 约 $0.000269/请求 × 300 ≈ $0.081（约 0.58 元），`single · aster` 约 $0.002687/请求 × 300 ≈ $0.81（约 5.8 元），仅用于比较贵/便宜档的倍率关系，不是真实报价。
- `落点`（每个请求最终分到哪个部署）按响应头里的 `x-litellm-model-id` 统计，表里写成短名计数（如 `luna:215 / sol:4 / aster:81`）；某配置只落到预期部署（如 `cost` 全落 luna）说明策略生效。明细里的「各部署落点统计」按部署列出请求数、答对题数和模拟准确率，可看每个模型实际做了多少题、答对多少题。
- 离线与 mock 的准确率不要直接混比：前者是矩阵离线聚合（原始得分均值），后者是经网关请求后的实测（按 ≥0.5 判对，含失败与并发影响）；mock 内部同口径比较（如 `cost` / `shuffle` / `single`）。
- 报告里有两处「分难度模拟准确率」，含义不同：
  - **离线回放**里那张（只有 luna / sol / aster 三列）：直接取 `ref_matrix` 三列，在 easy / medium / hard 各 100 条上按 `>= 0.5` 判对统计，不经过网关，用于核对难度分档方向（easy 档应高于 medium，medium 高于 hard）；数值与 `single` 的三个单部署组一致。
  - **mock 各配置明细**里的那张：按该配置实际落点部署逐题判对统计，并列出每个难度档的落点分布，用来看策略有没有“把简单题发便宜档、难题发贵档”。例如 `complexity` 的 easy 档 100 条里 73 条落 luna、27 条落 aster，hard 档仍有 72 条落 luna、只有 28 条落 aster。
- `complexity` 为本地启发式规则，不代表真实难度识别效果。
- 判断“省钱且质量不降”要同时看同一题上逐题对比的准确率差与成本/请求下降，不要只看单侧。

## 7. 本次实跑结果

实跑：`--mode all --gateway-backend process --concurrency 8`，耗时 9m50s，错误率均 0%，Link 核对 100%，报告 `reports/unified_20261227-204700.md`（测试集 sha256 `d6360c2b036caf73…`）。

**离线（300 条）**

| 策略                                | 模拟准确率 | 说明                |
| --------------------------------- | ----- | ----------------- |
| Random                            | 58.8% | 3 部署逐题取平均         |
| Best-Single（`mock-gpt-6.1-aster`） | 75.1% | 全样本最优单部署          |
| Type-Best (in-sample)             | 75.1% | 按题型选最优部署（样本内，偏乐观） |
| Type-Best LOO                     | 75.1% | 留一验证：用同题型其他题选部署   |
| Oracle                            | 80.6% | 逐题选最高分（理想上限）      |

离线成本（300 条带成本）：Random $0.014284/请求，Type-Best LOO $0.032313，Oracle（同分取最便宜）$0.018473。7 个类型的离线最优部署均为 `mock-gpt-6.1-aster`。

分难度模拟准确率（单部署按 `scores >= 0.5` 判对，easy 100 条 / medium 100 条 / hard 100 条）：

| 难度 | `mock-gpt-6-luna` | `mock-gpt-6.1-sol` | `mock-gpt-6.1-aster` |
|---|---:|---:|---:|
| easy | 73.0% | 89.0% | 99.0% |
| medium | 46.0% | 66.0% | 84.0% |
| hard | 15.0% | 31.0% | 53.0% |

**mock 配置**

| 配置                      |  请求 |  错误率 | 模拟准确率(300) | 答对题数    | 落点（部署:请求数）                    |  cost/req | P95 ms | Link 核对 |
| ----------------------- | --: | ---: | ---------: | ------- | ----------------------------- | --------: | -----: | ------: |
| single · `single-luna`  | 300 | 0.0% |      44.7% | 134/300 | luna 300                      | $0.000269 |    554 | 220/220 |
| single · `single-sol`   | 300 | 0.0% |      62.0% | 186/300 | sol 300                       | $0.001075 |    380 | 220/220 |
| single · `single-aster` | 300 | 0.0% |      78.7% | 236/300 | aster 300                     | $0.002687 |    377 | 220/220 |
| shuffle                 | 300 | 0.0% |      61.3% | 184/300 | aster 105 / luna 102 / sol 93 | $0.001441 |  740.1 | 220/220 |
| least_busy              | 300 | 0.0% |      64.0% | 192/300 | luna 100 / aster 100 / sol 100 | $0.001296 |  560.2 | 220/220 |
| latency                 | 300 | 0.0% |      44.7% | 134/300 | luna 266 / sol 25 / aster 9   | $0.000417 |  373.1 | 220/220 |
| cost                    | 300 | 0.0% |      44.7% | 134/300 | luna 300                      | $0.000269 |  595.7 | 220/220 |
| fallback                | 300 | 0.0% |      44.7% | 134/300 | luna 300（0 错误）                | $0.000269 |  738.6 | 220/220 |
| complexity              | 300 | 0.0% |      51.3% | 154/300 | luna 215 / sol 4 / aster 81   | $0.001308 |  643.5 | 220/220 |

**分难度模拟准确率（mock 各配置，按实际落点部署判对，easy / medium / hard 各 100 条）**

| 配置 | easy | medium | hard |
|---|---:|---:|---:|
| single · `single-luna` | 73.0% | 46.0% | 15.0% |
| single · `single-sol` | 89.0% | 66.0% | 31.0% |
| single · `single-aster` | 99.0% | 84.0% | 53.0% |
| shuffle | 85.0% | 64.0% | 35.0% |
| least_busy | 87.0% | 73.0% | 32.0% |
| latency | 71.0% | 47.0% | 16.0% |
| cost | 73.0% | 46.0% | 15.0% |
| fallback | 73.0% | 46.0% | 15.0% |
| complexity | 75.0% | 54.0% | 25.0% |

（上表与离线那张一致的部分是必然的：`single` 三组固定各用一列，与离线静态统计相同；其余配置的差异来自路由落点，各配置明细里同时给出每个难度档的落点分布，如 `complexity` 的 hard 档 100 条里仍有 72 条发给 luna、只有 28 条发给 aster。）

**并发阶梯（shuffle）**：并发 1/2/4/8/16 → RPS 22.2 / 26.4 / 26.5 / 25.4 / 22.8；P50 40.6 / 72.9 / 147.4 / 310.4 / 709.8 ms（本轮 0 超时）。

**读数**：本集三列口径下 aster 全面占优——7 个类型离线最优均为 aster，单部署 aster 为 78.7%，距逐题选最优的上限 80.6% 仅 1.9 个百分点（按题型分流没有额外收益）；低成本配置质量损失大（cost/latency/fallback 均为 44.7%），`complexity` 51.3% 仍低于随机对照 `shuffle` 61.3%（`least_busy` 64.0%），启发式规则把 215/300 判给 luna、81 条判给 aster，且 hard 档仍有 72 条落在 luna（hard 档只有 25.0%），仍未换来质量保留。全部为模拟机制验证口径，不代表真实模型能力；如需证明“省钱且质量不降”，需改用更具区分度的部署列或接真实模型后重测，并在训练部分/留出部分上验证路由参数。

## 8. 异常处理与排障

### 8.1 异常中断时的处理

评测不会修改 `config.yaml`（每个配置写在 `configs/<配置>.yaml`，网关以该文件启动），因此不需要恢复配置：

```bat
.venv\Scripts\python.exe gateway_ctl.py stop
netstat -ano | findstr ":4000 :4120"
```

若运行器仍在前台运行，等待其 `finally` 停止网关；被强杀时先按上面停掉残留网关，确认 4000/4120 无监听后重跑即可。

### 8.2 常见问题

| 现象 | 处理 |
|---|---|
| `[cfg xxx] ready=False` / 超时 | 查看 `gateway.log` 末尾（配置字段错误、端口占用、Prisma 迁移失败）；脚本会继续下一配置 |
| 启动报 `prisma CLI is neither on PATH` / `Unable to find Prisma binaries` | `.venv\Scripts\python.exe -m pip install "prisma<1.0,>=0.11.0"`，加上 `.venv\Scripts` 到 PATH，执行 `.venv\Scripts\prisma.exe generate --schema .venv\Lib\site-packages\litellm\proxy\schema.prisma`；或重跑 `local_env.py setup` |
| `prisma generate` 报 `UnicodeEncodeError: 'gbk' codec` | `set PYTHONUTF8=1` 后重跑（`local_env.py` 已为子进程设置） |
| 5432/5433 冲突、便携 PG 起不来 | 默认端口 55432；改 `LOCAL_PG_PORT` 并同步 `litellm.env` 的 `DATABASE_URL` |
| 4000/4120 被占用 | `netstat -ano | findstr ":4000 :4120"` 找到 pid，确认不是正在跑的评测后再 `taskkill /PID <pid> /T /F`；或 `--gateway` / `--mock-port` 换端口 |
| 启动报 `UnicodeDecodeError: 'gbk'` 读取 config.yaml | 运行器已注入 `PYTHONUTF8=1`；手工启动时 `set PYTHONUTF8=1` |
| 冒烟长时间无输出/被中断 | 等待 `[cfg ...] gateway launching ...` → `ready=True` 约 50~90s；`finally` 阶段同样会屏蔽二次 Ctrl+C |
| 控制台像卡死 | Windows CMD 快速编辑模式下鼠标选中文字会阻塞输出，点空白处/按 Esc；或重定向日志 `> run.log 2>&1` |
| 想核对当前用的是哪个配置 yaml | 看 `configs/<配置>.yaml`（运行后生成/刷新）；报告首部会写配置文件来源 |

## 9. 边界：mock 能测什么、不能测什么

- **能测**：每个配置渲染到 `configs/<配置>.yaml` 后按配置启动/重启网关、7 类路由策略落点与预期一致、fallback 成功率与落点定位、成本统计与延迟感知、并发吞吐与 P95/P99、mock 返回文本经 grader 判分与矩阵标记的一致性、`single` 三组独立统计。
- **不能测**：真实模型质量、真实 token 计费与上下文窗口、真实上游限流/超时/网络抖动、真实业务流量分布下的路由收益。
- 接真实模型后的重跑方式、口径限制与防过拟合要求见《路由测试集与设计》的「限制与防过拟合」。
