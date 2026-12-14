# AI 中转站：用户规模与路由机制调研

调研结论先说：这个行业里**真正把路由算法写进公开文档的只有 OpenRouter 一家**，其余平台所谓"智能路由"，底层基本是开源网关 new\-api 的"优先级分层加权重随机"，属于负载均衡，不是模型选择。用户量最大的两家分别是海外的 OpenRouter（超 800 万用户）和国内的 B\.AI（官方口径接近 300 万）。

本报告的数据来自各家官方页面、行业媒体报道与第三方监测站，用户数多为平台自报口径，第三方监测仅能覆盖网站访问量，两者不可直接换算，引用时需注意。

# 市场格局：三类玩家，三种流量来源

按用户规模和获客方式，当前能形成规模化流量的平台可以分成三类。全球聚合型靠模型覆盖面和透明度获客，国内补贴型靠资本砸钱和名人流量在几个月内冲量，企业级转发型则不做自助零售，靠对公采购和发票吃饭。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=YzBkNDgxNmY5NGU1M2ZmZmU5N2FlNjIxMWFmZWQxZmVfNzY5MDE0ZTRjNjgyMjA1Nzc5ZWIyMWM2YTlhZWM3YTZfSUQ6NzcxOTEzNTgxNjgzNjc0NjE5Ml8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

|平台|背景|规模口径|定位|
|---|---|---|---|
|OpenRouter|美国，2026 年 5 月完成 1\.13 亿美元 B 轮|超 800 万用户；月访问约 1990 万；周处理 25 万亿 token|全球最大聚合平台，不在单价上加价，公开模型调用量榜单|
|B\.AI|孙宇晨团队，2026 年 4 月 9 日上线|5 月 170 万，7 月 200\.7 万，10 月逼近 300 万；日吞吐峰值 1\.51 万亿 token|Web3 结算加补贴冲量，法币支付占比已超 50%|
|硅基流动|国内独立 Token 供应平台，2023 年成立|累计 1000 万注册用户，13000 家企业客户（2026 年 4 月）|国产模型为主，国内站直接结算，属合规 MaaS 而非灰色中转|
|EasyRouter|猎豹移动，2026 年 5 月上线|未公布用户数；接 40 余个模型|主打合规、开票与低折扣（全场 85 折）|
|Kie|海外，多模态为主|12 万以上开发者，覆盖 80 多个国家；月访问约 230 万|视频、图像、音乐、LLM 统一 API，按模型组路由|
|CloseAI|国内最早一批代理，前身 OpenAI Asia|未公布；自称服务数百家企业与数十所高校|官方原样转发，不替换模型不降级，走对公采购，无自助充值|
|DMXAPI|LangChain 中文网团队|未公布；宣称聚合 300 个以上模型（部分页面写 480 个）|全模态，人民币计价，含 Midjourney、Suno 等|
|147 AI|国内企业级网关|未公布；接 40 余个供应商|定价约官方一半，主打低延迟（宣称 300ms 以内）|
|柏拉图 AI|国内老牌中转|未公布；日交易额号称 300 万美元|兼容 Codex、Claude Code、Cursor 等编码工具|
|OhMyGPT|老牌中文用户向平台|未公布；月访问约百万级|GPT、Claude 支持较好，$4 起充，支付方式多|

需要留意数字的可靠性差异。OpenRouter 的融资、token 吞吐和用户数有官方公告与投资方背书；B\.AI 的 milestones 全部由官方账号发布，属于自报；硅基流动的 1000 万是累计注册而非月活。把这几家的数字放在同一张表里比较规模可以，比较活跃度不行。

# OpenRouter：唯一把路由讲清楚的平台

OpenRouter 2026 年 5 月完成 1\.13 亿美元 B 轮，估值 13 亿美元，半年内周处理量从 5 万亿涨到 25 万亿 token。它的路由设计分两层，很多人会把两层混成一件事。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=OWE4ZjlmYWUwZWQxZDUyMzcwYmNmZjQ2MWEyZWE0MGRfYWMyZWNjZDViNGFiZjM1MjViZTE2YWE3MWJiYTY5MjFfSUQ6NzcxOTEzNTgyNzQzMTM0NTE1NF8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

## 第一层：用"钱的流向"选模型

当请求交给 openrouter/auto 时，平台不靠静态跑分选模型，而是按以下顺序决策：

1. 一个轻量分类器把 prompt 归到约 30 类任务，例如 code:debugging、agent:multi\_step\_planning、math、research\_report。分类在请求过程中完成，不保留原文。

2. 查这个任务类型下、过去 7 天社区真实花费份额的排名。开发者把钱花在哪个模型上，路由就往哪边走，社区迁移后几天内就能跟上，不需要重新训练或人工维护榜单。

3. 用 cost\_tier（low / medium / high / xhigh / max）把候选压到某个价格带，不设置时默认按 low 处理。

4. 可用 allowed\_models: \["anthropic/\*"\] 这类通配把范围锁在某个厂商内。

