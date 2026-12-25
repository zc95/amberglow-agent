# 本地开发与测试

先按[快速启动](../README.md#快速启动)安装依赖。如已运行 `make start`，先停止该服务以释放 8765 端口。

## 分别启动前后端

在仓库根目录执行 `make migrate`，再分别运行以下命令。Vite 代理同源的 `/api` 请求。

```sh
server/.venv/bin/uvicorn --app-dir server app.main:app --reload --reload-dir server --port 8765
# 另一个终端
npm --prefix apps/web run dev
```

## 测试命令

| 命令 | 检查内容 |
| --- | --- |
| `make check` | pytest、Vitest、TypeScript 类型检查、生产构建、Ruff 和 Prettier |
| `make models` | 下载缺失或损坏的模型并核对 SHA-256 |
| `make eval-rag` | 离线跑 48 条样本，比较旧版、BM25、向量召回、排名融合与最终结果 |
| `make e2e` | 已启动服务上的 Chrome 操作测试，覆盖 360、390、768、1280、1440 像素。可用 BASE_URL 指定目标地址 |
| `server/.venv/bin/alembic -c server/alembic.ini check` | ORM 与当前数据库结构是否一致 |
| `PYTHONPATH=server server/.venv/bin/python -m scripts.smoke_model` | **会调用一次付费模型**，检查真实预报、模型选取工具和方向补查。仅在显式需要时运行 |

[CI](../.github/workflows/check.yml) 使用隔离数据跑浏览器测试，随后构建容器并检查 PostgreSQL 和访问保护。日常测试关闭模型密钥。浏览器测试在启用密钥的服务上自动跳过付费路径。

## 用隔离数据跑浏览器测试

安装本机 Chrome 后，在仓库根目录运行以下命令。测试服务使用 `.cache/ci.db` 和固定天气样本，禁用付费模型。另开终端运行 `BASE_URL=http://127.0.0.1:18763 make e2e`。

```sh
make build
(
  export DATABASE_URL=sqlite+aiosqlite:///./.cache/ci.db DEEPSEEK_API_KEY="" ENVIRONMENT=local ACCESS_PASSWORD=""
  make migrate && STATIC_DIR=apps/web/dist server/.venv/bin/uvicorn --app-dir server tests.browser_server:app --port 18763
)
```

连续运行整套测试前请重启隔离服务。问答接口在同一进程中每 60 秒最多接收 10 次请求，短时间内复跑可能触发限流。

## 代码入口

Python 虚拟环境在 `server/.venv/`，前端依赖在 `apps/web/node_modules/`。根目录的 `.cache/` 存放本地模型、预览入口、测试库和工具缓存。清理测试文件时请保留 `.cache/models/` 和 `.cache/preview-url`。

一个 Git 仓库，前后端独立构建。浏览器只通过 `/api` 读写业务数据。城市目录首次加载后在浏览器内索引，输入地名不会查询天气或调用模型。

| 功能 | 前端入口 | 后端入口 |
| --- | --- | --- |
| 预报与切换场次 | [预报页](../apps/web/src/views/forecast/index.vue) · [状态](../apps/web/src/stores/forecastStore.ts) | [预报接口](../server/app/api/routes/forecast.py) · [分级规则](../server/app/domain/forecast.py) · [光线时段](../server/app/domain/astronomy.py) |
| 地图选点 | [地图绘制](../apps/web/src/components/map/MapInspector.vue) · [选点与缩放](../apps/web/src/composables/useMapInteractions.ts) | [区域格点](../server/app/infrastructure/atlas.py) |
| 省市区县搜索 | [地点索引](../apps/web/src/utils/placeIndex.ts) | [城市目录接口](../server/app/api/routes/places.py) |
| 拍摄问答 | [流式请求](../apps/web/src/api/assistant.ts) · [会话](../apps/web/src/stores/conversationStore.ts) | [分析接口](../server/app/api/routes/analysis.py) · [问答事件](../server/app/services/analysis.py) · [工作流](../server/app/agent/graph.py) · [规划](../server/app/agent/planner.py) · [检索](../server/app/rag/retrieval.py) |

修改接口字段时，同步检查[后端结构](../server/app/schemas)、[前端类型](../apps/web/src/types/api.ts)和[请求封装](../apps/web/src/api)。前端构建不依赖后端源码。城市目录和 Natural Earth 分区底图分别从 `/api/places` 和 `/api/maps/base/{x}/{y}` 按需获取。详见[地理数据说明](locations.md)。

独立部署时，静态服务器托管 `apps/web/dist`，将同源 `/api/` 转发给后端，并关闭 SSE 响应缓冲。后端默认只提供 API。根目录 `make start` 和 Docker 镜像设置 `STATIC_DIR`，便于单服务部署。

## 调整助手回答范围与提问示例

编辑 [server/config/agent.yaml](../server/config/agent.yaml)。默认 `mode: photography` 支持摄影气象和 `topics` 中的摄影主题。切换到 `mode: weather_only` 可以只答摄影气象。

| 配置 | 修改方式 |
| --- | --- |
| `topics` | 增删主题及范围描述。删除 `editing` 就会关闭后期主题并隐藏相关示例 |
| `exclude`、`refusal` | 调整交给模型判断的范围说明和超范围提示 |
| `allow_general_advice` | 设为 `false` 后，摄影技巧仅依据已检索到的器材知识卡回答 |
| `examples` | 设置主题、标签和问题。Web 端会将 `{city}` 和 `{period}` 替换为当前地点和朝霞或晚霞。每轮首批按配置顺序展示前三条可用问题，后续随机展示，每批最多三条。整轮不重复，换批不发请求。点问题直接发送，有草稿时禁用 |
| `direction_lookup`、`model_tokens` | 控制助手的方向云量补查和单次模型输出预算 |

助手每次提问前检查配置和 [系统提示](../server/prompts/system.md)、[路由提示](../server/prompts/router.md) 的变动。运行中配置格式错误时沿用上一版并记录警告。首次启动需要有效配置。示例随预报返回，刷新页面可看到调整。Docker Compose 以只读方式挂载配置和提示词目录。
