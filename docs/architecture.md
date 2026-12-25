# 架构与决策

一个仓库维护两个构建单元。Vue 客户端通过同源 `/api` 访问 FastAPI，开发时由 Vite 代理。部署时可用独立静态服务器，也可设置 `STATIC_DIR` 由 FastAPI 托管构建产物。地图的街道瓦片由浏览器直接向 OpenStreetMap 请求。

```mermaid
flowchart LR
    W[Vue 3 与 Pinia] --> H[FastAPI 路由]
    H --> F[预报服务]
    H --> A[问答服务]
    H --> L[地点目录与分区底图]
    F --> D[天文计算与预报分级]
    F --> P[(预报快照)]
    F --> O[Open-Meteo]
    A --> P
    A --> G[LangGraph 规划与工具执行]
    G --> K[本地混合检索与重排]
    G --> M[可选 DeepSeek 规划]
    G --> T[只读工具]
    T --> O
    H -->|JSON 或 SSE| W
    W --> B[OpenStreetMap 瓦片]
```

## 目录职责与命名约定

### Web

[main.ts](../apps/web/src/main.ts) 注册 Pinia 和 [Vue Router](../apps/web/src/router/index.ts)。[App.vue](../apps/web/src/App.vue) 挂载 [AppShell.vue](../apps/web/src/layouts/AppShell.vue)，后者管理路由出口和全站交互。[预报页](../apps/web/src/views/forecast/index.vue)通过 [usePlaces](../apps/web/src/composables/usePlaces.ts) 加载城市目录，失败时可重试。地点索引就绪后才挂载 [ForecastContent](../apps/web/src/components/forecast/ForecastContent.vue)，恢复已选区县并启动[场次计时和预报加载](../apps/web/src/composables/useForecastPage.ts)，离开时释放监听并取消请求。

| 改动 | 放置位置与约定 |
| --- | --- |
| 页面入口 | 每个页面只保留一个 `views/<页面名>/index.vue`，在 `router/` 注册。页面负责组合业务组件，示例见[预报页](../apps/web/src/views/forecast/index.vue) |
| 业务组件 | 在 `components/` 下按 `forecast`、`map`、`assistant`、`location` 分组，文件使用多词 PascalCase。[ForecastDashboard.vue](../apps/web/src/components/forecast/ForecastDashboard.vue) 负责组合预报图表和拍摄助手 |
| 基础组件 | [components/base/](../apps/web/src/components/base) 下的组件统一使用 `Base` 前缀，如 `BaseModal.vue`、`BaseConfirm.vue` 和 `BaseModalTransition.vue`。只管理通用交互，通过 props、事件和插槽与业务连接，不读取预报状态或调用接口 |
| 状态与交互 | 共享状态放在 `stores/`，如 `forecastStore.ts`。依赖 Vue 生命周期的逻辑放在 `composables/`，以 `use` 开头 |
| 工具函数 | `utils/` 存放独立于 Vue 组件的逻辑。地图绘制、拍摄建议和提问示例分别放在 `utils/map/`、`utils/forecast/` 和 `utils/assistant/` |
| API 与类型 | `api/http.ts` 统一处理请求、错误和流解析。按 places、maps、forecast、assistant 拆分调用。`types/api.ts` 描述客户端使用的数据结构 |
| 样式与测试 | 组件专属样式随组件维护。全局样式由 `styles/main.css` 按顺序引入。Vitest 用例与被测模块相邻，用户流程放到 `apps/web/e2e/` |

