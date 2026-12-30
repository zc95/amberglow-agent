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

本地默认使用 SQLite。使用 PostgreSQL 时，执行 `createdb amberglow_agent` 创建空库，再把 `.env` 中的 `DATABASE_URL` 设为 `postgresql+psycopg:///amberglow_agent`。

| 环境变量 | 说明 |
| --- | --- |
| `DATABASE_URL` | 异步 SQLAlchemy 地址，支持 psycopg 3 或 aiosqlite |
| `FORECAST_TTL` | 近地天气缓存秒数，默认 900。云量批次未知时也采用此值，手动刷新遵循[各来源缓存策略](locations.md#预报更新策略) |
| `ENVIRONMENT` | 默认 `local`。设为 `production` 时强制 PostgreSQL 和访问密码 |
| `ACCESS_PASSWORD` | 启用 HTTP Basic 访问保护，用户名 `forecast`。生产环境最少 16 个字符 |
| `POSTGRES_PASSWORD` | 仅 Compose 使用，与访问密码分开生成 |
| `DEEPSEEK_API_KEY` | 可选。仅在服务端配置，留空时跳过模型客户端，预报和地图仍可使用 |
| `DEEPSEEK_BASE_URL` | 模型服务地址，默认 `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | 生成回答时使用的模型名，默认 `deepseek-flash` |
| `RAG_MIN_SIMILARITY` | 线上候选片段最低余弦相似度，默认 0.47，换模型或语料后重新评估 |
| `RAG_RERANK` | 默认 `false`。开启前按[知识库部署步骤](rag.md#在线检索与回答)准备交叉编码器缓存 |

执行 `make migrate` 创建独立的 `shooting` 模式。首次启动时[助手连接池](../server/app/db/checkpoints.py)在 PostgreSQL 咨询锁下运行 LangGraph 的检查点和 Store 迁移，运行角色需有该模式建表建索引权限。每进程最多额外使用 5 条连接。已过期数据立即停止读取，后台每 15 分钟分批清理。还原数据时同时恢复会话归属、检查点和偏好表。禁止用降级删除整个模式来回滚代码。

从旧版升级前，先停旧服务并备份数据库。迁移 `be91fd07c742` 删除 `shooting.plans`、`shooting.operations` 及关联的检查点，保留聊天记录和偏好。降级只恢复空表。前后端同步部署，刷新旧页面后再提问。

生产入口使用 HTTPS，反向代理透传原始 Host、Origin、Cookie 和 Set-Cookie，允许 DELETE，禁用 SSE 缓冲和会话响应缓存。匿名凭据仅由服务端签发。SQLite 开发环境无服务端跨轮记忆。

修改模型配置或[提示词](../server/app/agent/prompts/)后需重启服务。容器部署时，修改提示词还需重新构建镜像。配置密钥后，每个服务进程创建一个 LangChain `ChatDeepSeek` 实例，收到有效提问后才请求模型。未配置密钥时，格式正确的 `POST /api/chat` 请求返回 503。

## 本机

`make start` 以单进程运行迁移、构建和服务。监听地址为 127.0.0.1:8765。电脑浏览器可切换响应式视图，手机访问见下方的局域网预览。

在 macOS 上可以用下列命令创建当前登录会话的后台服务。不要与同端口前台服务同时启动。

```sh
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

启动后用 `cat .cache/preview-url` 读取手机入口。链接包含临时访问凭据，仅私下分享给测试者。打开后浏览器会保存会话 Cookie 并跳转至首页。普通 IP 地址可查看预报，问答需要先打开完整链接。手机与电脑的本地记录各自独立。

预览进程只监听指定局域网地址的 8765 端口，使用 HTTP，避免在公共网络上开启或配置公网端口转发。结束时运行 `launchctl remove local.amberglow.preview`。更换网络或地址变化后，停止旧入口再按上述步骤重新创建。重启预览进程会生成新链接。

## 容器部署

1. 准备 Docker Compose。从 `.env.example` 创建 `.env`，权限设为 600。分别运行两次 `openssl rand -hex 24`，将结果各自填入 ACCESS_PASSWORD 和 POSTGRES_PASSWORD。数据库密码请使用 URL 安全的字符。
2. 运行 `docker compose config --quiet` 校验配置，再运行 `docker compose up --build -d --wait`。Compose 覆盖数据库连接与生产模式，使用独立 PostgreSQL 数据卷。应用以非 root 用户运行，先迁移再启动。
3. 通过 `docker compose ps` 确认服务健康。使用 `curl -u forecast http://127.0.0.1:8765/api/health` 交互输入访问密码。无认证请求应返回 401。
4. 对外提供访问时，在宿主机配置 HTTPS 反向代理，保留 Authorization，关闭 SSE 响应缓冲。仅将代理端口暴露到外部。启用入口限速和请求体大小限制。以下示例放在已配置域名及 TLS 的 Nginx server 内。

```nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 60s;
    client_max_body_size 16k;
}
```

### 用 Compose 验收 HTTPS 与知识库

已有 HTTPS 入口可继续用上面的配置。需要本机代理时，将证书链和私钥分别放在 Git 忽略的 `.cache/tls/cert.pem` 和 `.cache/tls/key.pem`，私钥仅限本人读取。运行 `docker compose --profile tls up -d --build --wait`。默认仅监听回环地址，HTTPS 端口为 8443，应用端口为 8765。用 `TLS_PORT`、`APP_PORT` 可避开开发服务。自签证书仅用于本地验收，用 curl 的 `--cacert` 指向本次测试证书。生产访问需要浏览器信任的证书，勿通过明文入口发送密码。

```sh
docker compose exec app python -m app.agent.rag.ingest --all
docker compose exec app python -m app.agent.rag.release --check
# 首次发布，已有版本需要更新时显式加 --publish
docker compose exec app python -m app.agent.rag.release
docker compose exec -e HF_HUB_OFFLINE=1 app python -m scripts.evaluate_retrieval --published
```

导入与应用共用 models 数据卷，查询只读本地缓存。先检查 `/api/health`，再单独访问 `/api/health/knowledge`，核对版本、文档数和重排开关。503 时检查发布记录和模型缓存，预报与地图可独立使用。重排需先在同一卷运行 `python -m app.agent.rag.search '拍晚霞' --mode rerank` 以缓存权重。更新配置后重新创建应用容器。应用日志限制为 3 个 10 MB 文件，按容量轮换。带 TLS 的服务用 `docker compose --profile tls down` 停止，保留数据卷。

## 更新与故障处理

- **上线前**执行 `make check`，检查目标环境健康状态与认证，验证直辖市、同名区县和西部地区的预报，以及分区底图、区域图层与 SSE，使用实际手机浏览器验证触控与软键盘。核实上游服务额度、数据使用范围和日志保留要求。
- **预报快照**　生产环境的 PostgreSQL 清理任务启动后先执行一次，之后每 15 分钟检查一次。每批最多删除 500 条超过 `SNAPSHOT_RETENTION_DAYS` 的快照（默认 7 天，可设 2 至 3650 天）。大量积压会分多批清理，失败时记录 `snapshot_cleanup_failed`，下轮重试。开发环境不自动清理快照。该配置不改变预报缓存时效、聊天记忆期限和备份内容。
- **备份**使用 `docker compose exec -T db pg_dump -U sky -Fc amberglow_agent > backup.dump`，在独立数据库验证恢复。备份包含历史预报、聊天记忆、知识库与费用账本。限制访问并加密保存。不要把备份纳入 Git。
- **更新**记录当前镜像和迁移版本。备份后重建服务，核对健康检查与关键流程。
- **预报缺失**检查上游连通性、时区、变量及单位。
- **扩容前**将单进程请求额度与取数锁迁移到共享存储。公网多用户服务还需独立身份、用户级配额和数据隔离。当前适用于个人或小团队的受控访问。

## 助手配额

认证后的聊天请求全站每进程默认每分钟 30 次、同时 3 条流，超限返回 429 和 Retry-After。生产环境每次请求模型前，按北京时间在 PostgreSQL 的 chat_spend 中原子预留当日额度，默认 5 元。按消息和工具的 UTF-8 字节加模板余量与最大输出估算，成功后按 usage 结算，断流、异常或用量缺失保留预扣。余额不足通过 SSE 提示，天气页不受影响。账本不含身份或聊天原文。

按[官方定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)配置每百万 Token 单价，默认按 deepseek-flash 高峰档估算。折扣、价格变动、分词和缓存统计都会影响估算，请在供应商侧另设硬额度。更换模型需同步更新三项单价。开发环境记录估算但不扣款。
