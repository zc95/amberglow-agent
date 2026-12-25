# 架构与决策

一个仓库维护两个构建单元。Vue 客户端通过同源 `/api` 访问 FastAPI，开发时由 Vite 代理。部署时可用独立静态服务器，也可设置 `STATIC_DIR` 由 FastAPI 托管构建产物。地图的街道瓦片由浏览器直接向 OpenStreetMap 请求。

```mermaid
flowchart LR
    W[Vue 3 与 Pinia] --> H[FastAPI 路由]
    H --> F[预报服务]
    H --> A[提问示例与聊天占位路由]
    H --> L[地点目录与分区底图]
    F --> D[天文计算与预报分级]
    F --> P[(预报快照)]
    F --> O[Open-Meteo]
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
| API 与类型 | `api/http.ts` 统一处理请求、错误和流解析。按 areas、maps、forecast、assistant 拆分调用。`types/api.ts` 描述客户端使用的数据结构 |
| 样式与测试 | 组件专属样式随组件维护。全局样式由 `styles/main.css` 按顺序引入。Vitest 用例与被测模块相邻，用户流程放到 `apps/web/e2e/` |

这些目录是项目约定。组件、组合式函数和状态命名参考 [Vue 组件命名](https://vuejs.org/style-guide/rules-essential.html#use-multi-word-component-names)、[Vue 组合式函数](https://vuejs.org/guide/reusability/composables.html)和 [Pinia 定义 Store](https://pinia.vuejs.org/core-concepts/)。[TypeScript 大小写检查](https://www.typescriptlang.org/tsconfig/forceConsistentCasingInFileNames.html)用于发现跨平台导入路径问题。

### 服务端

Python 模块和函数使用 `snake_case`，类使用 `CapWords`，模块级常量使用大写下划线。命名参考 [PEP 8](https://peps.python.org/pep-0008/#naming-conventions)，路由组织参考 [FastAPI 多文件应用](https://fastapi.tiangolo.com/tutorial/bigger-applications/)。

| 入口 | 责任 |
| --- | --- |
| [路由总表](../server/app/api/router.py) | 每个 `api/routes/` 模块导出 `router`，统一挂载到 `/api`。`schemas/` 按业务维护请求与响应结构 |
| [预报服务](../server/app/services/forecast.py) | 合并并发请求、判断来源时效、决定是否复用快照。`domain/` 持有天文计算和分级，`infrastructure/` 处理外部预报、批次和格点 |
| [聊天路由](../server/app/api/routes/chat.py) | 返回提问示例，保留聊天请求校验 |
| [快照读写](../server/app/db/snapshots.py) | `models.py` 定义持久化模型，`session.py` 提供异步数据库会话，`snapshots.py` 集中处理预报快照查询和保存 |

修改跨端字段时，同时检查服务端 schema、前端类型和相应测试。流式接口还要验证进度、最终结果、取消和异常事件，OpenAPI 不能完整反映事件顺序。

[地图接口](../server/app/api/routes/maps.py)集中管理静态分区和动态预报图层。地点和底图共用 [JSON 压缩与缓存校验](../server/app/api/responses.py)，全局访问控制由 [HTTP 中间件](../server/app/api/middleware.py)处理。

## 外部接口

| 接口 | 契约 |
| --- | --- |
| `GET /api/areas` | 城市目录，含上级编码、选择权限、预报标识、拼音和参考坐标。支持 gzip 与 ETag，前端构建无需读取后端文件 |
| `GET /api/forecast/{city}` | 采用地点目录中的六位编码，兼容唯一名称和原三城键，重名需指定编码。可传 `refresh=true`。通过 SSE 推送进度，最后返回快照与 live、cache、stale、unavailable 四种状态之一 |
| `GET /api/maps/base/{x}/{y}` | Natural Earth 底图分区。经纬度分别除以 5 向下取整，按 x、y 请求。支持 gzip 与 ETag，缺少分区时返回 404，不调用气象服务 |
| `GET /api/maps/{snapshot_id}` | 按当天快照获取区域云量和鲜艳度，每次返回三天六场的图层，失效返回 404，取数失败返回 503 |
| `GET /api/chat/examples` | 必传 city 与 period（morning 或 evening）。返回按展示顺序排列的 topic、label 和 question，无需预报快照 |
| `POST /api/chat` | [请求结构](../server/app/schemas/chat.py)保留快照、日期、场次、预报模式、1–100 字问题和最多三轮历史。参数错误返回 422，合法请求暂时返回 501，不调用模型 |
| `GET /api/health` | 查询快照表，成功返回 `{"ok": true}` |

请求与响应结构见本机 [OpenAPI JSON](http://127.0.0.1:8765/openapi.json)。

## 数据与时效

1. 用户选择城市参考点，以当地日期和朝霞或晚霞确定拍摄事件。Astral 计算太阳位置。日出和日落的方位角从真北顺时针计算，按整数角度派生 16 方位名，旧快照也按角度重新显示。参照[气象行业标准的 16 方位表](https://www.cma.gov.cn/zfxxgk/gknr/flfgbz/bz/202502/P020250219109685935378.pdf#page=22)，中文采用[香港天文台的方位写法](https://www.hko.gov.hk/sc/education/aviation-and-marine/aviation/00770-Sea-breeze-will-influence-aircraft-takeoff-and-landing-directions.html)。取离日出或日落最近的整点核对云量。时间统一展示为北京时间。
2. 每次有来源更新时保存新的 UUID 快照，包含三天六场预报、版本、参考网格和分来源的取数时间。首页仅展示今明两天参考拍摄时段尚未结束的场次，当前场次结束后自动切换到下一场。恢复会话时跳过旧版后天场次。顶部展示本地预报的更新时间，详情中的参考起报来自 Open-Meteo 模式元数据，无法逐点确认实际版本。区域图按需获取，单独标注时间。
3. 同地点并发取数合并，普通查询和刷新共用[批次缓存](locations.md#预报更新策略)。云量获取失败时最多回用当天两小时内的快照并提示。仅辅助来源刷新失败时提示沿用旧预报，等待一分钟再试。无可用快照时保留天文时间，禁用分析。
4. 首页按所选模式独立判断云层条件。两种模式都保留原始读数。旧版未指定模式的接口保留低云差超过 15 个百分点的分歧检查。分级、样本半径及观测时段均需实拍验证。规则变更时同步更新 `VERSION` 和测试。
5. 参考拍摄时段按太阳中心几何高度计算，早晨从 −6° 到 +2°，傍晚反向。−6° 对应民用晨昏边界，+2° 是本站选取的低太阳高度参考值。时段用于安排拍摄，不代表一定有霞。
6. 光线时段独立于云量预报。按 Astral 文档中的太阳高度区间划分[蓝调时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.blue_hour)（−6° 至 −4°）和[金色时刻](https://astral.readthedocs.io/en/latest/package.html#astral.sun.golden_hour)（−4° 至 +6°）。[本地计算](../server/app/domain/astronomy.py)关闭大气折射修正，用二分法求太阳中心穿过各高度的时刻。首页按时间顺序展示这两个时段，桌面端右栏常显风速、降水概率、雾和 PM2.5，窄屏可在光线时段旁展开「天气」查看。月升月落按北京时间自然日筛选，月亮高度和方位取日出或日落瞬间。均由 Astral 本地估算，不增加上游请求。

## 图表与指标

- 区域网格覆盖 3.5° 经度和 3° 纬度，7 × 7 个格点按统一经纬度对齐。选点标记可偏离中心格。首页使用地点参考坐标，地图使用格点插值，读数可能不同。区域图单独标注取数时间。
- [区域数据](../server/app/infrastructure/atlas.py)复用同一批逐时云量，按每场前后一小时与中心整点 1∶2∶1 加权，为两个模式各生成一份鲜艳度场。旧字段 `fire` 保留兼容，地图只展示 `glow`，与首页使用同一公式。首页默认展示 GFS，也可切换到 ECMWF。缺测按所选模式独立处理。
- [地图组件](../apps/web/src/components/map/MapInspector.vue)按需加载 Leaflet，以 Web Mercator 投影显示。[地图交互](../apps/web/src/composables/useMapInteractions.ts)管理缩放、临时机位和容器尺寸变化，组件负责绘制图层和标尺动画。地理底图与预报分层绘制。色带与选点共用按经纬度双线性插值的函数，有效格点权重不超过一半时留空。城市参考点直接使用当前模式的本地鲜艳度，向外一个格距内按距离平滑过渡，保留其他原始格点值。[太阳方向线](../apps/web/src/utils/map/regionGrid.ts)按太阳初始方位沿大圆弧绘制，地图读数超出网格不外推。方向线不会触发新的气象请求。
- 地图只展示火烧云鲜艳度，右侧图层按钮可隐藏或恢复色带和气象图层。双线性插值时有效权重不超过一半的区域用灰纹表示。约 55 km 的采样间隔只适合观察区域趋势。逐时分层云量图取最近整点前后各两小时。该整点的两套低云量相差超过 15 个百分点时，在表下提示具体读数，缺测时不判断分歧。
- 火烧云鲜艳度为本站自定义的 0～2.5 显色潜力，与 0～100 的云层条件评分分开。城市和区域格点共用 [weighted_vividness](../server/app/domain/forecast.py)，顶部、主卡和选点按三位小数分档。以下权重为经验值，尚未用实拍校准。
  1. 每个时次取中云和高云覆盖率的较大值乘以低云未覆盖率。参考整点及前后各一小时按 1∶2∶1 加权得到 B，三者最小值为 S，表示云况持续性，不代表实际显色时长。任一必要云量缺失时不评分。
  2. 沿场次太阳方位向外约 60 和 150 公里，分别取最近格点的低云覆盖率与一半中云覆盖率的较大值。两者按 55% 和 45% 加权后从 1 中扣除，得到通畅度 C。霞图共用中心城市的时刻和方位，各格点单独采样，边缘向图外延伸。未模拟云的高度、地形或真实光路。
  3. 通透度限制 A 取以下各项的最小值，最高为 1。AOD 项为 `1 / (1 + 2 × max(0, AOD − 0.2)²)`，能见度项为视程除以 15 公里，有雾时上限为 0.25，降水项为 `1 − 0.6 × 降水概率²`。概率与覆盖率均用 0～1 表示。
  4. 基础分为 `B × (0.25 + 0.75 × C) × A`。仅在近远遮挡、AOD、视程、雾和降水概率齐全时，增加 `1.5 × S² × (C × A)²`。缺失的限制项不扣分，资料不全时基础估计仍可能偏高。
- 参考量表按下限分档，0 很低、0.001 微微烧、0.05 小烧、0.2 小烧到中等烧、0.4 中等烧、0.6 中等烧到大烧、0.8 大烧、1 典型大烧、1.5 优质大烧、2 世纪大烧。服务端随快照保存分档表 `vividness_bands`、各模式全称 `vividness` 和简称 `vividness_short`。顶部、主卡直接读取简称，地图选点插值后按快照查表。两个过渡档简写为「小到中烧」和「中到大烧」，指标说明保留全称。
- 近地天气单独请求 [Open-Meteo 默认预报](https://open-meteo.com/en/docs)，与云量请求并行。能见度和雾取最近整点，天气代码 45、48 标记有雾。降水概率取日出或日落所在小时的结束整点，代表前一小时降水量超过 0.1 mm 的概率。数据缺失时保留空值，保留云量评分，鲜艳度仅计算基础分。
- 服务端从同一份快照派生两套 `outlooks`。首页按所选模式取指数与拍摄建议。对话上下文按快照、场次和模式隔离。保持云层条件和鲜艳度独立，所选模式分层资料不足时标记缺测。复用日出或日落所在小时结束整点的 [Open-Meteo 天气代码](https://open-meteo.com/en/docs)，与降水概率对齐。该小时的大雨、强阵雨、雷暴、冻雨或强降雪提示「不宜出发」。其后云层不利时保留「条件不佳」。中雨、明显降雪、有雾、能见度不足 5 km 或降水概率达到 60% 时提示「谨慎出发」。小雨时提示关注太阳方向的云隙，降水概率仍用于判断拍摄时淋雨的风险。旧快照缺失降水类型时不反推雨势。
- 能见度不足 10 km、降水概率达到 40%、AOD 达到 0.5 或本地 PM2.5 达到 75 μg/m³ 时，原本「值得期待」的场次改为「可以关注」。能见度、降水概率、雾中任一缺失也会限制最高建议。AOD 和 PM2.5 只在有读数时参与。[空气质量接口](https://open-meteo.com/en/docs/air-quality-api)的 PM2.5 是近地时次值，AOD 表示整层大气。各项限制按最强一项判断，卡片最多列三项依据。这些是远景摄影经验线，未做实拍校准，不用于健康分级。
- PM2.5 与 AOD 共用 [CAMS Global 请求](https://open-meteo.com/en/docs/air-quality-api)，取与云量相同的有效整点。PM2.5 为近地细颗粒物预报浓度（μg/m³），并非监测站实况或 AQI。太阳方位相邻格的 PM2.5 数据只代表采样点，不能代表整条光路。两个变量独立校验单位和缺测，其中只有 AOD 参与鲜艳度评分。
- [地点目录与额度保护](locations.md)记录了按需加载和复用策略。冷启动取本地云量、近地天气、空气质量和太阳方向云量，共四组请求。完整快照命中时无需访问上游，区域图另计。

## 拍摄助手

[示例接口](../server/app/api/routes/chat.py)根据目录名称和早晚时段填充[问题模板](../server/data/chat_examples.json)。前端在地点或早晚时段变化时请求，换批在浏览器内完成。加载失败不阻塞预报和输入框。

浏览器按地点、日期和时段保存历史对话，切换场次、快照或模式时卸载旧面板。提交新问题会收到开发中提示，浏览器保留草稿。原始[摄影气象知识卡](../server/data/photography_weather.md)仅作资料留存。