这些目录是项目约定。组件、组合式函数和状态命名参考 [Vue 组件命名](https://vuejs.org/style-guide/rules-essential.html#use-multi-word-component-names)、[Vue 组合式函数](https://vuejs.org/guide/reusability/composables.html)和 [Pinia 定义 Store](https://pinia.vuejs.org/core-concepts/)。[TypeScript 大小写检查](https://www.typescriptlang.org/tsconfig/forceConsistentCasingInFileNames.html)用于发现跨平台导入路径问题。

### 服务端

Python 模块和函数使用 `snake_case`，类使用 `CapWords`，模块级常量使用大写下划线。命名参考 [PEP 8](https://peps.python.org/pep-0008/#naming-conventions)，路由组织参考 [FastAPI 多文件应用](https://fastapi.tiangolo.com/tutorial/bigger-applications/)。

| 入口 | 责任 |
| --- | --- |
| [路由总表](../server/app/api/router.py) | 每个 `api/routes/` 模块导出 `router`，统一挂载到 `/api`。`schemas/` 按业务维护请求与响应结构 |
| [预报服务](../server/app/services/forecast.py) | 合并并发请求、判断来源时效、决定是否复用快照。`domain/` 持有天文计算和分级，`infrastructure/` 处理外部预报、批次和格点 |
| [问答服务](../server/app/services/analysis.py) | 筛选同场历史、准备提问上下文、把工作流输出组装为事件。`agent/` 负责决策与执行，`rag/` 负责检索和重排。[流式响应](../server/app/api/streaming.py)统一将事件编码为 SSE |
| [快照读写](../server/app/db/snapshots.py) | `models.py` 定义持久化模型，`session.py` 提供异步数据库会话，`snapshots.py` 集中处理预报快照查询和保存 |

修改跨端字段时，同时检查服务端 schema、前端类型和相应测试。流式接口还要验证进度、最终结果、取消和异常事件，OpenAPI 不能完整反映事件顺序。

[地图接口](../server/app/api/routes/maps.py)集中管理静态分区和动态预报图层。地点和底图共用 [JSON 压缩与缓存校验](../server/app/api/responses.py)，全局访问控制由 [HTTP 中间件](../server/app/api/middleware.py)处理。

## 外部接口

| 接口 | 契约 |
| --- | --- |
| `GET /api/places` | 城市目录，含上级编码、选择权限、预报标识、拼音和参考坐标。支持 gzip 与 ETag，前端构建无需读取后端文件 |
| `GET /api/evaluation/{city}` | 首页 SSE。可传 `refresh=true`，流式返回实际 stage 和最终快照。前端 350 毫秒后仍在等待时才显示评估进度，不延迟返回结果 |
| `GET /api/forecast/{city}` | 采用地点目录中的六位编码，兼容唯一名称和原三城键，重名需指定编码。可传 `refresh=true`。返回快照与 live、cache、stale、unavailable 四种状态之一 |
| `GET /api/maps/base/{x}/{y}` | Natural Earth 底图分区。经纬度分别除以 5 向下取整，按 x、y 请求。支持 gzip 与 ETag，缺少分区时返回 404，不调用气象服务 |
| `GET /api/maps/{snapshot_id}/{kind}` | 当天快照按需获取 cloud 或 aod，每次返回三天六场的图层，失效返回 404，取数失败返回 503 |
| `POST /api/analysis` | 已结束场次允许基于快照回看与知识问答，禁用实时方向补查。传入 snapshot_id、day、period、forecast_model 和 question，1–100 字符。可传最近三轮 history，每轮包含 snapshot_id、day、period、forecast_model、question、answer，可附上轮返回的 topic（实际讨论的 day 和 period）。使用 Fetch 读取 SSE，接收 step、method、detail、ms、warning 及最终 answer、trace、elapsed_ms、tokens 或 error。用量缺失时返回 null，不推断消耗 |
| `GET /api/knowledge` | 20 张结构化知识卡、使用边界及引用。可传 q 由服务端检索，返回零到三项 |
| `GET /api/health` | 检查快照表可访问性、索引卡数、向量维数和模型配置状态。上游可用性需分别验证 |

请求与响应结构见本机 [OpenAPI JSON](http://127.0.0.1:8765/openapi.json)。取消分析会中止浏览器流连接，已发出的模型请求仍有可能计费。连接断开后由用户重新发起，不自动重放付费请求。

## 数据与时效

1. 用户选择城市参考点，以当地日期和朝霞或晚霞确定拍摄事件。Astral 计算太阳位置。日出和日落的方位角从真北顺时针计算，按整数角度派生 16 方位名，旧快照也按角度重新显示。参照[气象行业标准的 16 方位表](https://www.cma.gov.cn/zfxxgk/gknr/flfgbz/bz/202502/P020250219109685935378.pdf#page=22)，中文采用[香港天文台的方位写法](https://www.hko.gov.hk/sc/education/aviation-and-marine/aviation/00770-Sea-breeze-will-influence-aircraft-takeoff-and-landing-directions.html)。取离日出或日落最近的整点核对云量。时间统一展示为北京时间。
2. 每次有来源更新时保存新的 UUID 快照，包含三天六场预报、版本、参考网格和分来源的取数时间。首页仅展示今明两天参考拍摄时段尚未结束的场次，当前场次结束后自动切换到下一场。恢复会话时跳过旧版后天场次，拍摄助手仍可使用完整快照。顶部展示本地预报的更新时间，详情中的参考起报来自 Open-Meteo 模式元数据，无法逐点确认实际版本。区域图按需获取，单独标注时间。
3. 同地点并发取数合并，普通查询和刷新共用[批次缓存](locations.md#预报更新策略)。云量获取失败时最多回用当天两小时内的快照并提示。仅辅助来源刷新失败时提示沿用旧预报，等待一分钟再试。无可用快照时保留天文时间，禁用分析。
4. 首页按所选模式独立判断云层条件。两种模式都保留原始读数，供助手对照。旧版未指定模式的接口保留低云差超过 15 个百分点的分歧检查。分级、样本半径及观测时段均需实拍验证。规则变更时同步更新 `VERSION` 和测试。
5. 参考拍摄时段按太阳中心几何高度计算，早晨从 −6° 到 +2°，傍晚反向。−6° 对应民用晨昏边界，+2° 是本站选取的低太阳高度参考值。时段用于安排拍摄，不代表一定有霞。
6. 光线时段独立于云量预报。按 Astral 文档中的太阳高度区间划分[蓝调时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.blue_hour)（−6° 至 −4°）和[金色时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.golden_hour)（−4° 至 +6°）。[本地计算](../server/app/domain/astronomy.py)关闭大气折射修正，用二分法求太阳中心穿过各高度的时刻。首页按时间顺序展示这两个时段，桌面端右栏常显风速、降水概率、雾和 PM2.5，窄屏可在光线时段旁展开「天气」查看。助手仍可查询民用晨暮光和月亮信息。月升月落按北京时间自然日筛选，月亮高度和方位取日出或日落瞬间。均由 Astral 本地估算，不增加上游请求。

## 图表与指标

- 区域网格覆盖 3.5° 经度和 3° 纬度，7 × 7 个格点按统一经纬度对齐。选点标记可偏离中心格。首页使用地点参考坐标，地图使用格点插值，读数可能不同。区域图单独标注取数时间。
- [区域数据](../server/app/infrastructure/atlas.py)复用同一批逐时云量，按每场前后一小时与中心整点 1∶2∶1 加权，为两个模式各生成一份鲜艳度场。旧字段 `fire` 保留兼容，地图只展示 `glow`，与首页使用同一公式。首页默认展示 GFS，也可切换到 ECMWF。缺测按所选模式独立处理。
- [地图组件](../apps/web/src/components/map/MapInspector.vue)按需加载 Leaflet，以 Web Mercator 投影显示。[地图交互](../apps/web/src/composables/useMapInteractions.ts)管理缩放、临时机位和容器尺寸变化，组件负责绘制图层和标尺动画。地理底图与预报分层绘制。色带与选点共用按经纬度双线性插值的函数，有效格点权重不超过一半时留空。城市参考点直接使用当前模式的本地鲜艳度，向外一个格距内按距离平滑过渡，保留其他原始格点值。[太阳方向线](../apps/web/src/utils/map/regionGrid.ts)按太阳初始方位沿大圆弧绘制，地图读数超出网格不外推。方向线独立于助手的单点补查，不会触发新的气象请求。
- 地图只展示火烧云鲜艳度，右侧图层按钮可隐藏或恢复色带和气象图层。双线性插值时有效权重不超过一半的区域用灰纹表示。约 55 km 的采样间隔只适合观察区域趋势。逐时分层云量图取最近整点前后各两小时。该整点的两套低云量相差超过 15 个百分点时，在表下提示具体读数，缺测时不判断分歧。
- 火烧云鲜艳度为本站自定义的 0–1 显色潜力。顶部场次与主卡使用相同的三位小数和分档。每套模式取中、高云覆盖率较大值乘以低云未覆盖率，在前一小时、参考整点和后一小时按 1∶2∶1 加权。按模式单独保留三位小数，缺测不计算。低于 0.01 提示显色潜力很低，从 0.01 开始按微烧、小烧、小到中烧、中烧、中到大烧、大烧分档，后五档起点为 0.05、0.20、0.40、0.60、0.80。与 0–100 的双模式条件指数用途不同，未模拟实际光路和颜色，未经实拍校准。
- 近地天气单独请求 [Open-Meteo 默认预报](https://open-meteo.com/en/docs)，与云量请求并行。能见度和雾取最近整点，天气代码 45、48 标记有雾。降水概率取日出或日落所在小时的结束整点，代表前一小时降水量超过 0.1 mm 的概率。数据缺失时保留空值，不影响云量和霞光评分。
- 服务端从同一份快照派生两套 `outlooks`。首页和助手按所选模式取指数与拍摄建议。对话上下文按快照、场次和模式隔离。保持云层条件和鲜艳度独立，所选模式分层资料不足时标记缺测。复用日出或日落所在小时结束整点的 [Open-Meteo 天气代码](https://open-meteo.com/en/docs)，与降水概率对齐。该小时的大雨、强阵雨、雷暴、冻雨或强降雪提示「不宜出发」。其后云层不利时保留「条件不佳」。中雨、明显降雪、有雾、能见度不足 5 km 或降水概率达到 60% 时提示「谨慎出发」。小雨时提示关注太阳方向的云隙，降水概率仍用于判断拍摄时淋雨的风险。旧快照缺失降水类型时不反推雨势。
- 能见度不足 10 km、降水概率达到 40%、AOD 达到 0.5 或本地 PM2.5 达到 75 μg/m³ 时，原本「值得期待」的场次改为「可以关注」。能见度、降水概率、雾中任一缺失也会限制最高建议。AOD 和 PM2.5 只在有读数时参与。[空气质量接口](https://open-meteo.com/en/docs/air-quality-api)的 PM2.5 是近地时次值，AOD 表示整层大气。各项限制按最强一项判断，卡片最多列三项依据。这些是远景摄影经验线，未做实拍校准，不用于健康分级。
- PM2.5 与 AOD 共用 [CAMS Global 请求](https://open-meteo.com/en/docs/air-quality-api)，取与云量相同的有效整点。PM2.5 为近地细颗粒物预报浓度（μg/m³），并非监测站实况或 AQI。助手可比较中心与太阳方位最近的八邻域采样点，不能代表整条光路。两个变量独立校验单位和缺测，都不参与鲜艳度评分。
- [地点目录与额度保护](locations.md)记录了按需加载和复用策略。普通地点冷启动通常用 3 个 HTTP 请求、约 5 次调用额度。完整快照命中时无需访问上游，区域图和方向补查另计。

## Agent 的边界

普通查询由程序完成。拍摄助手在当前城市的三天六场快照里选择提问指向的日期和时段，不改变页面的选择。缺省时以页面为起点，追问可继承上轮场次。问周边城市时，[周边工具](../server/app/agent/tools/nearby.py)按当前模式读取区域格点，先取最近四个有效邻市，再按鲜艳度排序。指定其他城市的独立预报或超出日期范围时，提示用户切换地点或场次。纯摄影方法问题可以脱离当前预报讨论，未匹配的场次不向模型提供本地数据。

[回答策略](../server/config/agent.yaml)由后端校验。摄影主题可扩展，模型判定意图，已允许的摄影主题统一映射到只读的拍摄建议动作。明确的范围开关、知识卡编号及工具权限由服务端再校验，排除项的语义判断仍可能有误。预报响应只携带过滤后的示例主题标识、标签、问题和可选回看文案，不向客户端下发系统提示词。

- 浏览器的 `localStorage` 按城市、日期与时段保存最近 30 场对话，每场最多 50 轮。共用同一浏览器的用户可见，清空对话只影响当前场次。切换场次时取消在途请求，旧快照的回答标明抓取时间。只有同一场次、同一快照的最近三轮可随下一次提问发送，后端再次校验。历史用于理解指代，预报数值从当前服务端快照读取。询问本场状态时优先解释预报分歧或暂无数据，不用通用知识卡代替。
- 首页只通过一个输入框向 `POST /api/analysis` 提问，输入过程中不发送请求。直接询问本场结论时跳过知识检索和模型调用。其余问题由服务端按需检索和调用工具。流式事件来自后端实际操作，包含资料检索、模型调用、降级、只读工具和结果整理。每轮对话用原生 `details` 在正文上方展示这些事件，默认折叠。流式更新沿用同一条消息，保留手动展开状态。
- LangGraph 运行「规划 → 工具执行 → 检查剩余动作 → 结束」。单次提问最多调用一次模型，最多执行三个去重动作。模型 JSON 输出上限 192 tokens，建议与解释通常写 80～120 字，字段上限 160 字。上下文最多包含最近三轮的提问前 64 字和回答前 72 字。实拍追问单独标记上一轮提问，较早轮次只保留问题。纯拍摄参数问题省略预报摘要。最终正文含换行合计不超过 180 字，超出时保留完整句子。规划器不能指定 URL、任意坐标、数据库字段或写入操作。
- JSON 计划由 Pydantic 严格校验。模型超时、结构不合法或缺少密钥时进入本地规则。气象读数直接读取服务端证据。一次模型请求同时完成动作选择和基于证据的解释。气象知识仅接纳引用候选编号、无额外数字及网址的解释，选中有效卡片但解释未通过检查时回退卡片原文。模型拒选或指定未知编号时不引用。来源链接由服务端提供，生成内容仍可能有误。
- 器材与拍摄方法走 `shooting` 动作。先回答操作建议，明确追问天气时再追加对应数据。允许光圈、快门、ISO、焦距、曝光补偿等带标记的参数建议，未通过数字校验的句子会被过滤，预报数字由工具提供。ND 减光镜与三脚架资料参与混合检索和重排，器材使用资料不为选购问题背书。没有对应卡片时，模型可给一般摄影技巧，界面单独标识，不能虚构来源。模型不可用时优先返回已通过筛选的拍摄知识卡。
- 方向补查沿太阳方位近似采样 60 公里处，作为风险提示。没有云高与现场遮挡证据时不声称光路已畅通。补查结果单独展示，不覆盖本地分级。
- 任务总时限 32 秒，模型超时 18 秒，方向查询最多 8 秒。日志关联任务、快照、执行步骤、模型用量与耗时。当前按进程限流，每分钟 10 次分析。

生产前持续比较规则基线与模型规划。固定当时可获得的快照、问题和动作预算，分开记录误用工具、无依据结论、拒答、延迟与费用。真实霞光的误报和漏报需独立观测标签验证，接口测试不能替代预测验证。


## 从执行记录定位代码

预报查询超过 350 毫秒时显示六步加载进度，查询结束自动关闭。缓存命中时服务端可提前返回。「拍摄助手」每一轮单独记录执行事件，展开回答上方的耗时行可对照以下路径。

| 入口或示例 | 技术与可核对的证据 | 代码 |
| --- | --- | --- |
| 预报查询 | 异步并发、分来源缓存、快照回退。对照同一整点的两套低云量与差值 | [调度](../server/app/services/forecast.py) · [评估规则](../server/app/domain/forecast.py) |
| 光板天吗 | LangGraph 条件路由。直接查询本场天气时可跳过模型，工具从快照读取分层云量 | [工作流](../server/app/agent/graph.py) · [本场解释](../server/app/agent/tools/forecast.py) |
| AOD 会影响霞光吗 | BGE 和 BM25 各自召回，RRF 融合后重排。对照通过筛选的卡片与最终引用 | [检索事件](../server/app/rag/knowledge.py) · [排序](../server/app/rag/retrieval.py) |
| 接着问「那为什么」 | 短期记忆与查询改写。关联轮数由服务端过滤后计算，只有实际补全问题才记录改写 | [历史隔离](../server/app/services/analysis.py) · [规划](../server/app/agent/planner.py) |
| 调用模型时 | LangChain 发送请求，Pydantic 校验 JSON 方案，执行器再检查动作范围和来源。核对模型失败后的规则回退 | [模型规划](../server/app/agent/model_planner.py) · [本地规则](../server/app/agent/planning_rules.py) · [测试](../server/tests/test_context.py) |
| 展开问答步骤 | FastAPI 通过 SSE 发送阶段事件，Vue 逐条显示，结束时保存同一份记录 | [事件](../server/app/services/analysis.py) · [回放](../apps/web/src/components/assistant/AnswerTrace.vue) |

事件的 `method` 是服务端给出的阶段标识。`ms` 表示从请求开始到发出该事件的累计时间。只有执行知识或拍摄建议动作时同时采用了候选卡和通过检查的模型解释，才标为 `rag`。直接引用原文为 `extract`，无卡片的模型拍摄建议为 `advice`。候选命中、结构校验通过和生成内容的事实准确性是不同的问题。

执行记录使用公开的执行状态、数量、时刻和来源编号，不公开模型内部推理、系统提示词或密钥。旧记录缺少阶段标识时保留原始步骤。

## 检索评测

1. 启动时校验固定版本的 [BGE 中文编码器](https://huggingface.co/Xenova/bge-small-zh-v1.5) 和 [BGE 重排器](https://huggingface.co/Xenova/bge-reranker-base)，用 ONNX Runtime 在 CPU 推理。知识卡的标题、问法和回答组成一段。20 张卡的 512 维单位向量驻留内存，逐条计算余弦相似度。更新知识卡后重启重建索引。
2. 对省略主语的追问，可带上同场次上一轮问题。历史回答不参与检索。向量检索与基于 jieba 分词的 BM25 倒排索引各取前 8 条，RRF 按各路 `1 / (60 + 排名)` 累加，保留前 8 张。两路都命中时分数会累加。
3. 交叉编码器分别读取「问题与全文」「问题与标题及常见问法」，两组分数按 2 比 1 加权。达到 0.35 的候选进入结果。融合第一且余弦相似度至少 0.50 时允许重排分数低至 0.10。最多提供 3 张，允许空结果。这些是开发集上的经验参数，分数未经概率校准。
4. 服务用工作线程执行推理，每个进程同时运行一个推理批次。SSE 按实际阶段展示候选数量、通过筛选的编号和最终核对的来源。DeepSeek 获取候选卡正文和适用边界，只能引用本次候选编号。无密钥或模型失败时，规则选择工具，知识回答取通过筛选的首条原文。

运行 `make eval-rag` 复现。主集含 24 个有答案的问题和 8 个无关问题。`legacy` 保存替换前同一批问题的原始排序。Top 1 和前三命中只计有答案的问题，负例误召统计无关问题中返回了任意卡片的次数。

| 主集阶段 | Top 1 | 前三命中 | MRR@3 | 负例误召 |
| --- | ---: | ---: | ---: | ---: |
| 旧版 | 15/24 | 19/24 | 0.701 | 2/8 |
| BM25 | 15/24 | 20/24 | 0.708 | 3/8 |
| BGE 向量 | 20/24 | 24/24 | 0.903 | 8/8 |
| RRF 融合 | 21/24 | 24/24 | 0.931 | 8/8 |
| 重排和筛选 | 22/24 | 22/24 | 0.917 | 0/8 |

上述为本机单次测量，主集检索含重排 P50 约 346 ms，P95 约 437 ms，不含模型加载和 DeepSeek。量化模型在不同 CPU 上可能有小幅差异。CI 要求主集首条命中至少 75%，无关问题全部返回空结果。

另有 16 条扩展样本，10 个气象问题首条命中 7 个，6 个无关问题有 1 个翻译请求误召。云层高度、落日方位的口语表达仍有漏召或错排。两组都用于开发分析，仅测候选检索，不能推断实际用户的回答正确率或气象预测准确率。
