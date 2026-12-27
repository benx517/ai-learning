# LiteLLM 免费上游接入与质量评测

> 实测日期：2026-12-24。基于本机 `home-infra/apps/litellm`（LiteLLM 1.115.0 + PostgreSQL 16）接入三家国内免费推理层，并用 `litellm-router-bench` 做路由验证与真实质量抽检。
> 免费政策/模型清单会变，以各家控制台当期价格页与 Rate Limits 为准；文中不包含任何真实密钥。

## 1. 接入架构

- **网关**：LiteLLM Proxy `http://127.0.0.1:4000`（OpenAI 兼容 `/v1/*`、管理 `/ui`、存活 `/health/liveliness`）。
- **持久化**：PostgreSQL 16（`LiteLLM_VerificationToken` 虚拟 Key、`LiteLLM_SpendLogs` 消费日志、UI 配置）。
- **上游配置**：`config.yaml` 只引用 `os.environ/<VAR>`，真实 Key 放仓库外 `litellm.env`（不入库、不提交）。
- **路由策略**：`simple-shuffle`、`num_retries: 2`、组间 `fallbacks`（`glm-free -> [sf-free, ms-free]`、`sf-free -> [ms-free]`）、`drop_params: true`。
- **生成脚本**：读取 env 中非空 Key → 各家 `/models` 过滤模型 ID → 真实 ping 预检（至少 1 个 200 才写入）→ 备份旧 `config.yaml` → 重写配置并重启网关 → 逐组 ping 输出 PASS/FAIL；支持 `--dry-run` / `--verify-only`。

## 2. 免费上游实测

| 提供方 | 免费口径（2026-12-24） | `api_base` | 实际接入模型 | 组名 | 实测与限制 |
|---|---|---|---|---|---|
| 智谱 BigModel | GLM-4.7-Flash / 4.5-Flash / 4.6V-Flash 官方定价页标免费 | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.7-flash`、`glm-4.5-flash`、`glm-4.6v-flash` | `glm-free`、`glm-vl-free` | 手机号注册免绑卡；`glm-4.7-flash` 常 1305 拥堵，`glm-4.5-flash` 可用；`glm-4.6v-flash` 并发 1，超出返回 429 |
| 硅基流动 SiliconFlow | 价目页标「免费」的 7B/9B 级模型 | `https://api.siliconflow.cn/v1` | `Qwen2.5-7B-Instruct`、`GLM-4-9B-0414`、`GLM-Z1-9B-0414`、`Qwen3-8B`、`DeepSeek-R1-0528-Qwen3-8B` | `sf-free` | 需实名；5 模型均 200，单次 0.4s～18s，R1 最慢 |
| 魔搭 ModelScope | 每日免费推理额度（魔粒） | `https://api-inference.modelscope.cn/v1` | `Qwen/Qwen3.8-Flash-Next`、`mistralai/Mistral-Large-Instruct-2407`、`deepseek-ai/DeepSeek-V4.1-Flash-1017` | `ms-free` | 需登录并完成邮箱验证；`/models` 中部分模型无 provider(400) 或限流(429)，按白名单 + `/models` 过滤 |

**Key 获取入口**：智谱 <https://open.bigmodel.cn/> → 控制台 API Keys；硅基流动 <https://cloud.siliconflow.cn/> → 实名后 API 密钥；魔搭 <https://modelscope.cn/> → 访问令牌 / API-Inference Token。仅写入仓库外 env（变量名：`ZHIPU_API_KEY` / `SILICONFLOW_API_KEY` / `MODELSCOPE_API_KEY`）。

**已知限制**：免费层高峰延迟波动大（同组 0.8s～20s）；推理模型在 `max_tokens` 偏小时可能把预算耗在 reasoning 导致 `content` 为空；智谱 `/models` 不含免费 Flash，需按固定 ID 调用；不可用/欠费/未实名 Key 由预检跳过，不写入配置。

## 3. 路由验证框架（Mock）

`litellm-router-bench/` 使用 Mock 上游验证 10 个路由维度，无需真实 Key，基线见该目录 README：

- 负载均衡 T01、权重 T02、跨组 429/500 回退 T03、组内故障转移与冷却 T04、延迟感知 T05、成本感知 T06、上下文窗口回退 T07、并发压测 T08、虚拟 Key 预算/RPM 限流 T09、内容策略回退 T10。
- 实测基线（2026-12-24）：10/10 PASS；并发 8 / 120 请求 25.5 rps，P50 310.7ms / P95 401.8ms / P99 409.7ms。

## 4. 真实上游质量评测

脚本 `litellm-router-bench/run_quality.py` 走真实网关，用同一份 `pool.jsonl` 抽样，自动判分：

- **判分规则**：GSM8K 提取最终数字与 `#### N` 精确匹配；MMLU-Pro / C-MMLU / C-Eval 提取选项字母匹配；IFEval / HumanEval 需规则引擎/代码执行，暂不计分。
- **归因**：读取响应头 `x-litellm-model-name`、`x-litellm-model-group`、`x-litellm-attempted-fallbacks`，区分请求的组、实际服务的底层模型与是否发生回退。
- **指标口径**：同时给出「原始准确率」（空答/超时算错）和「有效作答准确率」（排除 HTTP 失败与空答），避免把推理模型 token 耗尽误判为能力问题。

