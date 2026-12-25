# 路由基准抽检报告

- 时间：2026-12-25 20:03:35
- 数据根目录：`D:\data\litellm\routing_bench`
- 离线基准：每基准 100 条（按类型均衡，seed=42）；在线 RouterArena：50 条可自动判分选择题（按 9 领域均衡）
- 指标含义：`Random` 均匀随机池期望；`Type-Best (in-sample)` 每类型在样本内选最优模型（乐观）；`Type-Best LOO` 每条用同类型其余样本选模型（留一估计）；`Oracle` 每条取最高分（理论上界）。

## 总览（离线矩阵）

| 基准 | 类型数 | 样本 | 模型池 | Random | Type-Best (in-sample) | Type-Best LOO | Oracle | Oracle−Random |
|---|---|---|---|---|---|---|---|---|
| RouterBench | 9 | 100 | 11 | 52.8% | 74.2% | 62.6% | 88.9% | +36.1pp |
| RouterEval | 12 | 100 | 10/任务 | 69.7% | 82.3% | 60.3% | 97.0% | +27.3pp |
| LLMRouterBench | 7 | 100 | 12~38 | 52.2% | 83.0% | 70.0% | 96.0% | +43.8pp |

**RouterBench 成本（每请求，按原始 total_cost 计）**：

| 策略 | 平均准确率 | 平均成本 |
|---|---|---|
| Random | 52.8% | $0.001405 |
| Type-Best LOO | 62.6% | $0.003036 |
| Oracle（同分取最便宜） | 88.9% | $0.000584 |

**LLMRouterBench 成本（每请求，按原始 cost 计，存在 0 成本开源模型）**：

| 策略 | 平均准确率 | 平均成本 |
|---|---|---|
| Random | 52.2% | $0.016621 |
| Type-Best LOO | 70.0% | $0.011511 |
| Oracle（同分取最便宜） | 96.0% | $0.006842 |

## RouterBench 分类型明细

| 类型 | 样本 | 池模型数 | Random | Type-Best(in-sample) | Type-Best LOO | Oracle | 样本内最优模型 |
|---|---|---|---|---|---|---|---|
| arc | 12 | 11 | 75.0% | 100.0% | 100.0% | 100.0% | `claude-instant-v1` |
| chinese | 11 | 11 | 19.8% | 45.5% | 36.4% | 72.7% | `claude-v1` |
| gsm8k | 11 | 11 | 53.9% | 63.6% | 63.6% | 70.5% | `claude-instant-v1` |
| hellaswag | 11 | 11 | 47.9% | 81.8% | 63.6% | 100.0% | `gpt-4-1106-preview` |
| mbpp | 11 | 11 | 52.9% | 72.7% | 72.7% | 81.8% | `mistralai/mixtral-8x7b-chat` |
| mmlu | 11 | 11 | 58.7% | 90.9% | 63.6% | 100.0% | `gpt-4-1106-preview` |
| mtbench | 11 | 11 | 58.4% | 77.3% | 71.8% | 92.7% | `gpt-4-1106-preview` |
| rag | 11 | 11 | 55.6% | 61.4% | 52.3% | 81.8% | `mistralai/mistral-7b-chat` |
| winogrande | 11 | 11 | 51.2% | 72.7% | 36.4% | 100.0% | `mistralai/mistral-7b-chat` |

## RouterEval 分类型明细

| 类型 | 样本 | 池模型数 | Random | Type-Best(in-sample) | Type-Best LOO | Oracle | 样本内最优模型 |
|---|---|---|---|---|---|---|---|
| arc | 9 | 10 | 60.0% | 66.7% | 22.2% | 100.0% | `open-llm-leaderboard-old/details_4season__final_mode` |
| bbh | 9 | 10 | 67.8% | 77.8% | 55.6% | 100.0% | `huihui-ai__Qwen2.5-72B-Instruct-abliterated-details` |
| gpqa | 9 | 10 | 48.9% | 66.7% | 22.2% | 100.0% | `Qwen__Qwen2-57B-A14B-Instruct-details` |
| gsm8k | 9 | 10 | 86.7% | 100.0% | 88.9% | 100.0% | `open-llm-leaderboard-old/details_NeverSleep__Llama-3` |
| hellaswag | 8 | 10 | 88.8% | 100.0% | 75.0% | 100.0% | `open-llm-leaderboard-old/details_johnsutor__mixture-` |
| ifeval | 8 | 10 | 90.0% | 100.0% | 75.0% | 100.0% | `mistralai__Mistral-Large-Instruct-2411-details` |
| math | 8 | 10 | 58.8% | 75.0% | 62.5% | 87.5% | `sthenno-com__miscii-14b-0218-details` |
| mmlu | 8 | 10 | 78.8% | 87.5% | 62.5% | 100.0% | `open-llm-leaderboard-old/details_ValiantLabs__Llama3` |
| mmlu_pro | 8 | 10 | 55.0% | 62.5% | 37.5% | 87.5% | `MaziyarPanahi__calme-3.2-instruct-78b-details` |
| musr | 8 | 10 | 58.8% | 75.0% | 62.5% | 87.5% | `CultriX__SeQwence-14B-details` |
| truthfulqa | 8 | 10 | 56.9% | 91.4% | 91.4% | 100.0% | `open-llm-leaderboard-old/details_TigerResearch__tige` |
| winogrande | 8 | 10 | 87.5% | 87.5% | 75.0% | 100.0% | `open-llm-leaderboard-old/details_Contamination__cont` |