## 第二层：用价格平方反比选供应商

模型选定之后，同一个模型往往有多家供应商在跑，这时才是真正的负载路由：

- **价格加权**：被选中的概率与价格的平方成反比。每百万 token 收 1 美元的供应商，被选中的概率约是收 3 美元的 9 倍。

- **性能阈值只降权不排除**：延迟、吞吐不达标的供应商会被排到后面，但仍可能被用到，保证请求一定有人接；只有 max\_price 是硬性拦截，价格达不到要求就直接不执行。

- **失败自动 fallback**：主供应商超时或限流，平台透明地换一家重试，失败那一次不计 token 费用。

- **会话粘性**：同一会话固定在同一供应商，避免切换导致 prompt cache 重建。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=OTBiMGJjMGM3MjU3ZTAyZTRhYTRjMzVhMjdhN2UxNjdfODRlOTcyMGM2NGRiN2FjZTZmYWYwNjcwMmEyMjhhNDhfSUQ6NzcxOTEzNTg2Nzc1OTU5NDQzM18xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

## Auto Code：给编程 agent 加的策略层

面向编码场景的变体会再往前一步：用一个决策模型对每轮请求打 11 个因子的分，包括任务类型、难度、话题是否切换、是否需要更强推理，再按实测通过率、速度、每解决一个任务的成本加权，并叠加实时价格与缓存状态。

一个值得抄的设计是**优先调 reasoning effort，而不是换模型**。换模型要重建整段 prompt cache，成本比调推理预算高得多。在 beta 期间，约九成的 agent 轮次留在同一个模型上。会话通过显式 session\_id 或消息指纹识别，识别后连供应商也一起粘住。

费用上，路由本身不加价，按被选中模型的标准价计费，平台只在充值环节收手续费（第三方整理为 Standard 约 5\.5%、Business 约 8%，以官网为准）。

# 国内平台：路由其实是 new\-api 的优先级加权重

国内绝大多数中转站，包括很多看起来页面精致的站，后端就是 one\-api 或它的继任者 new\-api。one\-api 2025 年初停止维护，new\-api 现在是事实标准，支持支付集成和多协议互转。所以它们宣传的"智能路由在成本、延迟、稳定性之间实时寻优"，实际代码里是一套很朴素的规则。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MTZhMWIzMDQ2MWY5ZWFmZWVmNDNmYWYyZWVkODg4OTNfNjlmM2UzODAwMTU5NzVlMzVkZjMwZjdhYjc3ODkxOGJfSUQ6NzcxOTEzNTg3Nzk4MTE5NTIwNl8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

## 一个"智能路由"背后的真实规则

- **渠道**是基本单位，等于一个上游 key 加 base\_url、模型列表和分组。同一个「模型 \+ 分组」可以挂很多个渠道。

- **优先级分层**：数字大的层先被打；第 N 次重试落到第 N 层；重试次数超过层数就停在最后一层，不会报"无可用渠道"。

- **同层权重随机**：权重 2:1 就按 2:1 分流；权重写 0 视为相等；平均权重小于 10 时整体放大 100 倍，用来压低随机误差。

- **模型映射**：把客户端请求的模型名映射到上游真实模型名。这是"降智""挂羊头"的唯一技术入口，配置了映射的站，用户从接口层面看不出被换了什么。

- **自动封禁**：失败次数超阈值自动禁用渠道，还要配合全局的「失败时禁用」开关才真正生效。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MDg1YTI0ZTE2NGUzOWNiZjRhNzU4NmZiMGMzYmUxNzBfMDRkODBmN2NiMmM3MjAzZjRmMjk1ZGMxODQ5M2JjOThfSUQ6NzcxOTEzNTkxNDIzMjcxMjE5OF8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

这套机制能解决可用性问题，但完全没有"理解请求内容再选最合适的模型"这一层。少数平台在网关前面加了自己的成本或延迟择优，比如硅基流动的 TokenPlus 主打网关智能路由加团队统一管理，属于在 new\-api 之上做了一层封装，但公开的算法细节仍然有限。

## sub2api：不是路由，是账号拼车

在第三方监测站的标签里，sub2api 出现的频率极高，需要单独说明。它不是一种路由算法，而是把 ChatGPT Plus、Claude Pro 这类**订阅账号的额度转成 API 卖**。用户充的钱买的是别人账号里的额度，平台靠反代和池化调度分配。

这一类站的上游是账号池而不是官方 key，因此三个问题概率最高：账号被封导致突然不可用、高峰期排队降速、Anthropic 原生能力（thinking block、cache\_control 等字段）在转发时被丢掉。判断方法很简单，看它是否支持 Anthropic 原生 /v1/messages 协议并原样返回扩展字段。

# 用户规模是怎么长出来的

