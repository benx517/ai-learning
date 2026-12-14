# AI 中转站：用户规模与路由机制调研

调研结论先说：这个行业里**真正把路由算法写进公开文档的只有 OpenRouter 一家**，其余平台所谓"智能路由"，底层基本是开源网关 new\-api 的"优先级分层加权重随机"，属于负载均衡，不是模型选择。用户量最大的两家分别是海外的 OpenRouter（超 800 万用户）和国内的 B\.AI（官方口径接近 300 万）。

本报告的数据来自各家官方页面、行业媒体报道与第三方监测站，用户数多为平台自报口径，第三方监测仅能覆盖网站访问量，两者不可直接换算，引用时需注意。

# 市场格局：三类玩家，三种流量来源

按用户规模和获客方式，当前能形成规模化流量的平台可以分成三类。全球聚合型靠模型覆盖面和透明度获客，国内补贴型靠资本砸钱和名人流量在几个月内冲量，企业级转发型则不做自助零售，靠对公采购和发票吃饭。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=NTliODJhNThkMTI3NTA4N2I2NmFhMGFmM2M0MTFlYjVfYzk0ODk0MTIzYzM0ZDhjMzYwOTQxNDU0NjRiOGFlYTNfSUQ6NzcxOTEzNTgxNjgzNjc0NjE5Ml8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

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

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MzQ2OTA2ZmQ4MzhiMTgzZWI2YzcwZGFiZTgzMzMxYzBfMGY0Nzk0Yzc3MzI0MzY5NmM0NTI2MDBkYTAxZTEwYTdfSUQ6NzcxOTEzNTgyNzQzMTM0NTE1NF8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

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

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MGZlNTAzOTIwYjA5ZTI0N2ZjYzExOWM1ZjQzODA2OGZfYjAyYTAwYmVlYzQ0NzMzYzkwMmMxYjJkYzA4NDU1OTdfSUQ6NzcxOTEzNTg2Nzc1OTU5NDQzM18xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

## Auto Code：给编程 agent 加的策略层

面向编码场景的变体会再往前一步：用一个决策模型对每轮请求打 11 个因子的分，包括任务类型、难度、话题是否切换、是否需要更强推理，再按实测通过率、速度、每解决一个任务的成本加权，并叠加实时价格与缓存状态。

一个值得抄的设计是**优先调 reasoning effort，而不是换模型**。换模型要重建整段 prompt cache，成本比调推理预算高得多。在 beta 期间，约九成的 agent 轮次留在同一个模型上。会话通过显式 session\_id 或消息指纹识别，识别后连供应商也一起粘住。

费用上，路由本身不加价，按被选中模型的标准价计费，平台只在充值环节收手续费（第三方整理为 Standard 约 5\.5%、Business 约 8%，以官网为准）。

# 国内平台：路由其实是 new\-api 的优先级加权重

国内绝大多数中转站，包括很多看起来页面精致的站，后端就是 one\-api 或它的继任者 new\-api。one\-api 2025 年初停止维护，new\-api 现在是事实标准，支持支付集成和多协议互转。所以它们宣传的"智能路由在成本、延迟、稳定性之间实时寻优"，实际代码里是一套很朴素的规则。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=M2E0NjFkMTUyYWY2ZGU1MzZjYjkwYTAyMGJhZDM0MDlfMGE5ZDFmMDg0Yzg1ODc0OTAwYjU5NDI4ZjUwMzExMWZfSUQ6NzcxOTEzNTg3Nzk4MTE5NTIwNl8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

## 一个"智能路由"背后的真实规则

- **渠道**是基本单位，等于一个上游 key 加 base\_url、模型列表和分组。同一个「模型 \+ 分组」可以挂很多个渠道。

- **优先级分层**：数字大的层先被打；第 N 次重试落到第 N 层；重试次数超过层数就停在最后一层，不会报"无可用渠道"。

- **同层权重随机**：权重 2:1 就按 2:1 分流；权重写 0 视为相等；平均权重小于 10 时整体放大 100 倍，用来压低随机误差。

- **模型映射**：把客户端请求的模型名映射到上游真实模型名。这是"降智""挂羊头"的唯一技术入口，配置了映射的站，用户从接口层面看不出被换了什么。

- **自动封禁**：失败次数超阈值自动禁用渠道，还要配合全局的「失败时禁用」开关才真正生效。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=OWI0NjVhM2QyYWNkZGViMzIwY2M5YzNlZWJiNmQxNjhfZmJlZWM3NDRiMGIwNDkyYWIxMmRiOGI0ZmRiYTc1YTFfSUQ6NzcxOTEzNTkxNDIzMjcxMjE5OF8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

