# 朝晚霞预报与拍摄助手

**面向风光摄影的朝霞、晚霞预报与拍摄助手。** 出发前对比两套天气预报，在地图上沿日出或日落方向查看云况，再结合光线时段、能见度和风速决定去哪拍、几点到、怎么拍。

[快速启动](#快速启动) · [开发与测试](#开发与测试) · [容器部署](#容器部署)　｜　[桌面预览](docs/screenshots/web/desktop-2880x2490.png) · [手机预览](docs/screenshots/web/mobile-1206x4860.png)

当前提供 `web` 版本，支持桌面和手机浏览器。`miniprogram`、`ios` 和 `android` 在规划中。

## 核心功能

| 模块 | 功能 | 核心技术与实现思路 |
| --- | --- | --- |
| 地点与场次 | 按省市区县选择地点，支持中文、拼音和首字母搜索。切换今明两天的朝霞、晚霞。 | 浏览器在本地建立地点索引，输入时无需请求天气接口。按北京时间自动隐藏已结束的场次。 |
| 霞光预报 | 切换 GFS 与 ECMWF，查看火烧云鲜艳度、逐时分层云量和低云分歧。 | 两套模式分别根据中高云量和低云遮挡估算显色潜力。以最接近日出或日落的整点为中心，按 1∶2∶1 加权计算三个时次的[鲜艳度](docs/architecture.md#图表与指标)。 |
| 拍摄建议 | 展示出行建议、判断依据及可能影响远景的天气条件。 | 结合霞光预报、能见度、降水、雾、气溶胶光学厚度（AOD）和 PM2.5，按影响最强的条件调整建议，避免重复扣分。 |
| 光线时刻 | 展示日出日落时间、太阳方位、参考拍摄时段、金色时刻和蓝调时刻。 | 根据地点、日期和太阳高度角计算各时段的起止时间。时间轴按实际时长绘制，标出日出或日落的位置。 |
| 火烧云地图 | 缩放地图、点选临时机位，查看预估鲜艳度、太阳方向和距离标尺。 | 对 7 × 7 区域格点做双线性插值，结合城市参考点校正局部读数。点选机位只更新地图，保留主卡的预报地点。 |
| 拍摄助手 | 解读当前预报、对比周边城市的霞光条件，回答摄影气象、器材和曝光参数问题，支持多轮追问与来源回看。 | 用预报快照限定场次和模式，通过 LangGraph 调度只读工具。知识类问题采用关键词与向量混合检索，重排后核对引用。 |

> **读数说明**　鲜艳度取值为 0 到 1，表示云层显色潜力，不代表发生概率。该指标尚未用独立实拍样本校准。地图放大后，气象数据的空间分辨率保持不变。

### 数据来源与限制

应用通过 [Open-Meteo](https://open-meteo.com/) 获取 GFS 和 ECMWF IFS 的云量与风速预报。AOD 和 PM2.5 来自 [CAMS Global](https://open-meteo.com/en/docs/air-quality-api)。街道瓦片来自 [OpenStreetMap](https://www.openstreetmap.org/copyright)，本地分区底图来自 [Natural Earth](https://www.naturalearthdata.com/)。

当前面向个人和小范围使用。地图展示预报数据，未接入卫星实况。临行前请结合现场云况、地形和遮挡判断。公开部署前请核对[数据服务条款、瓦片政策与请求额度](docs/locations.md#地图操作与数据来源)。

## 技术实现

### Web 与地图

| 模块 | 技术 | 在项目中的用途 |
| --- | --- | --- |
| [页面与状态](apps/web/src/views/forecast/index.vue) | Vue 3、TypeScript、Vite、Vue Router、Pinia | 按页面组合业务组件，统一管理地点、场次和模式，让卡片、地图与对话同步切换。 |
| [交互地图](apps/web/src/components/map) | Leaflet、Canvas、D3 Contour、SunCalc | 处理坐标投影和触摸手势，绘制插值色带与等值线，在浏览器中计算临时机位的太阳方向。 |
| [请求与交互](apps/web/src/api) | Fetch、ReadableStream、SSE、AbortController | 逐步显示预报与助手的执行状态。切换场次时终止旧连接，避免迟到的结果进入新会话。 |

### 后端与数据

| 模块 | 技术 | 在项目中的用途 |
| --- | --- | --- |
| [HTTP 接口](server/app/api) | Python、FastAPI、Uvicorn、Pydantic | 校验地点、快照和问答请求。普通查询返回 JSON，评估与问答通过 SSE 返回进度和最终结果。 |
| [气象接入](server/app/infrastructure) | HTTPX、asyncio、Open-Meteo | 并发获取独立来源，按预报批次和有效期复用结果，合并重复请求，控制上游用量。 |
| [天文与预报](server/app/domain) | Astral、Python 领域规则 | 按日期和坐标计算太阳位置与光线时段，分别计算两套模式的鲜艳度和拍摄建议。 |
| [快照存储](server/app/db) | SQLAlchemy 2、Alembic、SQLite、PostgreSQL | 用快照 ID 关联预报、地图和问答。开发环境使用 aiosqlite，生产环境通过 Psycopg 3 连接 PostgreSQL。 |

### Agent 与知识检索

| 模块 | 技术 | 在项目中的用途 |
| --- | --- | --- |
| [任务编排](server/app/agent/graph.py) | LangGraph、LangChain、DeepSeek | 把动作规划和只读工具执行分开。模型可用时辅助理解复杂问题，失败时回退到本地规则。 |
| [策略与校验](server/app/agent/contracts.py) | Pydantic、PyYAML、[提示词文件](server/prompts) | 校验模型返回的 JSON、允许的动作与引用编号。回答范围和示例由[助手配置](server/config/agent.yaml)管理。 |
| [混合检索](server/app/rag/retrieval.py) | jieba、BM25、BGE、NumPy、RRF | 同时匹配专业术语和口语表达，用倒数排名融合合并两路候选。当前知识库在内存中做精确向量检索。 |
| [本地推理](server/app/rag/bge.py) | ONNX Runtime、Tokenizers | 在 CPU 上运行量化的 `bge-small-zh-v1.5` 编码器和 `bge-reranker-base` 重排器，无需单独部署向量数据库。 |

### 拍摄助手工作流

助手以用户正在查看的预报快照为依据。展开回答上方的耗时记录，可以查看本轮使用的工具、知识来源和降级情况。

| 可以这样问 | 助手如何处理 |
| --- | --- |
| 「蓝调时刻几点？」 | 直接读取本场光线时段，无需调用模型。 |
| 「深圳周边城市的晚霞怎么样？」 | 复用当前场次和模式的地图格点，按距离选取最多四座有数据的邻市，再按鲜艳度插值从高到低排列。追问「其他城市呢」时排除近期已展示的城市。 |
| 「AOD 会影响霞光吗？」 | 从[摄影气象知识卡](server/data/photography_weather.md)检索证据，核对候选卡编号并附上来源。模型不可用时可直接引用匹配的知识卡。 |
| 「那几点拍？」 | 结合上轮话题识别要查询的场次。即使在朝霞页面追问晚霞，也能沿用对话中的晚霞场次。 |

每轮先生成一次计划，再依次执行最多三个只读动作。气象数值来自服务端快照或工具查询。模型不能指定任意请求地址或写入数据库。参见[工作流与回答边界](docs/architecture.md#agent-的边界)。

**对话与费用**　对话保存在当前浏览器。调用模型时，服务端按需发送相关预报字段、候选知识卡和最多三轮同场次、同快照、同模式的问答摘要。每次提问最多 100 字，回答正文最多 180 字。取消已发出的模型请求仍可能计费。

### 检索评测

以下结果来自[本地评测集](server/evals)。主集包含 24 个有答案的问题和 8 个无关问题。

| 主集检索方案 | 首条命中 | 前三命中 | 无关问题误召 |
| --- | ---: | ---: | ---: |
| BM25 | 15/24 | 20/24 | 3/8 |
| BGE 向量 | 20/24 | 24/24 | 8/8 |
| RRF 融合 | 21/24 | 24/24 | 8/8 |
| 重排与筛选 | 22/24 | 22/24 | 0/8 |

重排和筛选排除了主集的 8 个无关问题，也漏掉了两个原本进入前三的正确答案。在另外 16 条扩展样本中，首条命中 7/10，无关问题误召 1/6。以上结果只衡量知识检索，不能推算最终回答正确率或天气预报准确率。[查看评测方法和局限](docs/architecture.md#检索评测)

## 运行与开发

### 快速启动

在 macOS 或 Linux 上准备 Python 3.13、Node.js 24 或 26、npm 和 Make。默认使用 SQLite，无需配置 DeepSeek 密钥。克隆仓库后，在项目根目录执行以下命令。

```sh
make install
make start
```

打开 [本地首页](http://127.0.0.1:8765/)。首次安装会下载约 313 MiB 的检索模型和分词器，并在缺少 `.env` 时从[模板](.env.example)创建配置。启动时自动构建前端并执行数据库迁移。

如需模型辅助规划和生成摄影建议，在根目录 `.env` 中设置 `DEEPSEEK_API_KEY` 后重启服务。浏览预报和切换提问示例不会调用模型。

[健康检查](http://127.0.0.1:8765/api/health) · [本地 OpenAPI](http://127.0.0.1:8765/openapi.json) · [环境变量](docs/operations.md#环境配置)

### 开发与测试

需要热更新时，按[开发指南](docs/development.md#分别启动前后端)分别启动 FastAPI 和 Vite。以下命令均在仓库根目录运行。

| 命令 | 用途 |
| --- | --- |
| `make test` | 运行 pytest 和 Vitest |
| `make check` | 运行测试、类型检查、生产构建、Ruff 和 Prettier |
| `make eval-rag` | 复现[检索评测](#检索评测)，不调用 DeepSeek |
| `BASE_URL=http://127.0.0.1:18763 make e2e` | 先启动[隔离测试服务](docs/development.md#用隔离数据跑浏览器测试)，再运行 Playwright |

[GitHub Actions](.github/workflows/check.yml) 在推送和拉取请求时执行上述检查，并验证数据库迁移与容器健康状态。

### 容器部署

[Docker Compose](compose.yaml) 同时启动应用和 PostgreSQL 17。部署前按[部署手册](docs/operations.md#容器部署)设置独立的 `ACCESS_PASSWORD` 和 `POSTGRES_PASSWORD`。如本地服务正在使用 8765 端口，请先停止它。

```sh
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
```

默认只监听本机地址。对外提供服务时，请配置 HTTPS 反向代理并关闭 SSE 响应缓冲。