2026 年 5 月是这个行业的转折点。孙宇晨、猎豹移动傅盛、与特朗普家族关联的 WLFI 几乎同时入场，打法都是补贴加拉新，把一个原本隐蔽的草根生意推到了台前。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MGRkZGJkNTc2ZjQ4MDE4ZmM3NTUwODlmZmY3MjEwM2RfMzJlZTQxODcwZjYxYjEwZjJiNjcxNGY1ODYwNDQzMTNfSUQ6NzcxOTEzNTkyNDA3NjE1MzgwNF8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

## B\.AI：145 天做到近 300 万

B\.AI 4 月 9 日上线，5 月 7 日宣布注册用户破 170 万，7 月 6 日 200\.75 万，10 月逼近 300 万。官方披露的另一组数据更能说明量级：上线 145 天，日 token 处理量从 2110 万推到 1\.1 万亿，之后峰值刷新到 1\.51 万亿，增速约为 OpenRouter 的 7 倍。同时其 Stripe 等法币支付占比超过 50%，说明用户结构已经从 Web3 圈层扩到普通开发者。

这套增长的代价是补贴。孙宇晨公开表示每天至少补贴 10 万元、100 亿 token。EasyRouter 的打法相似，新用户送 400 积分、全场 85 折、DeepSeek\-V4\-Pro 低至 2\.5 折，官方解释是猎豹作为云厂商认证合作伙伴拿到的渠道折扣。补贴能换来注册数，但换不来留存，这也是这些数字需要打折看的原因。

# 路由层藏着三个风险

2026 年 5 月证券时报的调查把行业问题归成三类，技术上都落在路由和转发这一层，值得在选择前逐条对照。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=NGMwNTY5MmU5ZmMzMmI4ZmI3OWQzMWFkMTc4ZjEwZGVfYWQ5YjY2NjM3OWUzMTY2YjU4Y2U4MDhhNWQ2Zjc3N2VfSUQ6NzcxOTEzNTkzODg2OTUyOTU0Ml8xNzk3MjUxNDk5OjE3OTczMzc4OTlfVjM)

- **模型降智**：通过模型映射把贵模型换成便宜模型，或把推理档位调低。用户看到的模型名不变，输出质量下降。

- **封号与跑路**：上游账号或 key 被封，平台无法继续服务；余额是预付的，跑路时无法追回。

- **数据风险**：请求内容经过第三方，是否落库、是否被转卖，用户无法验证。部分平台会在隐私政策里承认"部分请求通过其他用户共享的 API Key 处理"。

# 怎么选、怎么验

把上面的机制摊开之后，选型其实只取决于一件事：你要的是便宜的 token，还是可预期的质量。

|平台|官网 / Base URL|路由机制|
|---|---|---|
|OpenRouter|[openrouter\.ai](https://openrouter.ai)|两层：社区花费份额选模型 \+ 价格平方反比选供应商；机制完全公开|
|B\.AI|[b\.ai](https://b.ai)|未公开，宣称智能路由与多 Agent 框架|
|硅基流动|[cloud\.siliconflow\.cn](https://cloud.siliconflow.cn)（国际站 cloud\.siliconflow\.com）|TokenPlus 网关做成本、延迟择优，BYOK 支持|
|EasyRouter|[easyrouter\.io](https://easyrouter.io)|未公开，宣称多节点智能路由、自动容灾|
|Kie|[kie\.ai](https://kie.ai)，API 为 api\.kie\.ai|未公开，按视频、图像、音频、LLM 模型组路由|
|DMXAPI|[dmxapi\.com](https://dmxapi.com) / [dmxapi\.cn](https://dmxapi.cn)|未公开|
|147 AI|[147ai\.com](https://147ai.com)，Base 为 /v1|未公开，宣称成本、延迟、稳定性之间实时寻优|
|CloseAI|[www\.closeai\-asia\.com](https://www.closeai-asia.com)|不做路由，官方原样转发，最低 1\.1 倍率|
|柏拉图 AI|[api\.bltcy\.ai](https://api.bltcy.ai)|未公开|
|OhMyGPT|[www\.ohmygpt\.com](https://www.ohmygpt.com)，API 为 api\.ohmygpt\.com|半公开，支持 provider 对象、模型名前缀固定供应商|

要验证一家站有没有在路由层动手脚，不用信任何榜单，三个动作够了：

1. 指定 model 发请求，把返回的 model 字段和 usage 计费结构对一遍，确认是不是真那个模型。

2. 打一个只有官方模型才有的特性，比如 Claude 的 extended thinking 或 Anthropic 原生 /v1/messages。被静默降级、字段缺失或直接报错的，就是转发层做了手脚。

3. 同一 prompt 连打 20 次，看输出风格是否漂移。漂移说明背后挂了多个不同上游，权重随机会在结果上留下痕迹。

在此基础上按用途分：要透明和稳定，走 OpenRouter，代价是外币卡和网络；要国内开票和合规，走硅基流动、火山方舟、阿里百炼这类厂商 MaaS，或 CloseAI 这类官方转发型；只想低成本试模型，挑两三家各充最小额度跑一周对比，**单次充值不要超过一个月用量**，这是这个行业最实用的一条纪律。