这套机制能解决可用性问题，但完全没有"理解请求内容再选最合适的模型"这一层。少数平台在网关前面加了自己的成本或延迟择优，比如硅基流动的 TokenPlus 主打网关智能路由加团队统一管理，属于在 new\-api 之上做了一层封装，但公开的算法细节仍然有限。

## sub2api：不是路由，是账号拼车

在第三方监测站的标签里，sub2api 出现的频率极高，需要单独说明。它不是一种路由算法，而是把 ChatGPT Plus、Claude Pro 这类**订阅账号的额度转成 API 卖**。用户充的钱买的是别人账号里的额度，平台靠反代和池化调度分配。

这一类站的上游是账号池而不是官方 key，因此三个问题概率最高：账号被封导致突然不可用、高峰期排队降速、Anthropic 原生能力（thinking block、cache\_control 等字段）在转发时被丢掉。判断方法很简单，看它是否支持 Anthropic 原生 /v1/messages 协议并原样返回扩展字段。

# 开源项目拆解：new\-api 与 LiteLLM 的架构、路由与降本

GitHub 上被拿来搭中转站的两个主力项目定位并不相同。new\-api（仓库 QuantumNous/new\-api）是一套**面向最终用户的分销与计费系统**，自带注册、充值、令牌、倍率、日志，开箱就是一个可以对外卖 token 的站。LiteLLM 是一套**面向企业的模型网关**，核心价值在多供应商路由、预算治理与成本归因，个人用户注册充值不是它的重点。

这个差别决定了它们的路由算法和降本手段走向两个方向：new\-api 的"降本"体现在定价倍率，LiteLLM 的"降本"体现在流量调度。

## new\-api：Go 单体，渠道表驱动

技术栈是 Go 加 Gin 和 GORM。主库可选 SQLite、MySQL 5\.7 以上或 PostgreSQL 9\.6 以上，不配置 SQL\_DSN 时默认落在 data/one\-api\.db 的 SQLite 上，只适合本地开发和测试。日志表可以拆到独立库，支持 ClickHouse，这一点在量大时很关键，否则日志会把主库拖死。Redis 是可选项，但多节点部署必须共享 Redis，否则各节点的限流和缓存各算各的。官方 Compose 一把起 New API 加 PostgreSQL 加 Redis，部署门槛很低。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MDdhYTM0NDZiMjczMTFjM2M0YTBlNzFhNDNjYWFjNjdfMWI3YWRkZjQxZmZmNzI0NGQ2NjNkYTFhNjhjZjQ3MDdfSUQ6NzcxOTE1NTQ0ODMwMTA3OTgxNl8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

请求进来后的处理链路是固定的五步：鉴权（令牌与分组）→ 选渠道（优先级分层加同层权重随机）→ 协议转换（把 Claude Messages、Gemini 等格式转成统一格式，或反过来）→ 转发 → 计费扣配额。选渠道这一步是**无状态**的，只读数据库里的渠道表，不依赖调度器，所以加机器就能扛量；代价是无法做基于实时延迟的智能择优，只能靠优先级人工分层和失败重试兜底。

## new\-api 的成本控制：倍率就是定价权

它的计费核心是三层倍率。配额点数是内部单位，1 美元等于 500000 配额点。按量计费时：

$\text{配额消耗} = (\text{输入 token} + \text{输出 token} \times \text{补全倍率}) \times \text{模型倍率} \times \text{分组倍率}$

按次计费时直接是模型固定价格乘分组倍率再乘配额单位。音频模型另有一套，把音频输入输出按单独的音频倍率和音频补全倍率计算。

三个参数各有用处：模型倍率决定不同模型的相对价格，补全倍率抬高输出 token 的单价，分组倍率用来给不同用户群做差价，比如 internal\-test 设 0\.5、enterprise\-client 设 0\.8、trial 设 2\.0。最终用户的实际倍率是模型倍率乘分组倍率。系统还支持给缓存输入、缓存写入、图片输入单独定价，命中缓存的那部分按缓存价格计费，这是较新版本才补齐的能力。

计费流程是预扣加后消费：请求前按预估 token 预扣配额，返回后按实际用量结算；钱包余额超过阈值的用户可跳过预扣，按实际用量结算。

