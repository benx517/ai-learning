# LiteLLM 真实上游质量评测

- 时间：2026-12-24 22:32:53
- 网关：http://127.0.0.1:4000
- 样本：数据集 `gsm8k,mmlu_pro,cmmlu,ceval`，每集 10 条，模型组 `glm-free,sf-free,ms-free`
- 参数：max_tokens=1024、timeout=180s、并发=4、temperature=0、seed=42
- 判分：GSM8K 数值精确匹配；MMLU-Pro/C-MMLU/C-Eval 选项字母匹配（IFEval/HumanEval 未计分）

## 总览（计分数据集合计）

| 模型组 | 样本 | 正确 | 原始准确率 | 有效作答 | 有效准确率 | 空答 | HTTP错误/超时 | 发生回退 |
|---|---|---|---|---|---|---|---|---|
| glm-free | 40 | 33 | 82.5% | 33/35 | 94.3% | 4 | 1（超时 1） | 13 |
| sf-free | 40 | 35 | 87.5% | 35/38 | 92.1% | 0 | 2（超时 2） | 0 |
| ms-free | 40 | 33 | 82.5% | 33/38 | 86.8% | 2 | 0（超时 0） | 0 |

## 分数据集准确率

| 模型组 | 数据集 | 样本 | 正确 | 准确率 | 空答 | 平均延迟 ms | P95 ms | 实际服务模型分布 |
|---|---|---|---|---|---|---|---|---|
| glm-free | gsm8k | 10 | 10 | 100.0% | 0 | 20101 | 27510 | Qwen3-8B×3, glm-4.5-flash×5, GLM-Z1-9B-0414×1, glm-4.7-flash×1 |
| glm-free | mmlu_pro | 10 | 9 | 90.0% | 0 | 25720 | 41910 | Qwen2.5-7B-Instruct×2, GLM-Z1-9B-0414×1, glm-4.5-flash×6, glm-4.7-flash×1 |
| glm-free | cmmlu | 10 | 7 | 70.0% | 2 | 34087 | 45154 | glm-4.5-flash×7, glm-4.7-flash×2, DeepSeek-R1-0528-Qwen3-8B×1 |
| glm-free | ceval | 10 | 7 | 70.0% | 2 | 32933 | 68084 | GLM-Z1-9B-0414×1, glm-4.7-flash×1, Qwen2.5-7B-Instruct×4, (超时/失败)×1, glm-4.5-flash×3 |
| sf-free | gsm8k | 10 | 9 | 90.0% | 0 | 41918 | 116768 | DeepSeek-R1-0528-Qwen3-8B×2, Qwen3-8B×1, Qwen2.5-7B-Instruct×4, GLM-4-9B-0414×2, (超时/失败)×1 |
| sf-free | mmlu_pro | 10 | 8 | 80.0% | 0 | 5479 | 15755 | GLM-Z1-9B-0414×1, GLM-4-9B-0414×5, Qwen3-8B×1, Qwen2.5-7B-Instruct×2, DeepSeek-R1-0528-Qwen3-8B×1 |
| sf-free | cmmlu | 10 | 9 | 90.0% | 0 | 22244 | 32503 | Qwen2.5-7B-Instruct×2, GLM-Z1-9B-0414×2, DeepSeek-R1-0528-Qwen3-8B×5, Qwen3-8B×1 |
| sf-free | ceval | 10 | 9 | 90.0% | 0 | 41438 | 114484 | GLM-Z1-9B-0414×2, DeepSeek-R1-0528-Qwen3-8B×3, Qwen3-8B×1, GLM-4-9B-0414×3, (超时/失败)×1 |
| ms-free | gsm8k | 10 | 10 | 100.0% | 0 | 12258 | 29884 | Mistral-Large-Instruct-2407×4, DeepSeek-V4.1-Flash-1017×4, Qwen3.8-Flash-Next×2 |
| ms-free | mmlu_pro | 10 | 8 | 80.0% | 0 | 2837 | 5106 | DeepSeek-V4.1-Flash-1017×3, Mistral-Large-Instruct-2407×5, Qwen3.8-Flash-Next×2 |
| ms-free | cmmlu | 10 | 7 | 70.0% | 1 | 3032 | 7088 | DeepSeek-V4.1-Flash-1017×3, Mistral-Large-Instruct-2407×4, Qwen3.8-Flash-Next×3 |
| ms-free | ceval | 10 | 8 | 80.0% | 1 | 3613 | 7468 | Mistral-Large-Instruct-2407×1, Qwen3.8-Flash-Next×4, DeepSeek-V4.1-Flash-1017×5 |

## 按实际服务模型统计（跨组汇总）

| 服务模型 | 样本 | 正确 | 准确率 | 平均延迟 ms |
|---|---|---|---|---|
| openai/glm-4.5-flash | 21 | 16 | 76.2% | 18727 |
| openai/deepseek-ai/DeepSeek-V4.1-Flash-1017 | 15 | 13 | 86.7% | 2780 |
| openai/Qwen/Qwen2.5-7B-Instruct | 14 | 13 | 92.9% | 10473 |
| openai/mistralai/Mistral-Large-Instruct-2407 | 14 | 10 | 71.4% | 9249 |
| openai/deepseek-ai/DeepSeek-R1-0528-Qwen3-8B | 12 | 12 | 100.0% | 58454 |
| openai/Qwen/Qwen3.8-Flash-Next | 11 | 10 | 90.9% | 4201 |
| openai/THUDM/GLM-4-9B-0414 | 10 | 8 | 80.0% | 862 |
| openai/THUDM/GLM-Z1-9B-0414 | 8 | 8 | 100.0% | 13756 |
| openai/Qwen/Qwen3-8B | 7 | 7 | 100.0% | 21176 |
| openai/glm-4.7-flash | 5 | 4 | 80.0% | 38188 |

