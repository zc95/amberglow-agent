# 部署与运行

## 运行方式

以下命令从仓库根目录执行，首次运行前先按 [README](../README.md#快速启动) 安装依赖。

| 场景 | 命令 |
| --- | --- |
| 同时构建并启动 | `make start` |
| 已有最新的 Web 构建 | `make serve` |
| 仅启动 API | `make migrate` 后执行 `server/.venv/bin/uvicorn --app-dir server app.main:app --port 8765`，不设置 `STATIC_DIR` |
| 前端热更新 | API 启动后，另开终端执行 `npm --prefix apps/web run dev` |
| 本地回归 | `make check`，浏览器测试使用 [隔离服务](development.md#用隔离数据跑浏览器测试) |

## 环境配置

根目录的 `.env` 和[配置模板](../.env.example)按相同顺序列出全部配置和中文说明。只在 `.env` 填写实际密钥和密码，修改后重启本机后端或执行 `docker compose up -d`。

| 使用场景 | 需要填写的配置 |
| --- | --- |
| 本机查看天气、地图 | 无需填写，默认使用 SQLite |
| 本机使用拍摄助手 | 填 `DEEPSEEK_API_KEY`。启用知识库和记忆还需将 `DATABASE_URL` 指向装有 pgvector 的 PostgreSQL，如 `postgresql+psycopg:///amberglow_agent` |
| Docker Compose 部署 | 设置数据库密码 `POSTGRES_PASSWORD`。启用助手再填密钥。容器使用生产模式，通过服务名 `db` 连接数据库 |

[运行统计](telemetry.md)使用 `OPERATIONS_ENABLED`。如需另存部分脱敏的问答，还需开启 `OPERATIONS_ARCHIVE_ENABLED`。两项默认关闭。启用前核对用户提示、保留期、`FORWARDED_ALLOW_IPS` 和可选的 `OPERATIONS_IP_KEY`、`OPERATIONS_IP_PUBLIC_KEY`。关闭采集后仍需保留迁移创建的表，供删除记录和到期清理使用。

本机首次建库可运行 `createdb amberglow_agent`。网站无需登录，访客通过浏览器的匿名 Cookie 区分聊天记忆。

### 可选配置

可直接在 `.env` 中修改对应的值。模型费用单价见[助手配额](#助手配额)。

| 环境变量 | 说明 |
| --- | --- |
| `FORECAST_TTL` | 近地天气缓存秒数，默认 900。云量批次未知时也采用此值，手动刷新遵循[各来源缓存策略](locations.md#预报更新策略) |
| `NEARBY_RADIUS_KM` | 周边地点查询半径，默认 100 km，同时受预报网格边界限制 |
| `SNAPSHOT_RETENTION_DAYS` | 生产环境预报快照保留天数，默认 7，允许 2～3,650 天 |
| `ENVIRONMENT` | 默认 `local`。设为 `production` 时要求使用 PostgreSQL |
| `DEEPSEEK_BASE_URL` | 模型服务地址，默认 `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | 生成回答时使用的模型名，默认 `deepseek-flash` |
| `RAG_MIN_SIMILARITY` | 线上候选片段最低余弦相似度，默认 0.47，换模型或语料后重新评估 |
| `RAG_RERANK` | 默认 `false`。开启前按[知识库部署步骤](rag.md#在线检索与回答)准备交叉编码器缓存 |
| `APP_REVISION` | 记录在追踪日志的应用版本，默认 `local` |
| `APP_PORT`、`TLS_PORT` | Compose 映射到宿主机的应用和 HTTPS 端口，默认 8765、8443 |

在 PostgreSQL 上执行 `make migrate` 会启用 `vector` 扩展、迁移业务表并创建 `shooting` 和 `ops` 模式。[迁移入口](../server/app/db/migrate.py)同时在咨询锁保护下初始化 LangGraph 检查点和 Store。建表和建索引由迁移任务完成，应用启动只检查所需表。每进程最多额外使用 5 条连接。过期记忆停止读取，后台每 15 分钟分批清理，生产环境同时清理过期预报快照。恢复备份时需同时恢复会话归属、检查点和偏好表。

迁移 [da71f804b613](../server/migrations/versions/da71f804b613_drop_chat_visitor_usage.py) 删除停用的访客每日计数表，保留全站费用账本、知识库和会话。升级前停写、备份并在独立库演练恢复。此次地点接口和前端一起切换。若需回到依赖该表的上一版，先用含该迁移的代码执行 `alembic downgrade 6b04c852f5a2`，核对表结构再切回旧应用。该步骤只重建空计数表。详见[发布与回退](../deploy/release/README.md#数据库升级与回退)。

生产入口使用 HTTPS，反向代理透传原始 Host、Origin、Cookie 和 Set-Cookie，允许 DELETE，禁用 SSE 缓冲和会话响应缓存。匿名凭据仅由服务端签发。SQLite 开发环境无服务端跨轮记忆。

修改模型配置或[提示词](../server/app/agent/prompts/)后需重启服务。容器部署时，修改提示词还需重新构建镜像。配置密钥后，每个服务进程创建一个 LangChain `ChatDeepSeek` 实例，收到有效提问后才请求模型。未配置密钥时，格式正确的 `POST /api/chat` 请求返回 503。

## 本机

`make start` 依次构建前端、执行数据库迁移并启动单进程 Uvicorn 服务，监听 `127.0.0.1:8765`。已有最新前端构建时可用 `make serve` 跳过构建。

在 macOS 上可以用下列命令创建当前登录会话的后台服务。不要与同端口前台服务同时启动。

```sh
make build
mkdir -p .cache
launchctl submit -l local.amberglow.agent -o "$PWD/.cache/web.log" -e "$PWD/.cache/server.log" -- /usr/bin/make -C "$PWD" serve
launchctl list local.amberglow.agent
curl -fsS http://127.0.0.1:8765/api/health
```

停止会话服务用 `launchctl remove local.amberglow.agent`。重启时先停止，再执行上面的启动命令。日志在 `.cache/server.log`，此方式不安装永久登录项。

## 手机局域网预览（macOS）

仅在可信 Wi-Fi 下使用。先启动本机服务，使用 `networksetup -listallhardwareports` 确认 Wi-Fi 接口名。以下示例使用 en0。

```sh
mkdir -p .cache
launchctl submit -l local.amberglow.preview -o "$PWD/.cache/preview.log" -e "$PWD/.cache/preview-error.log" -- "$(command -v node)" "$PWD/apps/web/scripts/preview.mjs" en0 "$(ipconfig getifaddr en0)"
```

启动后用 `cat .cache/preview-url` 查看地址。同一子网内的设备直接打开 `http://<局域网 IP>:8765/` 即可查看预报、提问和清空自己的聊天记录。预览入口检查来源网段和 Host，POST 和 DELETE 还要求同源。助手通过匿名 Cookie 区分浏览器的记忆。

预览进程只监听指定局域网地址的 8765 端口，使用 HTTP。直连应用不经过 Nginx，同一子网的访客都可以产生模型费用，请仅在可信网络开启，避免配置公网端口转发。结束时运行 `launchctl remove local.amberglow.preview`。更换网络或地址变化后，停止旧入口再按上述步骤重新创建。

## 容器部署

[Mac 发布工具](../deploy/release/README.md)要求前后端分离。用 `make deploy-status` 核对两个版本，`make deploy` 一起发布网页和后端，接口独立兼容时也可用 `make deploy-web` 或 `make deploy-api`。数据库变更需要单独迁移。以下步骤用于从源码在本机或新环境直接启动 Compose。

1. 准备 Docker Compose。从 `.env.example` 创建 `.env`，权限设为 600。运行 `openssl rand -hex 24` 生成数据库密码，填入 `POSTGRES_PASSWORD`。
2. 运行 `docker compose config --quiet` 校验配置，首次部署或有数据库变更时，备份后执行 `make compose-migrate`，再运行 `docker compose up --build -d --wait`。容器使用独立 PostgreSQL 数据卷，应用以非 root 用户运行。正式发布使用同一已审核镜像执行迁移与启动，详见[升级与回退](../deploy/release/README.md#数据库升级与回退)。
3. 通过 `docker compose ps` 确认服务健康。执行 `curl -fsS http://127.0.0.1:8765/api/health` 应返回 `{"ok":true}`。
4. 对外只开放网站的 HTTPS 入口，关闭 SSE 响应缓冲，保留原始 Host 和匿名 Cookie。宿主机代理应转发到回环地址上的应用端口，覆盖客户端提供的转发头。容器内的服务名、解析器和证书路径只适用于 Compose。

### Nginx 限流

日常只改 [deploy/nginx.conf](../deploy/nginx.conf) 标出的五个数字，保留单位和指令格式。问答同时计入两档，同一出口 IP 共享速率。

- 每 IP 问答平均 50 次/分钟，额外突发 3 次。空闲后可立即发 4 次，之后约每 1.2 秒恢复 1 次。
- 每 IP 全部 API 合计平均 10 次/秒，额外突发 30 次。静态文件不计入。
- 全站同时最多处理 20 个问答请求。超限返回 429 和 `Retry-After`。
- 入口请求体固定 16 KiB，和 [ChatGuard](../server/app/api/chat_guard.py) 的问答检查一致，不参与五项同步。流式回答长度不受请求体限制。

在仓库根目录执行。限流读取当前保存的文件，应用发布读取 Git 提交，两者独立。

```sh
make nginx-status    # 显示本地值，接入后同时查询服务器
make deploy-nginx    # 仅同步五项，未接入时拒绝发送
make nginx-status    # 复核两端数值和运行中的配置标记
```

首次使用需[单独接入宿主机 Nginx](../deploy/release/README.md#单独接入-nginx-限流)。常规发布不传 Nginx、环境文件或密钥。直连应用、开发服务器和局域网预览跳过代理限流。

Compose 的 `tls` 配置直接挂载整个文件。修改后用下列命令在本机验证并重建代理，避免编辑器替换文件后单文件挂载仍指向旧内容。需要先准备下节的测试证书。

```sh
docker run --rm --network none --entrypoint nginx \
  -v "$PWD/deploy/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
  -v "$PWD/.cache/tls:/etc/nginx/tls:ro" nginx:stable-alpine -t
docker compose --profile tls up -d --force-recreate --no-deps proxy
```

### 用 Compose 验收 HTTPS 与知识库

Compose 为入口使用专用网段，`PROXY_NET_PREFIX` 为私网前三段，冲突时换用未占用的地址范围。只将固定的代理地址和 `FORWARDED_ALLOW_IPS` 指定的可信地址交给 Uvicorn。入口覆盖客户端提供的转发头。若另有宿主机反向代理，需独立核实其直连地址。不要填星号。

已有 HTTPS 入口可继续用上面的配置。需要本机代理时，将证书链和私钥分别放在 Git 忽略的 `.cache/tls/cert.pem` 和 `.cache/tls/key.pem`，私钥仅限本人读取。首次运行先执行 `make compose-migrate`，然后运行 `docker compose --profile tls up -d --build --wait`。默认仅监听回环地址，HTTPS 端口为 8443，应用端口为 8765。用 `TLS_PORT`、`APP_PORT` 可避开开发服务。自签证书仅用于本地验收，用 curl 的 `--cacert` 指向本次测试证书。生产访问需要浏览器信任的证书。

```sh
docker compose exec app python -m app.agent.rag.ingest --all
docker compose exec app python -m app.agent.rag.release --check
# 首次发布，已有版本需要更新时显式加 --publish
docker compose exec app python -m app.agent.rag.release
docker compose exec -e HF_HUB_OFFLINE=1 app python -m scripts.evaluate_retrieval --published
```

导入与应用共用 models 数据卷，查询只读本地缓存。先检查 `/api/health`，再单独访问 `/api/health/knowledge`，核对版本、文档数和重排开关。503 时检查发布记录和模型缓存，预报与地图可独立使用。重排需先在同一卷运行 `python -m app.agent.rag.search '拍晚霞' --mode rerank` 以缓存权重。更新配置后重新创建应用容器。应用日志限制为 3 个 10 MB 文件，按容量轮换。带 TLS 的服务用 `docker compose --profile tls down` 停止，保留数据卷。

知识库探针每次检查发布清单。同一进程、版本、文档列表和重排设置下，实际检索结果成功复用 30 秒，失败复用 3 秒。配置或版本变化会重新探测。未发布时直接返回 503。

## 更新与故障处理

- **上线前**执行 `make check`，检查目标环境健康状态和匿名访问，验证直辖市、同名区县和西部地区的预报，以及分区底图、区域图层与 SSE，使用实际手机浏览器验证触控与软键盘。核实上游服务额度、数据使用范围和日志保留要求。
- **预报快照**　生产环境的 PostgreSQL 清理任务启动后先执行一次，之后每 15 分钟检查一次。每批最多删除 500 条超过 `SNAPSHOT_RETENTION_DAYS` 的快照（默认 7 天，可设 2 至 3650 天）。大量积压会分多批清理，失败时记录 `snapshot_cleanup_failed`，下轮重试。开发环境不自动清理快照。该配置不改变预报缓存时效、聊天记忆期限和备份内容。
- **备份**使用 `docker compose exec -T db pg_dump -U sky -Fc amberglow_agent > backup.dump`，在独立数据库验证恢复。备份包含历史预报、聊天记忆、知识库与费用账本。限制访问并加密保存。不要把备份纳入 Git。
- **更新**记录当前镜像和迁移版本。备份后重建服务，核对健康检查与关键流程。
- **预报缺失**检查上游连通性、时区、变量及单位。
- **扩容前**检查取数锁、代理节点与匿名会话隔离。Nginx 共享区只覆盖同一实例的工作进程，多台代理各有独立计数。

## 助手配额

- **全站并发**　当前单个 Nginx 实例同时允许 20 个问答请求。流式回答结束或连接断开后释放。直连应用不经过这层限制，生产部署时先更新并验证代理，再发布后端。
- **超限提示**　触发频率或并发限制时，Nginx 返回 HTTP 429 和 `Retry-After`。网页保留原问题，等待手动重试。

全站共享每日模型预算，默认 `CHAT_DAILY_CNY=10` 元，按发起调用时的北京时间记账，零点切换到新一天。回答、工具执行后的每一轮生成、记忆压缩都计入预算。剩余额度不足或无法核对账本时暂停模型调用，普通天气查询和地图仍可使用。单个浏览器没有每日提问次数上限。

每次调用前，服务按输入与工具定义的 UTF-8 字节数、模板余量和最大输出量保守估算费用，在 `chat_spend` 中原子预扣。收到用量后按配置单价结算并退回差额。断流等情况导致用量未知时保留预扣，因此可能在用满 10 元前暂停。

以下是[项目默认配置](../server/app/core/config.py)，单位为元 / 百万 Token。更换模型时按[供应商定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)更新这三项。

| 环境变量 | 计费项 | 默认值 |
| --- | --- | ---: |
| `INPUT_CNY_PER_MILLION` | 未命中缓存的输入 | 2 |
| `CACHED_CNY_PER_MILLION` | 命中缓存的输入 | 0.04 |
| `OUTPUT_CNY_PER_MILLION` | 输出 | 8 |

开发和生产环境均启用预算，共用同一数据库的实例共享额度。不同数据库单独计费，其他应用使用同一密钥产生的费用不计入本账本。默认按高峰单价估算，实际扣费以供应商账单为准。