这套设计解释了国内中转站为什么能报出官方价 5 折甚至更低：**倍率是平台自己填的，与上游真实采购成本可以完全脱钩**。它既是成本核算工具，也是定价工具，还是一个站最不透明的部分。看一个站是否老实，比价格更有效的办法是对比它同一模型在不同分组的倍率是否一致。

## LiteLLM：Python 内核，SDK 与 Proxy 同源

LiteLLM 用 Python 实现，同一个内核既可以作为库在代码里调用，也可以起成 OpenAI 兼容的 Proxy 服务，默认监听 4000 端口。配置集中在 config\.yaml 的四个段落：model\_list 声明模型与部署，router\_settings 放路由策略与 Redis，litellm\_settings 放全局行为如 drop\_params，general\_settings 放 master\_key 等服务级设置。配置文件可以挂载，也可以从 S3 或 GCS 读，适合容器化部署。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=Njk3MTY5ZjA0YWM0MGFiMmYwN2E4ZjhkYzlkMTBmMDFfZmZkZTViZDYxYWE5ZjFkYzc3NDk3YmFkZjYzNzMwZGVfSUQ6NzcxOTE1NTQ1NTMwMjA0NDkyOV8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

和 new\-api 最关键的结构差异是 model\_group 这一层抽象。同一个 model\_name 下可以挂多个 deployment，每个 deployment 是不同的供应商、不同的 key、不同的区域。路由策略只在**同一个 model\_group 内部**做选择，跨模型的选择要靠 fallback 链或者调用方自己指定。这一点很多人会用错，以为设了 cost\-based\-routing 就会自动从 Opus 降级到 Haiku，实际不会。

## 路由算法：六种策略，过滤器先行

|策略|选择依据|代价与适用|
|---|---|---|
|simple\-shuffle（默认）|按权重随机。权重来源优先级为：请求级权重、部署的 weight、rpm、tpm，都没有则均匀|无状态、开销最小，官方推荐生产使用；不优化延迟和成本|
|least\-busy|在途请求数最少的部署|高并发场景防单点过载，需维护计数器|
|usage\-based\-routing\-v2|当前分钟 tpm 用量最低且不超过自身 tpm 与 rpm 的部署|严格贴合限流；官方明确提示 v1 版和这类策略要读 Redis，会明显增加延迟|
|latency\-based\-routing|最近延迟最低的部署，流式请求取首 token 时间，带缓冲阈值|延迟敏感场景；需要预热样本，冷启动阶段不准|
|cost\-based\-routing|在限额内最便宜的部署，读模型成本表和实时用量|成本优先；异步实现，未收录的模型拿不到成本数据|
|lar1|按调用方在请求元数据里给出的置信度档位选择|需要调用方自己判断难度，适合有评测链路的团队|

执行顺序值得记牢：**过滤器先于策略**。处于 cooldown 的部署、失败次数超过 allowed\_fails 的部署、以及不满足 context\_window\_fallback 条件的部署，会先被剔出候选，策略只在剩下的候选里挑。所以调优路由之前，先把 cooldown\_time、allowed\_fails、retry\_policy 配好，否则策略面对的候选集本身就不稳定。

另外两条实用设置：部署的 order 值越小优先级越高，同 order 的才交给策略挑；simple\-shuffle 支持请求级权重，形如「model\_group 到 deployment\_id 到 weight」的映射，可以给某个团队单独倾斜流量，不用为每个团队起一套路由。

## 成本控制：四个抓手

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=NjQ3Mzc4ODIxZjVjNzAyNDQxMjE0NTBiOTk0NjYyYmJfN2IzYjkwMDQzYjVmMjU2Yzk0MDJjYjBiOWQyM2Q1ZmFfSUQ6NzcxOTE1NTQ2NzIxMzE3OTkyOV8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

1. **路由择优**：cost\-based\-routing 在同组内挑最便宜的部署；也可以把便宜模型和贵模型放进同一个组，按 order 或权重分流，把大部分流量压在便宜档位上。

2. **降级链**：这比路由更有效。default\_fallbacks 处理模型组配置错误，content\_policy\_fallbacks 处理内容策略报错，context\_window\_fallbacks 处理上下文超限，budget\_fallbacks 处理预算耗尽。最后一类最实用：给 claude\-opus 设 20 美元、sonnet 设 10 美元、haiku 设 5 美元的日预算，贵模型花完自动落到便宜的，而不是在开发者终端报一个 400。

