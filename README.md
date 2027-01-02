# AmberGlow · 朝霞、晚霞与火烧云预测 Agent

**AmberGlow 面向风光摄影，预测日出日落前后的霞光表现。** 系统分别基于 GFS 和 ECMWF IFS 计算火烧云指数，通过地图和逐时云图展示不同地点、时段的云况。拍摄助手结合当前预报、摄影资料与相机手册，提供选址、器材和拍摄建议。

[系统架构](docs/architecture.md) · [Agent 技术方案](#agent-技术方案) · [RAG](#rag-检索增强生成) · [数据来源](#数据来源) · [快速启动](#快速启动) · [部署](#容器部署) · [界面预览](#界面预览)

## 技术栈

| 模块 | 技术选型 | 核心功能 |
| --- | --- | --- |
| [Web 前端](#气象预报与拍摄时段) | Vue 3、TypeScript、Vite、Pinia | 管理地点、场次和模式，同步预报、地图与对话状态 |
| [地图与云图](#火烧云地图与逐时云图) | Leaflet、Canvas、D3 Contour、SunCalc | 绘制指数色带、等值线和太阳方位线，展示逐时云量 |
| [数据交互](#流式回答与页面联动) | Axios、SSE、Fetch Event Source、Zod | 接收流式事件，按数据类型渲染卡片并校验页面操作 |
| [后端服务](#异步预报与数据存储) | Python 3.13、FastAPI、Uvicorn、Pydantic | 提供预报、地图和问答接口，校验请求与响应 |
| [气象计算](#火烧云指数算法) | asyncio、HTTPX、Astral | 并发获取预报，计算太阳位置、拍摄时段与火烧云指数 |
| [数据库](#异步预报与数据存储) | **PostgreSQL**、SQLAlchemy 2、Psycopg 3、Alembic | 存储预报快照、知识库、对话记忆与每日模型费用。本地预报可用 SQLite |
| [模型接入](#langchain-模型接入与结构化输出) | **LangChain**、DeepSeek、Function Calling、JSON Schema | 绑定工具、校验参数、提取结构化记忆 |
| [Agent 工作流](#langgraph-编排与工具调用) | **LangGraph**、StateGraph、ToolNode | 编排检索与工具调用，控制执行顺序和停止条件 |
| [RAG 知识库](#rag-检索增强生成) | FastEmbed、BGE、pgvector、BM25、RRF | 混合检索摄影资料，定位引用出处 |
| [对话记忆](#上下文与长短期记忆) | LangGraph Checkpointer、Store、PostgreSQL | 隔离场次上下文，跨场次保留器材和拍摄偏好 |
| [运行与评估](#评估与性能) | Agent Harness、结构化日志、回归测试 | 核对天气读数，评估检索质量、延迟和成本 |
| [自动化测试](#本地检查) | pytest、Vitest、Playwright、GitHub Actions | 验证算法、API、页面交互与端到端流程 |
| [部署](#容器部署) | Docker Compose、PostgreSQL 17、Nginx | 编排应用与数据库，提供健康检查和可选的 HTTPS 入口 |

[前端依赖](apps/web/package.json) · [后端依赖](server/requirements.in) · [Python 依赖版本](server/requirements.txt)

## 气象预报与拍摄时段

首页展示所选地点今明两天的朝霞、晚霞预报，已结束的场次自动隐藏。两套模式各自提供逐时云量和风速，共用能见度、雾和降水预报。所有时间均为北京时间。

- **拍摄建议**依据云况和近地天气生成。[预报卡片](apps/web/src/components/forecast/ForecastCard.vue)展示火烧云指数、气溶胶光学厚度（AOD）和能见度。即使指数较高，强降水仍会触发「不宜出发」提示。
- **光线时段**由太阳高度决定。Astral 计算日出日落时刻和太阳方位，[天文模块](server/app/domain/astronomy.py)划分蓝调与金色时刻。朝霞参考时段为太阳高度从 −6° 升至 +2° 的区间，晚霞则相反。

### 火烧云指数算法

[评分函数](server/app/domain/forecast.py)对两套模式独立计算。**0～100 分表示云层显色潜力，不能解读为出现概率。**

1. **可见云量与持续性**　以最接近日出或日落的整点为中心，取连续 5 个整点的分层云量。将云量归一化到 0～1，按 `max(中云, 高云) × (1 − 低云)` 估算可见云量。对拍摄时段插值积分，用相邻时次抑制短时峰值。
2. **光路遮挡**　沿太阳方位在约 60 km 和 150 km 处采样，按 55% 和 45% 加权估算遮挡。另算远处云带的显色潜力，取本地与远景得分中的较高值。
3. **空气通透度**　取 AOD、能见度、雾和降水概率中限制最强的一项，避免重复扣分。必要云量缺测时不评分，辅助数据不全时标记「暂估」。

采样距离、权重和分档采用经验值，尚未用独立实拍样本校准。[完整公式与分档](docs/architecture.md#火烧云指数算法) · [算法测试](server/tests/test_vividness.py)

### 异步预报与数据存储

[预报服务](server/app/services/forecast.py)收到 `GET /api/forecast/{city}` 后，让同一进程内查询相同地点的并发请求共享一个 asyncio 任务，避免上游故障时依次重复请求。HTTPX 并行获取云量与近地天气，[缓存策略](server/app/services/forecast_cache.py)独立判断各来源的时效。新云量至少覆盖一个未结束的场次。近地天气与空气质量逐场、逐字段更新，缺测时保留仍有效的读数，后续按需补查。FastAPI 通过 SSE 推送计算进度和经 Pydantic 校验的预报快照。

- **快照存储**　SQLAlchemy 通过 Psycopg 异步访问 PostgreSQL。每次更新向 [`forecast_snapshots`](server/app/db/models.py) 追加今明两天四场预报的基础数据，读取时再计算指数和拍摄建议。通过 `(city, fetched_at)` 联合索引查询最新版本。[Alembic](server/migrations/) 管理表结构迁移。
- **状态同步**　[Pinia](apps/web/src/stores/forecastStore.ts) 管理地点、场次和模式。两套结果随同一快照返回，切换模式无需重新获取主预报。地图和 Agent 按 `snapshot_id` 引用指定版本。助手按场次核对数据来源，部分更新时能区分新读数、沿用值和缺测，并给出沿用值的原取数时间。

## 火烧云地图与逐时云图

- **区域采样**　地图进入视口后，前端调用 [`GET /api/maps/{snapshot_id}`](server/app/api/routes/maps.py)，用 `preview=true` 加载 7 × 7 个基础格点。如果命中完整区域缓存，直接显示。仅收到预览图时，停留 1 秒后再请求完整图层，补充空气质量、太阳方向云量及最多 40 个[独立地点预报](server/app/infrastructure/atlas.py)。
- **空间插值**　[地图选点](apps/web/src/utils/map/regionGrid.ts)与 [Agent 周边估值](server/app/services/region.py)均先对原始值做双线性插值，再换算展示分。以原始值 0 和 1 为例，忽略地点校正时，中点值 0.5 对应 55 分，直接平均两端展示分会低估 15 分。
- **渲染与选点**　Leaflet 管理视野，[Canvas 与 D3 Contour](apps/web/src/utils/map/mapRenderer.ts)共用采样结果绘制色带和等值线。平移、缩放时复用气象图层，点选机位后由 SunCalc 重算太阳方位。
- **逐时云图**　[热力图](apps/web/src/components/forecast/WeatherPanel.vue)分高、中、低三层展示参考整点前后各两小时的云量。若两套模式在参考整点的低云量相差超过 15 个百分点，图下同时列出两组读数。

[接口契约](docs/architecture.md#外部接口) · [预报更新与缓存](docs/architecture.md#数据与时效)

## Agent 技术方案

拍摄助手采用单 Agent 架构。**RAG 提供摄影知识，工具提供当前场次的预报读数。** [系统提示词](server/app/agent/prompts/system.md)约束话题范围和引用方式，缺少影响拍摄决策的关键信息时，助手先追问。

例如「今晚 AOD 很低，能拍清 15 公里外的山脊吗？」需要两类证据。[摄影气象资料](server/data/knowledge/photography_weather.md#wx-05-aod-低就能看到通透的天吗)解释整层大气的气溶胶衰减与水平能见度的区别，[预报工具](server/app/agent/tools/forecast.py)按所选地点和场次读取 AOD、能见度及有效时刻。工具还可读取降水、雾、PM2.5 和主卡的综合拍摄建议。若能见度缺测，助手会说明判断依据不足。

### LangChain 模型接入与结构化输出

LangChain 通过 [ChatDeepSeek](server/app/main.py) 接入 DeepSeek，默认使用 `deepseek-flash`。问答正文流式返回，工具参数与记忆字段按结构化数据处理。

- **Function Calling**　[工具注册表](server/app/agent/tools/registry.py)统一定义参数模型和执行函数。Pydantic 生成 JSON Schema，LangChain 每轮只绑定可用工具。服务端注入身份与快照，校验参数并拒绝重复调用 ID。同一次提问中，参数相同的只读查询复用结果，按各自的 `tool_call_id` 回传。
- **结构化记忆**　历史即将超出上下文预算时，[记忆模块](server/app/agent/memory.py)请求 JSON 格式的拍摄条件与偏好。服务端校验字段，并对照用户原话核实器材等信息，防止将「索尼相机」扩写成具体机型。

### LangGraph 编排与工具调用

[StateGraph](server/app/agent/runner.py) 在进程启动时编译，每次提问创建独立的 `ChatState`。服务端先执行 `search_knowledge`，再进入 **Agent Loop**。模型可以直接回答、追问，或通过条件边转入 `ToolNode`。工具结果写回当前状态，供下一轮决策使用。修改记忆和提议切换预报的工具仅在首轮开放。

> 比较周边三个城市的火烧云指数

1. **按距离选点**　`get_nearby_places` 在预报网格和默认 100 km 半径内筛选其他城市，再取离所选地点最近的 3 个。询问区县或一般地点时，按相应范围筛选。
2. **批量查询指数**　取得候选后才开放 [`get_nearby_glow`](server/app/agent/tools/nearby.py)，查询范围限于本次候选地点。工具优先复用同一快照的完整区域图，缺失时最多等待 8 秒。超时后若有同一快照的预览数据，则返回预览并标记 `preview` 和 `partial`。
3. **按指数排名**　模型解释差异，前端直接根据工具结果生成对比卡片并联动地图。缺测不参与排名，零分保留。

对比 GFS 与 ECMWF 时，两次查询互不依赖，可在同一轮分别调用 `get_forecast`。模型最多发起 **2 轮、合计 4 次工具调用**，固定检索另计。达到调用上限后撤下工具声明，模型根据已有结果作答。

### RAG 检索增强生成

> 腾龙 A065 拍花，70 mm 和 180 mm 哪端能拍得更大？

关键词检索匹配镜头型号 `A065`，向量检索将「拍得更大」关联到「放大倍率」。根据 [A065 镜头资料](server/data/knowledge/lens-models.md#腾龙-70-180mm-f28-di-iii-vc-vxd-g2a065两端拍花)，能靠近花朵时，70 mm 端最大放大倍率为 1∶2.6，高于 180 mm 端的 1∶4.7。若机位固定、无法靠近，180 mm 端能让花在画面中更大。

1. **切分与向量化**　[导入程序](server/app/agent/rag/loader.py)用 markdown-it-py 和 pypdf 解析资料，按章节和段落切分，保留行号或页码。FastEmbed 在本地运行 `bge-small-zh-v1.5`，将标题和正文编码为 512 维向量，与原文一同存入 PostgreSQL。
2. **增量发布与回滚**　[导入程序](server/app/agent/rag/ingest.py)根据文件路径、内容哈希、解析器和向量模型版本识别文档，只编码该版本缺失的文本块。[发布程序](server/app/agent/rag/release.py)在同一事务中写入文档清单，单次问答固定一个版本。回滚复用兼容的历史清单，无需重新编码。
3. **混合检索**　[LangChain 检索器](server/app/agent/tools/knowledge.py)并行执行 pgvector 余弦距离检索和 BM25 关键词检索。两路各取前 20 条，按名次加权融合（RRF）。排除余弦相似度低于 0.47 的候选后，标题中完整匹配器材型号的段落优先，同组沿用融合顺序，最多取 3 段。
4. **追问补查**　若「隔着花坛呢？」单独检索未命中，系统拼接同一场次的上一问再查一次。补查只使用用户原话。
5. **引用溯源**　服务端只接受实际交给模型的段落编号，按编号关联文档版本、摘录和页码。页面区分检索命中、送入模型和最终引用的段落数量。用户限定只依据手册回答时，资料不足则说明无法核实。

[混合检索实现](server/app/agent/rag/search.py) · [知识库构建与发布](docs/rag.md) · [原始资料](server/data/knowledge/)

### 上下文与长短期记忆

> 我平时用索尼相机，今天只带了手机。

- **短期记忆**　LangGraph Checkpointer 按匿名会话、预报快照、日期、早晚和模式隔离本场条件及最近 3 轮问答。用户在同一场次追问「怎么拍剪影」，助手优先提供手机拍摄建议。本场记忆自上次写入起保留 48 小时。
- **可选运营归档**　[运行统计](docs/telemetry.md)与问答归档默认关闭。两项均启用后可另存经过部分脱敏的问答，最长可查询 30 天，独立于聊天记忆。
- **长期记忆**　LangGraph Store 按匿名会话保存常用器材和偏好。切换到明早的预报后，助手仍可参考常用相机，「今天只带手机」仅在原场次生效。长期偏好自上次成功问答起保留 30 天。
- **上下文预算**　[消息组装](server/app/agent/context.py)按每次请求 6,656 Token 估算，预留 1,024 给输出、512 给格式开销。优先保留当前问题和成对的工具调用与结果，再按相关性加入资料，最后从近到远选取完整问答。被移除的资料同步撤销引用编号。
- **偏好更新与遗忘**　`edit_memory` 只更新用户指定的字段，传入 `null` 只会提出遗忘请求。网页列出待删字段，用户在 5 分钟内确认同一场次、同一版本的提议后生效。长期偏好变更后，服务端清理可能带回旧值的摘要和问答。浏览器历史仍可回看。

服务端通过 [HttpOnly Cookie](server/app/api/identity.py) 识别匿名会话。回答完成后，[记忆存储](server/app/db/chat_memory.py)在同一 PostgreSQL 事务中提交检查点和偏好变更。写入前获取会话锁并核对版本，防止旧请求恢复其他标签页已清空的记录。

### 流式回答与页面联动

- **异步通信**　[Axios](apps/web/src/api/http.ts) 获取底图和区域格点。预报 GET 和问答 POST 共用[微软 `@microsoft/fetch-event-source`](apps/web/src/api/sse.ts) 接收 SSE。切换场次时通过 `AbortController` 取消旧请求，断流后不自动重发问答。
- **增量渲染**　[`POST /api/chat`](server/app/api/routes/chat.py) 推送工具步骤、正文片段和最终回答。[助手面板](apps/web/src/components/assistant/AssistantPanel.vue)立即显示首段，随后用 `requestAnimationFrame` 合并同帧片段，再用 markdown-it 渲染。浏览器只保存完整回答。
- **生成式界面（Generative UI）**　后端用工具读数生成带版本的卡片数据。Zod 校验后，[Vue 组件注册表](apps/web/src/components/assistant/cards.ts)将 `nearby_glow@1` 映射到地点对比卡片。地图直接复用卡片读数，区分地点预报和插值估算。未知类型或版本不影响正文展示。
- **操作确认**　比较当前场次的两套预报时，若另一模式的火烧云指数更高，助手会列出两套指数并提示切换。用户也可以要求切到其他地点或场次。[前端操作注册表](apps/web/src/components/assistant/actions.ts)校验目标，用户确认且目标预报可用后，Pinia 一次更新地点、场次与模式。

[Agent 设计](docs/agent.md) · [前端交互](docs/frontend.md)

## 评估与性能

### 流式渲染性能

在 390 px 宽的 Chrome 视口中[回放 295 次增量推送](docs/evaluation.md#长回答回放)，按帧合并后，正文 DOM 更新次数中位数从 **294 次降至 124 次**。三次回放均保留了用户上滑后的阅读位置。该测试衡量浏览器渲染开销，不含模型生成时间。

### Agent 运行控制与回归测试

- **运行控制（Harness）**　[Nginx](deploy/nginx.conf) 控制来源 IP 的请求频率和全站 20 个问答并发。记忆恢复、工具调用、模型生成与记忆写入共用 [45 秒超时限制](server/app/api/routes/chat.py)。全站共享[每日 10 元模型预算](docs/operations.md#助手配额)，额度不足时暂停模型调用，普通天气查询不受影响。
- **请求追踪**　[结构化日志](server/app/agent/harness.py)按请求 ID 关联检索、工具调用、首段响应耗时与 Token 用量。
- **读数校验**　[流式校验器](server/app/agent/readings.py)按回答写明的地点、日期、早晚和模式筛选工具结果，再核对指标、单位和数值。若工具仅返回「高云 90%」，模型却写成「低云 90%」，服务端会在推送错误数字前终止回答，本轮不写入记忆。
- **模型回归**　[15 道固定题](server/scripts/evaluate_agent.py)覆盖工具选择、参数、天气读数、引用和话题边界。[评估脚本](server/scripts/chat_metrics.py)统计首段延迟、总耗时、Token 用量和预估费用。

### RAG 检索评估

在本机 PostgreSQL 测试库中重新导入 17 份资料、270 个文本块，用 [24 道固定题](server/scripts/evaluate_retrieval.py)核对来源和原文。耗时为预热后的中位数，不含回答生成。

| 检索策略 | Top 1 命中 | Top 3 命中 | 检索耗时 |
| --- | ---: | ---: | ---: |
| 向量 + BM25 + RRF + 型号匹配 | 17/24 | 21/24 | 9.0 ms |
| 混合检索 + 重排 | 21/24 | 24/24 | 1,231.4 ms |

[BGE 重排模型](server/app/agent/rag/rerank.py)将 Top 3 命中数从 21 提升至 24，但检索延迟升至秒级，因此默认关闭。题集包含 18 道调参题和 6 道留出题，结果仅用于回归对比。[测试条件与复测步骤](docs/evaluation.md#固定题回归)

## 数据来源

气象数据由 Open-Meteo 提供。云图展示数值预报，未接入卫星实况。

| 数据 | 来源 | 用途 |
| --- | --- | --- |
| 分层云量、10 米风速 | [NOAA GFS](https://open-meteo.com/en/docs/gfs-api)、[ECMWF IFS 0.25°](https://open-meteo.com/en/docs/ecmwf-api) | 独立计算指数，比较模式差异 |
| 近地天气 | [Open-Meteo 组合预报](https://open-meteo.com/en/docs) | 提供能见度、降水概率与天气代码 |
| 气溶胶光学厚度、PM2.5 | [CAMS Global](https://ads.atmosphere.copernicus.eu/) · [空气质量 API](https://open-meteo.com/en/docs/air-quality-api) | 550 nm AOD 参与通透度评分，PM2.5 仅作提示 |
| 起报与可用时间 | [模式元数据](https://open-meteo.com/en/docs/model-updates) | 识别预报批次，刷新缓存 |
| 天文数据 | [Astral](https://astral.readthedocs.io/)、[SunCalc](https://github.com/mourner/suncalc) | 计算日月位置、光线时段和日出日落方位 |
| 地点与坐标 | [AreaCity](https://github.com/xiangyuecn/AreaCity-JsSpider-StatsGov)、[Taiwan Atlas](https://github.com/dkaoster/taiwan-atlas)、[阿里云 DataV](https://datav.aliyun.com/portal/school/atlas/area_selector) | 支持检索 3,588 个区域参考点 |
| 地理底图 | [Natural Earth](https://www.naturalearthdata.com/)、[OpenStreetMap contributors](https://www.openstreetmap.org/copyright) | 本地矢量底图叠加在线道路和地名 |

[地理数据构建](docs/locations.md#数据更新) · [数据服务条款](https://open-meteo.com/en/terms) · [瓦片使用政策](https://operations.osmfoundation.org/policies/tiles/)

## 快速启动

本地环境使用 Python 3.13、Node.js 24、npm 和 Make。以下命令适用于 macOS 和 Linux。使用 Docker 可直接查看[容器部署](#容器部署)。

```sh
git clone https://github.com/zc95/amberglow-agent.git
cd amberglow-agent
make install
```

`make install` 安装前后端依赖。若根目录缺少 `.env`，会从[配置模板](.env.example)创建。按所需功能选择一种启动方式。

### 预报与地图

默认使用 SQLite 和 aiosqlite，无需模型密钥。运行以下命令构建前端、执行迁移并启动服务。

```sh
make start
```

打开[本地首页](http://127.0.0.1:8765/)选择地点。配置 `DEEPSEEK_API_KEY` 并重启后，SQLite 模式支持单轮问答和预报工具。浏览器可回看历史，服务端不恢复上轮对话，也不检索摄影知识库。

### 完整 Agent 与知识库

使用已安装 pgvector 的 PostgreSQL 实例。首次建库可运行 `createdb amberglow_agent`，迁移用户需有启用 `vector` 扩展的权限。以下为根目录 `.env` 的本机连接示例。

```dotenv
DATABASE_URL=postgresql+psycopg:///amberglow_agent
DEEPSEEK_API_KEY=替换为你的密钥
```

在仓库根目录执行迁移并首次发布知识库。首次导入会下载向量模型，在线检索使用本地缓存。

```sh
make migrate
(
  cd server &&
  .venv/bin/python -m app.agent.rag.ingest --all &&
  .venv/bin/python -m app.agent.rag.release --check &&
  .venv/bin/python -m app.agent.rag.release
)
make start
```

[应用健康检查](http://127.0.0.1:8765/api/health)验证预报表可读。[知识库健康检查](http://127.0.0.1:8765/api/health/knowledge)执行一次本地检索，返回 503 时检查发布清单与模型缓存。无参数的 `release` 仅用于首次发布，后续操作见[更新与回滚](docs/rag.md#更新回滚与验收)。

模型密钥仅在服务端配置，修改后需重启。向 DeepSeek 提问会产生调用费用。

## 开发与部署

### 本地检查

- `make test` 运行 pytest 和 Vitest。`make check` 额外执行类型检查、前端构建、Ruff 和 Prettier。
- `make e2e` 运行 Playwright。先按[隔离测试说明](docs/development.md#用隔离数据跑浏览器测试)启动测试服务。[GitHub Actions](.github/workflows/check.yml) 还验证数据库迁移、匿名访问、跨站请求拦截和容器健康状态。

发布知识库后，在仓库根目录运行以下命令，按应用的检索配置复测固定题，无需调用聊天模型。

```sh
(cd server && .venv/bin/python -m scripts.evaluate_retrieval --published)
```

[真实问答回归](docs/evaluation.md#固定题回归)需要当天的苏州预报快照和模型密钥，会产生调用费用。

### 容器部署

[Docker Compose](compose.yaml) 启动应用和带 pgvector 的 PostgreSQL 17，可选配 Nginx 作为 HTTPS 入口。在根目录 `.env` 中设置数据库密码 `POSTGRES_PASSWORD`（URL 安全字符）。启用问答还需设置 `DEEPSEEK_API_KEY`。

```sh
docker compose config --quiet
make compose-migrate
docker compose up --build -d --wait
docker compose exec app python -m app.agent.rag.ingest --all
docker compose exec app python -m app.agent.rag.release --check
docker compose exec app python -m app.agent.rag.release
```

最后三条命令用于首次导入和发布。使用独立版 Compose 时，将 `docker compose` 替换为 `docker-compose`。应用默认监听宿主机 `127.0.0.1:8765`，访客无需登录即可使用预报和已启用的拍摄助手。生产环境应配置[同源 HTTPS 入口](docs/operations.md#用-compose-验收-https-与知识库)并关闭反向代理的 SSE 缓冲。

已验证[本地自签 HTTPS 与 Chromium 移动端模拟](docs/evaluation.md#本机部署记录)，公网域名、正式证书和真机交互需在目标环境验证。

[环境配置与备份恢复](docs/operations.md) · [开发与测试](docs/development.md) · [本地 OpenAPI](http://127.0.0.1:8765/openapi.json)

## 界面预览

[桌面完整页面](docs/screenshots/web/desktop.png) · [手机完整页面](docs/screenshots/web/mobile-full.png) · [双模式预报对比](docs/screenshots/web/assistant-forecast.png) · [手册引用与页码](docs/screenshots/web/assistant-manual.png) · [确认切换预报](docs/screenshots/web/assistant-switch.png)
