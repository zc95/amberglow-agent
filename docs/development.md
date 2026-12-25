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
| `make e2e` | 已启动服务上的 Chrome 操作测试，覆盖 360、390、768、1280、1440 像素。可用 BASE_URL 指定目标地址 |
| `server/.venv/bin/alembic -c server/alembic.ini check` | ORM 与当前数据库结构是否一致 |

[CI](../.github/workflows/check.yml) 使用隔离数据跑浏览器测试，随后构建容器并检查 PostgreSQL 和访问保护。浏览器测试使用真实占位路由验证错误提示，用固定 SSE 回放测试旧对话展示。

## 用隔离数据跑浏览器测试

安装本机 Chrome 后，在仓库根目录运行以下命令。测试服务使用 `.cache/ci.db` 和固定天气样本。另开终端运行 `BASE_URL=http://127.0.0.1:18763 make e2e`。

```sh
make build
(
  export DATABASE_URL=sqlite+aiosqlite:///./.cache/ci.db ENVIRONMENT=local ACCESS_PASSWORD=""
  make migrate && STATIC_DIR=apps/web/dist server/.venv/bin/uvicorn --app-dir server tests.browser_server:app --port 18763
)
```

## 代码入口

Python 虚拟环境在 `server/.venv/`，前端依赖在 `apps/web/node_modules/`。根目录的 `.cache/` 存放预览入口、测试库和工具缓存。清理测试文件时请保留 `.cache/preview-url`。

一个 Git 仓库，前后端独立构建。浏览器只通过 `/api` 读写业务数据。城市目录首次加载后在浏览器内索引，输入地名不会查询天气。

| 功能 | 前端入口 | 后端入口 |
| --- | --- | --- |
| 预报与切换场次 | [预报页](../apps/web/src/views/forecast/index.vue) · [状态](../apps/web/src/stores/forecastStore.ts) | [预报接口](../server/app/api/routes/forecast.py) · [分级规则](../server/app/domain/forecast.py) · [光线时段](../server/app/domain/astronomy.py) |
| 地图选点 | [地图绘制](../apps/web/src/components/map/MapInspector.vue) · [选点与缩放](../apps/web/src/composables/useMapInteractions.ts) | [区域格点](../server/app/infrastructure/atlas.py) |
| 省市区县搜索 | [地点索引](../apps/web/src/utils/placeIndex.ts) | [城市目录接口](../server/app/api/routes/areas.py) |
| 拍摄问答 | [请求](../apps/web/src/api/assistant.ts) · [示例](../apps/web/src/components/assistant/QuestionExamples.vue) · [会话](../apps/web/src/stores/conversationStore.ts) | [示例与聊天路由](../server/app/api/routes/chat.py) · [请求校验](../server/app/schemas/chat.py) |

修改接口字段时，同步检查[后端结构](../server/app/schemas)、[前端类型](../apps/web/src/types/api.ts)和[请求封装](../apps/web/src/api)。前端构建不依赖后端源码。城市目录和 Natural Earth 分区底图分别从 `/api/areas` 和 `/api/maps/base/{x}/{y}` 按需获取。详见[地理数据说明](locations.md)。

独立部署时，静态服务器托管 `apps/web/dist`，将同源 `/api/` 转发给后端，并关闭 SSE 响应缓冲。后端默认只提供 API。根目录 `make start` 和 Docker 镜像设置 `STATIC_DIR`，便于单服务部署。

## 调整提问示例

编辑 [chat_examples.json](../server/data/chat_examples.json) 后重启服务。示例按数组顺序返回，服务端将 `{city}` 和 `{period}` 替换为地点和朝霞或晚霞。Web 固定展示前三条，后续每批随机选取最多三条，整轮不重复。换批无需联网。可用 [深圳晚霞示例](http://127.0.0.1:8765/api/chat/examples?city=440300&period=evening) 核对结果。