3. **缓存**：exact cache 走 Redis 精确匹配；semantic cache 把 prompt 向量化，余弦相似度超过阈值的直接返回历史结果，后端支持 Qdrant、Valkey、Redis。官方文档对语义缓存有一条明确警告：它只适合单轮 prompt，多轮或 agent 流量会重放陈旧响应，建议给 agent 用的 key 统一加 no\-cache 元数据关掉。Prompt caching 另有一套门槛，低于供应商最小 token 数会静默跳过，比如 OpenAI 1024、Claude Haiku 4\.5 与 Opus 4\.5 是 4096，必须查响应里的 cache\_creation\_input\_tokens 才能确认真的命中。

4. **预算与成本口径**：每个 virtual key 可设 max\_budget、rpm\_limit、tpm\_limit，还能按模型设 model\_max\_budget 和对应时间窗；超限即拒，避免失控任务或泄露的 key 悄悄烧钱。cost\_discount\_config 和 cost\_margin\_config 用来按供应商调整成本口径（比如 Vertex 打折 5%、OpenAI 加 5% 毛利），支出可导出到 Prometheus、Datadog 做分账。

官方给的效果口径是：某公司改用 LiteLLM 路由后，编码类高级任务的成本下降最多 56%。这是厂商自述数据，没有第三方复现，参考它的量级可以，不要当成承诺。

## 两者怎么选

|维度|new\-api|LiteLLM|
|---|---|---|
|核心定位|可对外售卖的 token 分销系统|企业内部统一入口与成本治理网关|
|路由能力|优先级分层 \+ 权重随机 \+ 失败重试|六种策略，可按 model\_group 或团队分别配置|
|成本工具|三层倍率定价、缓存单独定价、预扣后结算|成本表、预算硬限、降级链、语义缓存、成本口径调整|
|运维成本|低，Go 单体加 Compose 即可，无 Redis 也能跑|中，Python 服务，生产环境基本都要配 Redis|
|适合谁|要开站、要给多用户分账充值的人|要把多家模型统一收口、按团队算账的公司|

两者可以叠加用。常见组合是 LiteLLM 作为内部网关做路由和预算，new\-api 作为对外分销层收在它前面或后面；new\-api 的渠道类型里本来就支持把另一个 new\-api 或 OpenAI 兼容网关当上游，因此把 LiteLLM 挂成渠道在技术上没有障碍。真正需要注意的是两边都做了一层倍率或成本口径，对账时要明确哪一层是真实采购价，否则成本归因会失真。

# 用户规模是怎么长出来的

2026 年 5 月是这个行业的转折点。孙宇晨、猎豹移动傅盛、与特朗普家族关联的 WLFI 几乎同时入场，打法都是补贴加拉新，把一个原本隐蔽的草根生意推到了台前。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=MGFhNGZjNzk2YzkzNTU0ZWUxMzM5MGFkMDUxNTk1Y2VfZGRiYTZhNjVlMmNmM2MxYmZhOGNhNjNmZjIzMDc3ODNfSUQ6NzcxOTEzNTkyNDA3NjE1MzgwNF8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

## B\.AI：145 天做到近 300 万

B\.AI 4 月 9 日上线，5 月 7 日宣布注册用户破 170 万，7 月 6 日 200\.75 万，10 月逼近 300 万。官方披露的另一组数据更能说明量级：上线 145 天，日 token 处理量从 2110 万推到 1\.1 万亿，之后峰值刷新到 1\.51 万亿，增速约为 OpenRouter 的 7 倍。同时其 Stripe 等法币支付占比超过 50%，说明用户结构已经从 Web3 圈层扩到普通开发者。

这套增长的代价是补贴。孙宇晨公开表示每天至少补贴 10 万元、100 亿 token。EasyRouter 的打法相似，新用户送 400 积分、全场 85 折、DeepSeek\-V4\-Pro 低至 2\.5 折，官方解释是猎豹作为云厂商认证合作伙伴拿到的渠道折扣。补贴能换来注册数，但换不来留存，这也是这些数字需要打折看的原因。

# 路由层藏着三个风险

2026 年 5 月证券时报的调查把行业问题归成三类，技术上都落在路由和转发这一层，值得在选择前逐条对照。

![Image](https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/authcode/?code=ZGE2MWI1ODg5MmI1NmZjMjYzNjgwZGE2MzViNmJkZTRfMDhkN2RlODExYjQxNmY0MDUyYTI4NjgxOWQyMTA5YTNfSUQ6NzcxOTEzNTkzODg2OTUyOTU0Ml8xNzk3MjU2NDAxOjE3OTczNDI4MDFfVjM)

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

> （注：部分内容由豆包工作 AI 生成）
