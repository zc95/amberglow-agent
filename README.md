# AmberGlow · 朝晚霞预报与拍摄助手

**面向风光摄影的朝霞、晚霞预报与拍摄助手。** 出发前对比两套天气预报，在地图上沿日出或日落方向查看云况，再结合光线时段、能见度和风速决定去哪拍、几点到、怎么拍。

[快速启动](#快速启动) · [开发与测试](#开发与测试) · [容器部署](#容器部署)　｜　[桌面预览](docs/screenshots/web/desktop-2880x2490.png) · [手机预览](docs/screenshots/web/mobile-1206x4860.png)

支持桌面和手机浏览器。已在本机 Docker 环境通过受控 HTTPS 验收，移动端使用 Chromium 模拟。

[系统架构](docs/architecture.md) · [问答与记忆](docs/agent.md) · [摄影知识库](docs/rag.md) · [前端交互](docs/frontend.md) · [评估结果](docs/evaluation.md)

> 在根目录 `.env` 中设置 `DEEPSEEK_API_KEY` 并重启后端即可启用拍摄助手。未配置密钥时，预报、地图和提问示例仍可使用。

## 体验拍摄助手

在完整环境中选好城市和场次，试试下面三个问题。

- 「理光 GR IV 完全按下快拍和半按快门有什么区别？」点开引用编号，核对手册原文和页码。
- 「比较周边三个地点的火烧云指数。」点卡片里的「看地图」定位地点，主预报城市保持不变。
- 「帮我切换到另一种预报模式。」检查目标场次和模式，确认后页面才切换。

## 核心功能

| 模块 | 功能 | 核心技术与实现思路 |
| --- | --- | --- |
| 地点与场次 | 按省市区县选择地点，支持中文、拼音和首字母搜索。切换今明两天的朝霞、晚霞。 | 浏览器在本地建立地点索引，输入时无需请求天气接口。按北京时间自动隐藏已结束的场次。 |
| 霞光预报 | 切换 GFS 与 ECMWF，查看火烧云指数、逐时分层云量和模式分歧。 | 两套模式分别结合拍摄时段内的云量、太阳方向遮挡、气溶胶和近地天气，估算[火烧云指数](docs/architecture.md#火烧云指数算法)。 |
| 拍摄建议 | 展示出行建议、判断依据及可能影响远景的天气条件。 | 结合霞光预报、能见度、降水、雾、气溶胶光学厚度（AOD）和 PM2.5，按影响最强的条件调整建议，避免重复扣分。 |
| 光线时刻 | 展示日出日落时间、太阳方位、参考拍摄时段、金色时刻和蓝调时刻。 | 根据地点、日期和太阳高度角计算各时段的起止时间。时间轴按实际时长绘制，标出日出或日落的位置。 |
| 火烧云地图 | 缩放地图、点选临时机位，查看火烧云指数、太阳方向和距离标尺。 | 对 7 × 7 区域格点做双线性插值，融合最多 40 个周边地点的独立预报。点击带指数的地名查看当地读数。点选机位只更新地图，保留主卡的预报地点。 |
| 拍摄助手 | 查询场次预报、比较周边指数，结合器材和拍摄目标连续追问。 | [拍摄助手](server/app/agent/)按需调用工具，通过 SSE 返回进度和回答。浏览器保留本地回看记录，PostgreSQL 保存[长短期记忆](docs/agent.md#上下文与记忆)。点击对比卡片可在地图标注地点，切换预报需用户确认。 |

> **读数说明**　火烧云指数范围为 0～100，表示云层显色潜力，不代表发生概率。该指标尚未用独立实拍样本校准。城市周边的基础格点的南北间距约 55 公里，街道级读数为插值估算。

### 数据来源与限制

应用通过 [Open-Meteo](https://open-meteo.com/) 获取 GFS 和 ECMWF IFS 的云量与风速预报。AOD 和 PM2.5 来自 [CAMS Global](https://open-meteo.com/en/docs/air-quality-api)。街道瓦片来自 [OpenStreetMap](https://www.openstreetmap.org/copyright)，本地分区底图来自 [Natural Earth](https://www.naturalearthdata.com/)。

当前面向个人和小范围使用。地图展示预报数据，未接入卫星实况。临行前请结合现场云况、地形和遮挡判断。公开部署前请核对[数据服务条款、瓦片政策与请求额度](docs/locations.md#地图操作与数据来源)。

## 技术实现

### Web 与地图

| 模块 | 技术 | 在项目中的用途 |
| --- | --- | --- |
| 页面与状态 | Vue 3、TypeScript、Vite、Vue Router、Pinia | 按页面组合业务组件，统一管理地点、场次和模式，让卡片、地图与对话同步切换。 |
| 交互地图 | Leaflet、Canvas、D3 Contour、SunCalc | 处理坐标投影和触摸手势，绘制插值色带与等值线，在浏览器中计算临时机位的太阳方向。 |
| 请求与交互 | Axios、@microsoft/fetch-event-source、AbortController | 首段正文立即显示，后续按动画帧合并。切换场次时取消旧连接，避免迟到的内容串入新会话。 |

### 后端与数据

| 模块 | 技术 | 在项目中的用途 |
| --- | --- | --- |
| HTTP 接口 | Python、FastAPI、Uvicorn、Pydantic | 校验地点、快照和问答请求。地点和地图查询返回 JSON，预报和问答通过 SSE 返回进度和最终结果。 |
| 拍摄助手 | LangChain、LangGraph、DeepSeek、Function Calling | 按快照、日期、早晚和模式隔离上下文，按需提取拍摄条件，支持更新和遗忘。 |
| 摄影知识库 | FastEmbed、pgvector、BM25、RRF | 摄影文章与手册按版本入库。每轮先并行检索向量和关键词，再融合排名。可选交叉编码器重排，引用定位到章节或 PDF 页码。 |
| 运行控制 | FastAPI 中间件、PostgreSQL、结构化日志 | 请求 ID 关联检索、工具与模型用量。限制并发、频率与每日预算，分别检查天气服务和知识库。 |
| 气象接入 | HTTPX、asyncio、Open-Meteo | 并发获取独立来源，按预报批次和有效期复用结果，合并重复请求，控制上游用量。 |
| 天文与预报 | Astral、Python 领域规则 | 按日期和坐标计算太阳位置与光线时段，分别计算两套模式的火烧云指数和拍摄建议。 |
| 快照存储 | SQLAlchemy 2、Alembic、SQLite、PostgreSQL | 用快照 ID 关联预报、地图和问答。开发环境使用 aiosqlite，生产环境通过 Psycopg 3 连接 PostgreSQL。 |

## 运行与开发

### 快速启动

在 macOS 或 Linux 上准备 Python 3.13、Node.js 24 或 26、npm 和 Make。默认 SQLite 支持预报与无状态问答。完整助手需按[运行说明](docs/operations.md)配置 PostgreSQL、pgvector 和模型密钥。克隆仓库后，在项目根目录执行以下命令。

```sh
make install
make start
```

打开 [本地首页](http://127.0.0.1:8765/)。首次安装会在缺少 `.env` 时从[模板](.env.example)创建配置。启动时自动构建前端并执行数据库迁移。

[健康检查](http://127.0.0.1:8765/api/health) · [本地 OpenAPI](http://127.0.0.1:8765/openapi.json) · [环境变量](docs/operations.md#环境配置)

### 开发与测试

需要热更新时，按[开发指南](docs/development.md#分别启动前后端)分别启动 FastAPI 和 Vite。以下命令均在仓库根目录运行。

| 命令 | 用途 |
| --- | --- |
| `make test` | 运行 pytest 和 Vitest |
| `make check` | 运行测试、类型检查、生产构建、Ruff 和 Prettier |
| `BASE_URL=http://127.0.0.1:18763 make e2e` | 先启动[隔离测试服务](docs/development.md#用隔离数据跑浏览器测试)，再运行 Playwright |

[GitHub Actions](.github/workflows/check.yml) 在推送和拉取请求时执行上述检查，并验证数据库迁移与容器健康状态。

### 容器部署

[Docker Compose](compose.yaml) 同时启动应用和 PostgreSQL 17。部署前按[部署手册](docs/operations.md#容器部署)设置独立的 `ACCESS_PASSWORD` 和 `POSTGRES_PASSWORD`。如本地服务正在使用 8765 端口，可在 `.env` 中另设 `APP_PORT`。

```sh
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
```

默认只监听本机地址。生产模式的匿名会话需要 HTTPS。按[代理与知识库部署步骤](docs/operations.md#用-compose-验收-https-与知识库)配置证书、导入并发布资料。服务健康检查通过后，单独访问 `/api/health/knowledge` 核对发布版本和模型缓存。

## 验收结果

本机容器用 24 道固定题测试检索。重排让前三条命中指定原文的题数从 21 提升到 24，两次测试的检索耗时中位数分别从 6.7 毫秒增至 1.74 秒、从 10.6 毫秒增至 3.16 秒，因此默认关闭。在增加天气读数校验、收紧评分规则前，15 道问题做了两轮真实模型回归，30 次均通过当时的检查。服务端首段正文耗时中位数约 0.77 秒，完整回答约 1.36 秒。样本、测量范围和限制见[评估记录](docs/evaluation.md#固定题回归)。
