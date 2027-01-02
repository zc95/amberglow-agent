# 架构与决策

一个仓库维护两个构建单元。Vue 客户端通过同源 `/api` 访问 FastAPI，开发时由 Vite 代理。部署时可用独立静态服务器，也可设置 `STATIC_DIR` 由 FastAPI 托管构建产物。地图的街道瓦片由浏览器直接向 OpenStreetMap 请求。

```mermaid
flowchart LR
    W[Vue 3 与 Pinia] --> H[FastAPI 路由]
    H --> F[预报服务]
    H --> A[LangGraph 问答图]
    A --> K[固定检索与相关性筛选]
    K --> M[LangChain 调用 DeepSeek]
    M -->|请求工具| T[预报、周边与记忆工具]
    T -->|回传结果| M
    T --> P
    T --> R[区域图缓存与按需获取]
    H -->|回答完成后保存| S[(PostgreSQL 对话检查点和长期偏好)]
    H -->|恢复本场记忆与跨场偏好| S
    H --> L[地点目录与分区底图]
    F --> D[天文计算与预报分级]
    F --> P[(预报快照)]
    F --> O[Open-Meteo]
    H -->|JSON 或 SSE| W
    W --> B[OpenStreetMap 瓦片]
```

## 目录职责与命名约定

### Web

[main.ts](../apps/web/src/main.ts) 注册 Pinia。[App.vue](../apps/web/src/App.vue) 挂载 [AppShell.vue](../apps/web/src/layouts/AppShell.vue)，后者直接渲染预报页并管理全站交互。[预报页](../apps/web/src/views/forecast/index.vue)通过 [usePlaces](../apps/web/src/composables/usePlaces.ts) 加载城市目录，失败时可重试。地点索引就绪后才挂载 [ForecastContent](../apps/web/src/components/forecast/ForecastContent.vue)，恢复已选区县并启动[场次计时和预报加载](../apps/web/src/composables/useForecastPage.ts)，离开时释放监听并取消请求。

| 改动 | 放置位置与约定 |
| --- | --- |
| 页面入口 | [预报页](../apps/web/src/views/forecast/index.vue)组合地点选择、预报卡片、地图与拍摄助手 |
| 业务组件 | 在 `components/` 下按 `forecast`、`map`、`assistant`、`location` 分组，文件使用多词 PascalCase。[ForecastDashboard.vue](../apps/web/src/components/forecast/ForecastDashboard.vue) 负责组合预报图表和拍摄助手 |
| 基础组件 | [components/base/](../apps/web/src/components/base) 下的组件统一使用 `Base` 前缀，如 `BaseModal.vue`、`BaseConfirm.vue` 和 `BaseModalTransition.vue`。只管理通用交互，通过 props、事件和插槽与业务连接，不读取预报状态或调用接口 |
| 状态与交互 | 共享状态放在 `stores/`，如 `forecastStore.ts`。依赖 Vue 生命周期的逻辑放在 `composables/`，以 `use` 开头 |
| 工具函数 | `utils/` 存放独立于 Vue 组件的逻辑。地图绘制、拍摄建议和提问示例分别放在 `utils/map/`、`utils/forecast/` 和 `utils/assistant/` |
| API 与类型 | [Axios](../apps/web/src/api/http.ts) 封装普通 HTTP 请求。预报和问答通过[微软 `@microsoft/fetch-event-source`](../apps/web/src/api/sse.ts) 接收 SSE。业务调用按 areas、maps、forecast、assistant 拆分，`types/api.ts` 定义客户端类型 |
| 样式与测试 | 组件专属样式随组件维护。全局样式由 `styles/main.css` 按顺序引入。Vitest 用例与被测模块相邻，用户流程放到 `apps/web/e2e/` |