### 4.1 实测结果（3 组 × 4 数据集 × 每集 10 条，seed=42，max_tokens=1024，并发 4）

| 模型组 | 原始准确率 | 有效作答准确率 | 空答 | HTTP 错误/超时 | 回退次数 |
|---|---|---|---|---|---|
| `glm-free` | 82.5%（33/40） | 94.3%（33/35） | 4 | 1 超时 | 13/40 |
| `sf-free` | 87.5%（35/40） | 92.1%（35/38） | 0 | 2 超时 | 0 |
| `ms-free` | 82.5%（33/40） | 86.8%（33/38） | 2 | 0 | 0 |

- 分数据集原始准确率：GSM8K 100% / 90% / 100%；MMLU-Pro 90% / 80% / 80%；C-MMLU 70% / 90% / 70%；C-Eval 70% / 90% / 80%。
- 按实际服务模型（跨组小样本）：DeepSeek-R1-0528-Qwen3-8B 12/12、Qwen2.5-7B-Instruct 13/14、Qwen3.8-Flash-Next 10/11、DeepSeek-V4.1-Flash-1017 13/15、GLM-4-9B-0414 8/10、glm-4.5-flash 16/21、Mistral-Large-Instruct-2407 10/14。
- `glm-free` 13 次回退来自 `glm-4.7-flash` 拥堵重试后转 `sf-free`；`sf-free` 2 次 180s 超时由 DeepSeek-R1 长推理触发；`ms-free` 0 错误且延迟最低（均约 3s）。
- 空答主要因推理模型把 1024 completion token 耗在 reasoning；`mmlu_pro-0003`、`cmmlu-0003`、`cmmlu-0025`、`ceval-0043` 跨组一致答错，疑似样本/参考答案噪声。
- **样本量说明**：每数据集 10 条仅用于粗看质量量级与网关可靠性，不等同官方完整 benchmark 分数。

完整报告样例：`litellm-router-bench/reports/sample_quality_report_20261224-223224.md`。

## 5. 路由专项基准抽检（离线矩阵 + 在线抽样）

脚本 `litellm-router-bench/run_routing_bench.py`（数据在仓库外 `D:/data/litellm/routing_bench`）。离线基准利用自带的逐 prompt × 逐模型分数矩阵做路由策略对比（不调用真实模型），在线基准 RouterArena 仅抽样待实跑。

- 离线：RouterBench、RouterEval、LLMRouterBench 各 100 条，按类型均衡，seed=42。
- 在线：RouterArena full split（8,400 题）过滤出可自动判分选择题 5,946 题，按 9 领域均衡抽 50 条（难度 easy 31 / medium 17 / hard 2）。

| 基准 | 类型数 | 模型池 | Random | Type-Best (in-sample) | Type-Best LOO | Oracle | Oracle−Random |
|---|---|---|---|---|---|---|---|
| RouterBench | 9 | 11 | 52.8% | 74.2% | 62.6% | 88.9% | +36.1pp |
| RouterEval | 12 | 10/任务 | 69.7% | 82.3% | 60.3% | 97.0% | +27.3pp |
| LLMRouterBench | 7 | 12~38 | 52.2% | 83.0% | 70.0% | 96.0% | +43.8pp |

- **结论**：28.1~36.1pp 的 Oracle−Random 差距说明「按请求挑模型」上限明确；静态 Type-Best LOO 在 RouterBench/LLMRouterBench 提升 10~18pp，但 RouterEval 因每任务仅 8~9 条且池内 10 个模型分数高度同质/并列过多，LOO（60.3%）反而低于 Random（69.7%），说明该基准 100 条量级不足以支撑模型级路由结论，需更大样本或按 prompt 难度特征路由。
- **成本维度**：RouterBench Random $0.001405/请求、LOO $0.003036、Oracle（同分取最便宜）$0.000584；LLMRouterBench 含 0 成本开源模型，Random $0.016621、LOO $0.011511、Oracle $0.006842。Oracle 反而最便宜说明「同分取低价」的性价比选路空间存在。
- **抽样来源结构**：RouterBench 0-shot 36,497 行 × 11 模型，原 `eval_name` 百余子科目归并 9 类；RouterEval 12 任务取 `hard/m=10/all_strong` 池 test split；LLMRouterBench 从 27 数据集中取 7 类代表数据集（math500/humaneval/bbh/gpqa/emorynlp/arenahard/tau2）；RouterArena 为可自动判分子集，不等同官方完整分数。
- **限制**：小样本（每类型 8~15 条）下 in-sample 乐观偏差明显，LOO 方差大；RouterArena 50 条仅抽样、本批次未走生产网关实跑。

完整报告样例：`litellm-router-bench/reports/sample_routing_report_20261225-200335.md`，样本 `litellm-router-bench/samples/*.jsonl`。