## LLMRouterBench 分类型明细

| 类型 | 样本 | 池模型数 | Random | Type-Best(in-sample) | Type-Best LOO | Oracle | 样本内最优模型 |
|---|---|---|---|---|---|---|---|
| affective | 15 | 20 | 47.3% | 60.0% | 20.0% | 80.0% | `DeepHermes-3-Llama-3-8B-Preview` |
| code | 15 | 22 | 59.1% | 93.3% | 93.3% | 100.0% | `gpt-4.1` |
| instruction | 14 | 35 | 31.4% | 78.6% | 42.9% | 100.0% | `gemini-2.5-pro` |
| knowledge | 14 | 38 | 57.1% | 92.9% | 85.7% | 100.0% | `intern-s1` |
| logic | 14 | 20 | 60.4% | 100.0% | 100.0% | 100.0% | `MiniCPM4.1-8B` |
| math | 14 | 20 | 63.9% | 85.7% | 78.6% | 100.0% | `MiniCPM4.1-8B` |
| tool | 14 | 12 | 45.8% | 71.4% | 71.4% | 92.9% | `deepseek-v3.1-terminus` |

## 在线 RouterArena 抽样（50 条）

- 样本来源：`RouteWorks/RouterArena` full split（8,400 题）；先过滤为可自动判分选择题（有选项且答案可映射，共 5,946 题），再按 9 领域均衡抽 50 条，seed=42。
- 输出：`D:\data\litellm\routing_bench\samples\routerarena_50.jsonl`（含 prompt、选项、answer_letter、answer_text、domain/category/dataset/difficulty）。
- 领域分布：{'0 Computer science, information, and general works': 6, '1 Philosophy and psychology': 6, '3 Social Science': 6, '4 Language': 6, '5 Science': 6, '6 Technology': 5, '7 Arts & recreation': 5, '8 Literature': 5, '9 History': 5}
- 难度分布：{'medium': 17, 'easy': 31, 'hard': 2}
- 数据集来源（前 12）：{'OpenTDB_Entertainment: Books': 5, 'ArcMMLU': 4, 'SuperGLUE-RC': 4, 'MMLUPro_business': 3, 'MusicTheoryBench': 3, 'MMLUPro_history': 3, 'MMLUPro_computer science': 2, 'Ethics_deontology': 2, 'MMLU_formal_logic': 2, 'MMLUPro_economics': 2, 'SuperGLUE-CausalReasoning': 2, 'GeoBench': 2}

## 口径与限制

- 三个离线基准均为**离线矩阵评测**：使用基准自带逐 prompt/逐模型分数，不调用大模型；`Random` 是均匀随机期望，`Best Single`/`Type-Best` 基于样本内选择，存在小样本乐观偏差，`Type-Best LOO` 为留一缓解。
- **RouterBench**：0-shot pkl 共 36,497 行 × 11 模型；原始 `eval_name` 有百余个子科目，本脚本归并为 9 类（mmlu/hellaswag/gsm8k/arc/winogrande/mbpp/mtbench/rag/chinese），各约 11-12 条；score 含 0/0.25/0.5/0.75/1 部分分；成本列 `|total_cost`。
- **RouterEval**：12 个任务文件各自放在 `hard / m=10 / all_strong` 池（每任务 10 个模型，模型名互不相同），仅用 test split；12 类按 8~9 条均衡共 100 条；无成本信息。
- **LLMRouterBench**：从 27 个数据集中按 7 大类型各取 1 个代表数据集（math500/humaneval/bbh/gpqa/emorynlp/arenahard/tau2），每类 14~15 条共 100 条；模型池 12~38 个不等；记录含 score 与 cost（部分开源模型 cost=0）。
- 在线 RouterArena 抽的是**可自动判分选择题子集**（5,946/8,400），未覆盖开放问答题；因此该 50 条不等同于官方完整 RouterArena 分数。