这些目录是项目约定。组件、组合式函数和状态命名参考 [Vue 组件命名](https://vuejs.org/style-guide/rules-essential.html#use-multi-word-component-names)、[Vue 组合式函数](https://vuejs.org/guide/reusability/composables.html)和 [Pinia 定义 Store](https://pinia.vuejs.org/core-concepts/)。[TypeScript 大小写检查](https://www.typescriptlang.org/tsconfig/forceConsistentCasingInFileNames.html)用于发现跨平台导入路径问题。

### 服务端

Python 模块和函数使用 `snake_case`，类使用 `CapWords`，模块级常量使用大写下划线。命名参考 [PEP 8](https://peps.python.org/pep-0008/#naming-conventions)，路由组织参考 [FastAPI 多文件应用](https://fastapi.tiangolo.com/tutorial/bigger-applications/)。

| 入口 | 责任 |
| --- | --- |
| [路由总表](../server/app/api/router.py) | 每个 `api/routes/` 模块导出 `router`，统一挂载到 `/api`。`schemas/` 按业务维护请求与响应结构 |
| [预报服务](../server/app/services/forecast.py) | 按地点共享正在执行的取数任务，推送进度并保存结果。[缓存策略](../server/app/services/forecast_cache.py)决定哪些来源需要更新、哪些字段仍可沿用。`domain/` 持有天文计算和分级，`infrastructure/` 处理外部预报、批次和格点 |
| [聊天路由](../server/app/api/routes/chat.py) | 返回提问示例，校验请求和场次，将助手输出转换成 SSE 事件 |
| [拍摄助手](../server/app/agent/runner.py) | LangGraph 编排检索、模型和工具节点，LangChain 绑定本轮工具并合并模型流。[上下文](../server/app/agent/context.py)控制消息顺序与 Token 预算，[记忆](../server/app/agent/memory.py)管理本场拍摄条件和跨场次偏好 |
| [工具注册表](../server/app/agent/tools/registry.py) | 统一注册[固定检索](../server/app/agent/tools/knowledge.py)与模型可选工具，校验参数并分发给[预报](../server/app/agent/tools/forecast.py)、[周边](../server/app/agent/tools/nearby.py)、[页面切换](../server/app/agent/tools/page.py)和记忆处理函数 |
| [快照读写](../server/app/db/snapshots.py) | `models.py` 定义持久化模型，`session.py` 提供异步数据库会话，`snapshots.py` 集中处理预报快照查询和保存 |

修改跨端字段时，同时检查服务端 schema、前端类型和相应测试。流式接口还要验证进度、最终结果、取消和异常事件，OpenAPI 不能完整反映事件顺序。

[地图接口](../server/app/api/routes/maps.py)集中管理静态分区和动态预报图层。地点和底图共用 [JSON 压缩与缓存校验](../server/app/api/responses.py)，[HTTP 中间件](../server/app/api/middleware.py)拦截浏览器标记为跨站的 POST 和非 JSON 提交，并设置响应安全头。

## 外部接口

| 接口 | 契约 |
| --- | --- |
| `GET /api/areas` | 城市目录，含上级编码、选择权限、预报标识、拼音和参考坐标。支持 gzip 与 ETag，前端构建无需读取后端文件 |
| `GET /api/forecast/{city}` | Web 端传入目录中的六位编码 `code`。服务端把唯一名称或简称解析为编码，遇到重名需指定编码。手动刷新沿用相同的缓存策略。SSE 推送进度，最后返回快照及 `live`、`cache`、`stale`、`unavailable` 四种状态之一 |
| `GET /api/maps/base/{x}/{y}` | Natural Earth 底图分区。经纬度分别除以 5 向下取整，按 x、y 请求。支持 gzip 与 ETag，缺少分区时返回 404，不调用气象服务 |
| `GET /api/maps/{snapshot_id}` | 返回 `{frames, preview}`，四帧与快照场次顺序一致。传 `preview=true` 允许返回基础图，命中完整缓存时直接返回 `preview=false`。省略参数请求补采，补采后仍可能有缺测。快照失效返回 404，限流返回 429 及 `Retry-After`，取数失败返回 503 |
| `GET /api/chat/examples` | 无需参数，返回按展示顺序排列的 topic、label 和 question |
| `POST /api/chat` | [请求](../server/app/schemas/chat.py)包含快照 ID、日期、早晚、预报模式和 1–100 字问题。后端恢复上下文，SSE 返回步骤、增量正文和最终回答，可附引用、对比卡片、切换操作或待确认的遗忘字段和版本。参数或场次无效返回 422，快照过期返回 404，未配置模型密钥返回 503。请求体上限 16 KiB，超限返回 413，Nginx 在并发或频率超限时返回 429 和 `Retry-After`。进入应用后的响应头 X-Request-ID 用于[查日志](evaluation.md) |
| `POST /api/chat/memory/forget` | 按匿名会话、快照、日期、早晚、模式和版本处理一次遗忘提议。`confirm` 必须为布尔值，确认或取消成功返回 204，过期或冲突返回 409。字段由服务端读取 |
| `DELETE /api/chat/memory` | 传入城市、日期和早晚清空本场，全部省略则清空此匿名会话的对话和偏好 |
| `GET /api/privacy` | 返回统计和归档两个开关，禁止缓存。网页仅在明确启用统计后发送事件 |
| `POST /api/events` | 接收同源的固定事件名和当日访客标识，返回 204。关闭[运行统计](telemetry.md)时跳过记录 |
| `GET /api/health/knowledge` | 对当前发布版做本地检索，返回版本和文档数量，未就绪返回 503 |
| `GET /api/health` | 查询快照表，成功返回 `{"ok": true}` |

请求与响应结构见本机 [OpenAPI JSON](http://127.0.0.1:8765/openapi.json)。[SSE 接口](../server/app/api/streaming.py)以空行分隔事件，每条 `data` 包含一行 JSON。事件顺序和客户端取消策略见[流式通信](frontend.md#http-与-sse)。

## 数据与时效

1. 用户选择城市参考点，以当地日期和朝霞或晚霞确定拍摄事件。Astral 计算太阳位置。日出和日落的方位角从真北顺时针计算，按整数角度派生 16 方位名。参照[气象行业标准的 16 方位表](https://www.cma.gov.cn/zfxxgk/gknr/flfgbz/bz/202502/P020250219109685935378.pdf#page=22)，中文采用[香港天文台的方位写法](https://www.hko.gov.hk/sc/education/aviation-and-marine/aviation/00770-Sea-breeze-will-influence-aircraft-takeoff-and-landing-directions.html)。取离日出或日落最近的整点核对云量。时间统一展示为北京时间。
2. 每次有来源更新时保存新的 UUID 快照，包含今明两天四场预报、版本、参考网格和分来源的取数时间。上游取三天逐时数据，覆盖明晚日落后跨午夜的时段。入库时跳过 Pydantic 计算字段。生成一次完整响应时，每个场次的 GFS、ECMWF 各计算一次原始指数，四场共 8 次。分档、模式对比和拍摄建议复用本次结果，下一次输出按最新读数重算。首页仅展示今明两天参考拍摄时段尚未结束的场次，当前场次结束后自动切换到下一场。顶部展示本地预报的更新时间，详情中的参考起报来自 Open-Meteo 模式元数据，无法逐点确认实际版本。区域图按需获取，单独标注时间。
3. 同一进程内，普通查询与手动刷新按地点共享进行中的任务。每条 SSE 连接独立接收进度，一位用户关闭页面不会取消其他用户正在等待的结果。任务结束后释放，下一次查询重新检查[各来源的有效期](locations.md#预报更新策略)。
4. 云量按批次保留分层、趋势和方向信息，至少一个未结束场次要有完整分层。近地天气与空气质量按日期、早晚和字段合并。有效的 0% 能更新旧值，仅有凌晨读数的响应不能清除晚霞场次的雷暴。每个沿用字段保留自己的取数时间，满两小时移除。云量不可用时，内部记录保留有效近地与空气读数，只分配数据库内部主键。页面仅显示天文时间与近地天气，暂停指数估算、地图和助手问答。云量恢复后，按原时间判断哪些空气读数仍可使用。
5. 公开快照的数据或沿用标记发生变化时，追加新版本。仅标记变化时保留原取数时间。页面、地图与助手使用同一 ID 和截止时间，避免旧对话读到后来的预报。
6. 生产环境按[保留期](operations.md)分批清理预报快照。快照还在库中也要单独检查缓存时效、日期和算法版本。
7. 首页按所选模式独立判断云层条件。两种模式都保留原始读数。分级、样本半径及观测时段均需实拍验证。规则变更时同步更新 `VERSION` 和测试。
8. 参考拍摄时段按太阳中心几何高度计算，早晨从 −6° 到 +2°，傍晚反向。−6° 对应民用晨昏边界，+2° 是本站选取的低太阳高度参考值。时段用于安排拍摄，不代表一定有霞。
9. 光线时段独立于云量预报。按 Astral 文档中的太阳高度区间划分[蓝调时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.blue_hour)（−6° 至 −4°）和[金色时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.golden_hour)（−4° 至 +6°）。[本地计算](../server/app/domain/astronomy.py)关闭大气折射修正，用二分法求太阳中心穿过各高度的时刻。首页按时间顺序展示这两个时段，桌面端右栏常显风速、降水概率、雾和 PM2.5，窄屏可在光线时段旁展开「天气」查看。月升月落按北京时间自然日筛选，月亮高度和方位取日出或日落瞬间。均由 Astral 本地估算，不增加上游请求。

## 图表与指标

- 区域网格覆盖 3.5° 经度和 3° 纬度，包含 7 × 7 个格点。缩放和平移复用气象数据，按视野补取街道瓦片。首页与地图原点共用预报快照，区域图单独标注取数时间。每帧的 `places` 最多包含 40 个按当地日出日落时刻、方位和天气独立计算的地点预报。命中参考点时直接使用其读数，其他位置按网格插值。
- [区域数据](../server/app/infrastructure/atlas.py)复用同一批逐时云量，按场次的参考拍摄时段插值，为两个模式各生成一份火烧云指数场。地图展示 `glow`，与首页使用同一公式。首页默认展示 GFS，也可切换到 ECMWF。缺测按所选模式独立处理。
- [地图组件](../apps/web/src/components/map/MapInspector.vue)按需加载 Leaflet，以 Web Mercator 投影显示。[地图交互](../apps/web/src/composables/useMapInteractions.ts)管理缩放、临时机位和容器尺寸变化，组件负责绘制图层和标尺动画。地理底图与预报分层绘制。色带与选点共用按经纬度双线性插值的函数，有效格点权重不超过一半时留空。所选城市与周边参考点在一个格距内按反距离加权共同校正色带，保留其他原始格点值。[太阳方向线](../apps/web/src/utils/map/regionGrid.ts)按太阳初始方位沿大圆弧绘制，地图读数超出网格不外推。方向线不会触发新的气象请求。
- 地图只展示火烧云指数，右侧图层按钮可隐藏或恢复色带和气象图层。双线性插值时有效权重不超过一半的区域用灰纹表示。约 55 km 的采样间隔只适合观察区域趋势。逐时分层云量图取最近整点前后各两小时。该整点的两套低云量相差超过 15 个百分点时，在表下提示具体读数，缺测时不判断分歧。

### 火烧云指数算法

**火烧云指数用 0～100 表示云层显色潜力。** 例如，指数 70 表示达到「大烧」档，不代表有七成机会看到火烧云。GFS 和 ECMWF 分别计算，城市卡片和地图使用同一套规则。

#### 本地云层与远景云带

1. **估算可见云量。** 以最接近日出或日落的整点为中心，取前后各两小时的分层云量。每小时取中云和高云覆盖率的较大值，乘以低云未覆盖率。对这五个整点之间的云量做线性插值，求出参考拍摄时段内的平均值。
2. **降低短时峰值的影响。** 如果时段均值高于中心整点前、后一小时的平均值，扣除超出部分的 25%。再取调整后的均值和中心三个整点可见云量中的最小值，估计云况持续性。
3. **估算太阳方向的遮挡。** 沿日出或日落方位取约 60 km 和 150 km 两个格点。每小时取低云覆盖率与一半中云覆盖率中的较大值，再求拍摄时段均值。近点和远点的遮挡权重分别为 55% 和 45%。
4. **判断空气通透度。** 气溶胶光学厚度（AOD）、能见度、雾和降水概率可能反映同一次天气过程，只采用其中限制最强的一项。远景另受能见度限制，取本地通透度与「能见度 ÷ 30 km」中较小的值。

各项比例按 0～1 计算。高云空隙率取近、远两点高云未覆盖率的平均值。资料完整度等于两个遮挡点的有效比例乘以四项空气和天气数据的有效比例。

```text
光路通畅度 = 1 − 0.55 × 近点遮挡 − 0.45 × 远点遮挡
本地基础分 = 调整后的可见云量 × (0.25 + 0.75 × 光路通畅度) × 通透度
持续性加分 = 0.75 × (1 + 高云空隙率) × (持续性 × 光路通畅度 × 通透度)² × 资料完整度
远景分 = 0.15 × 近点可见云量 × (1 − 远点遮挡) × 本地低云未覆盖率 × 远景通透度
火烧云指数 = 按档位换算(max(本地基础分 + 持续性加分, 远景分))
```

本地和远景取较高的一项，避免重复计算同一片云。即使头顶无云，太阳方向的云带也可能显色。仅靠远景最高为 **33 · 小烧**。

#### 火烧云指数分档

地图先对格点数据插值，再按与城市卡片相同的规则换算指数。各档内线性换算，向下取整。

| 火烧云指数 | 档位 | 火烧云指数 | 档位 |
| ---: | --- | ---: | --- |
| 0 | 很低 | 60～69 | 中等烧到大烧 |
| 1～19 | 微微烧 | 70～79 | 大烧 |
| 20～39 | 小烧 | 80～89 | 典型大烧 |
| 40～49 | 小烧到中等烧 | 90～94 | 优质大烧 |
| 50～59 | 中等烧 | 95～100 | 世纪大烧 |

**缺测与分歧。** 拍摄时段缺少必要云量时显示「—」，辅助资料不全时标记「暂估」。若一套模式达到 70、另一套低于 20，卡片同时显示两套读数并提示分歧。

**适用范围。** [NOAA 霞色科普](https://www.atms.unca.edu/cgodfrey/cimms/html/metr2603/colors_sunset.htm)解释了云层受光和大气通透度对霞色的影响。[深圳晚霞观测研究](https://doi.org/10.1175/JAMC-D-25-0206.1)分析了晚霞与能见度、气溶胶等因素的关系。本站的采样距离、权重和分档均为经验设定，尚未用独立实拍样本校准。分层云量无法直接给出云底高度、云层厚度或机位前方的地形遮挡。

### 近地天气与拍摄建议

- 近地天气单独请求 [Open-Meteo 默认预报](https://open-meteo.com/en/docs)，与云量请求并行。能见度和雾取最近整点，天气代码 45、48 标记有雾。降水概率取日出或日落所在小时的结束整点，代表前一小时降水量超过 0.1 mm 的概率。数据缺失时保留空值，保留云量评分，按资料完整度调整火烧云指数加分。
- 服务端从同一份快照派生两套 `outlooks`。首页按所选模式取指数与拍摄建议。近期对话和本场条件按快照、场次和模式隔离。保持云层条件和火烧云指数独立，所选模式分层资料不足时标记缺测。复用日出或日落所在小时结束整点的 [Open-Meteo 天气代码](https://open-meteo.com/en/docs)，与降水概率对齐。该小时的大雨、强阵雨、雷暴、冻雨或强降雪提示「不宜出发」。其后云层不利时保留「条件不佳」。中雨、明显降雪、有雾、能见度不足 5 km 或降水概率达到 60% 时提示「谨慎出发」。小雨时提示关注太阳方向的云隙，降水概率仍用于判断拍摄时淋雨的风险。缺少降水类型时不反推雨势。
- 能见度不足 10 km、降水概率达到 40%、AOD 达到 0.5 或本地 PM2.5 达到 75 μg/m³ 时，原本「值得期待」的场次改为「可以关注」。能见度、降水概率、雾中任一缺失也会限制最高建议。AOD 和 PM2.5 只在有读数时参与。[空气质量接口](https://open-meteo.com/en/docs/air-quality-api)的 PM2.5 是近地时次值，AOD 表示整层大气。各项限制按最强一项判断，卡片最多列三项依据。这些是远景摄影经验线，未做实拍校准，不用于健康分级。
- PM2.5 与 AOD 共用 [CAMS Global 请求](https://open-meteo.com/en/docs/air-quality-api)，取与云量相同的有效整点。PM2.5 为近地细颗粒物预报浓度（μg/m³），并非监测站实况或 AQI。本地 PM2.5 只代表所选地点。两个变量独立校验单位和缺测，其中只有 AOD 参与火烧云指数评分。
- [地点目录与额度保护](locations.md)记录了按需加载和复用策略。冷启动取本地云量、近地天气、空气质量和太阳方向云量，共四组请求。完整快照命中时无需访问上游，区域图另计。

## 拍摄助手

[提问示例](../server/data/assistant/examples.json)一次返回，浏览器换批并保存回看记录。服务端通过匿名 Cookie 识别聊天会话。PostgreSQL 的 `shooting` 模式隔离框架表和助手业务数据，预报与知识库仍用各自的数据表。详见[上下文与记忆](agent.md#上下文与记忆)。

1. 路由校验场次并获取快照。[上下文模块](../server/app/agent/context.py)将[系统提示词](../server/app/agent/prompts/system.md)和本轮场次信息组成系统消息。服务端恢复的拍摄条件按用户消息处理。
2. 用户明确表达长期偏好时，助手当轮调用 `edit_memory`。历史即将超出窗口或预算时，再根据[记忆提取规则](../server/app/agent/prompts/memory.md)压缩本场条件并补齐缺失的偏好。新增或复述本场条件时保留本轮问答。改口或确认遗忘后，后续提问跳过可能含有旧条件的记录，浏览器仍可回看。
3. [问答图](../server/app/agent/runner.py)最多允许两轮工具调用、合计四次。预报工具读取当前快照，周边查询优先复用同一快照的区域图，缺失时按额度合并请求。查询结果交回模型，工具步骤和正文通过 SSE 推送。推流开始后发生错误时发送 `error` 事件。

## 知识库与检索增强问答

[知识库模块](../server/app/agent/rag/)离线解析 Markdown、纯文本及原生文本 PDF，通过独立命令入库和发布。助手在模型调用前固定检索并筛选资料，网页展示检索轨迹、引用摘录和出处。预报数值由快照工具提供，资料用于解释指标、拍摄原理和器材操作。

[完整 RAG 方案](rag.md)记录资料范围、入库与检索流程、版本管理和上线验收。涉及这些决策的变更统一维护在该文档。