## 失败与判错样例（每种组最多 8 条）

### glm-free（7 条）

- `mmlu_pro-0068` 提取='E' 参考='G'；模型=openai/glm-4.5-flash；回答片段：'E. Bureaucracy.'
- `cmmlu-0003` 提取='' 参考='C'；模型=openai/glm-4.5-flash；回答片段：'\nThe problem states that \\( S(x) = 1 - \\frac{x}{100} \\) for \\( 0 \\leq x \\leq 100 \\), and I need to find \\( f_{30} \\). The options are 0.8, 0.7, 0.5, and 0.6. It'
- `cmmlu-0025` 提取='B' 参考='C'；模型=openai/glm-4.5-flash；回答片段：'B. 法定最高刑以下'
- `cmmlu-0089` 提取='' 参考='A'；模型=openai/glm-4.5-flash；回答片段：'\nThe question is asking about the forms of information expression. It lists language and symbols as two forms, and asks for the third form from the given option'
- `ceval-0035` 提取='' 参考='A'；模型=openai/glm-4.7-flash；回答片段：'1. **分析用户请求：** 用户正在询问一道关于急性心肌梗死（AMI）患者溶栓治疗禁忌证的选择题。我需要从给定的选项中找出*不是*禁忌证的一项。\n\n2. **分析选项：**\n    *   **A. 发病6小时，心电图ST段抬高＞0.2mY（发病6小时，心电图ST段抬高＞0.2mY）：** ST段抬高型心肌梗死（ST'
- `ceval-0020` HTTP 0 timed out；模型=；回答片段：''
- `ceval-0043` 提取='' 参考='B'；模型=openai/glm-4.5-flash；回答片段："\nI need to determine which species has the most unpaired electrons among the given options. Let's analyze each one step by step.\n\nFirst, recall that unpaired el"

### sf-free（5 条）

- `gsm8k-0086` HTTP 0 timed out；模型=；回答片段：''
- `mmlu_pro-0003` 提取='C' 参考='I'；模型=openai/THUDM/GLM-4-9B-0414；回答片段：'\nC. 2 - e^-2'
- `mmlu_pro-0068` 提取='E' 参考='G'；模型=openai/THUDM/GLM-4-9B-0414；回答片段：'\nE'
- `cmmlu-0003` 提取='B' 参考='C'；模型=openai/Qwen/Qwen2.5-7B-Instruct；回答片段：'题目中的 $f_{30}$ 实际上是指 $S(30)$，根据给定的函数 $S(x)=1-\\frac{x}{100}$，代入 $x=30$ 得：\n\n\\[S(30) = 1 - \\frac{30}{100} = 1 - 0.3 = 0.7\\]\n\n所以正确答案是 B. 0.7。'
- `ceval-0043` HTTP 0 timed out；模型=；回答片段：''

### ms-free（7 条）

- `mmlu_pro-0003` 提取='C' 参考='I'；模型=openai/mistralai/Mistral-Large-Instruct-2407；回答片段：' The correct answer is **C. 2 - e^-2**.'
- `mmlu_pro-0027` 提取='A' 参考='E'；模型=openai/mistralai/Mistral-Large-Instruct-2407；回答片段：' A. H₂SO₃ is considered an acid anhydride.\n\nFinal answer: A.'
- `cmmlu-0003` 提取='' 参考='C'；模型=openai/deepseek-ai/DeepSeek-V4.1-Flash-1017；回答片段：'We need answer Chinese. Need infer notation. Given S(x)=1 - x/100 for 0<=x<=100, then f_30 = ? Need understand actuarial? S(x) survival? f_30 maybe density at 3'
- `cmmlu-0025` 提取='D' 参考='C'；模型=openai/mistralai/Mistral-Large-Instruct-2407；回答片段：' D'
- `cmmlu-0089` 提取='D' 参考='A'；模型=openai/Qwen/Qwen3.8-Flash-Next；回答片段：'Final answer: D.'
- `ceval-0075` 提取='D' 参考='C'；模型=openai/mistralai/Mistral-Large-Instruct-2407；回答片段：' D'
- `ceval-0043` 提取='' 参考='B'；模型=openai/deepseek-ai/DeepSeek-V4.1-Flash-1017；回答片段：'We need answer Chinese. Need determine unpaired electrons. Need careful. Options:\nA Mo(CO)6. Mo oxidation state 0. Mo atomic config [Kr]4d5 5s1? For Mo(0): [Kr]'

## 口径说明

- 每个请求通过生产 LiteLLM 网关按模型组路由（simple-shuffle），因此同组内会分布到多个底层模型；回退时 `served_group` 可能不同。
- 准确率是小样本抽检（每数据集 10 条左右），仅用于粗看质量量级，不等同于官方完整 benchmark 分数。
- `glm-free` 内推理模型输出 reasoning 会消耗 completion token；出现空答时主要因 max_tokens 不足。
- IFEval / HumanEval 因需规则引擎与代码执行器判分，本次只收集不计分。
