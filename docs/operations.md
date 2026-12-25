# 部署与运行

## 运行方式

以下命令从仓库根目录执行，首次运行前先按 [README](../README.md#快速启动) 安装依赖。

| 场景 | 命令 |
| --- | --- |
| 同时构建并启动 | `make start` |
| 已有最新的 Web 构建 | `make serve` |
| 仅启动 API | `make migrate` 后执行 `server/.venv/bin/uvicorn --app-dir server app.main:app --port 8765`，不设置 `STATIC_DIR` |
| 前端热更新 | API 启动后，另开终端执行 `npm --prefix apps/web run dev` |
| 本地回归 | `make check` 与 `make eval-rag`，浏览器测试使用 [隔离服务](development.md#用隔离数据跑浏览器测试) |

若从旧目录迁移，请用 `make install` 在 `server/.venv/` 重建环境，保留已有 `.env`。SQLite 用户应确认 `DATABASE_URL` 仍指向原数据库。变更启动脚本路径后，需重新注册下方使用旧路径的本机服务与预览入口。

## 环境配置

本机 PostgreSQL 可先执行 `createdb forecast` 创建空库，再把 `.env` 中的 `DATABASE_URL` 设为 `postgresql+psycopg:///forecast`。已有同名库时直接使用。切换连接不会自动复制历史记录。

| 环境变量 | 说明 |
| --- | --- |
| `DATABASE_URL` | 异步 SQLAlchemy 地址，支持 psycopg 3 或 aiosqlite |
| `DEEPSEEK_API_KEY` | 可选。留空时由规则选择工具，模型失败也会降级并提示 |
| `DEEPSEEK_MODEL` | 默认 `deepseek-flash`，用于规划只读动作和基于知识卡生成解释 |
| `FORECAST_TTL` | 近地天气缓存秒数，默认 900。云量批次未知时也采用此值，手动刷新遵循[各来源缓存策略](locations.md#预报更新策略) |
| `ENVIRONMENT` | 默认 `local`。设为 `production` 时强制 PostgreSQL 和访问密码 |
| `ACCESS_PASSWORD` | 启用 HTTP Basic 访问保护，用户名 `forecast`。生产环境最少 16 个字符 |
| `POSTGRES_PASSWORD` | 仅 Compose 使用，与访问密码分开生成 |

## 本机

`make start` 以单进程运行迁移、构建和服务。监听地址为 127.0.0.1:8765。电脑浏览器可切换响应式视图，手机访问见下方的局域网预览。

在 macOS 上可以用下列命令创建当前登录会话的后台服务。不要与同端口前台服务同时启动。

```sh
mkdir -p .cache
launchctl submit -l local.forecast.agent -o "$PWD/.cache/web.log" -e "$PWD/.cache/server.log" -- /usr/bin/make -C "$PWD" serve
launchctl list local.forecast.agent
curl -fsS http://127.0.0.1:8765/api/health
```

停止会话服务用 `launchctl remove local.forecast.agent`。重启时先停止，再执行上面的启动命令。日志在 `.cache/server.log`，此方式不安装永久登录项。

## 手机局域网预览（macOS）

仅在可信 Wi-Fi 下使用。先启动本机服务，使用 `networksetup -listallhardwareports` 确认 Wi-Fi 接口名。以下示例使用 en0。

```sh
mkdir -p .cache
launchctl submit -l local.forecast.preview -o "$PWD/.cache/preview.log" -e "$PWD/.cache/preview-error.log" -- "$(command -v node)" "$PWD/apps/web/scripts/preview.mjs" en0 "$(ipconfig getifaddr en0)"
```

启动后用 `cat .cache/preview-url` 读取手机入口。链接包含临时访问凭据，仅私下分享给测试者。打开后浏览器会保存会话 Cookie 并跳转至首页。普通 IP 地址可查看预报，问答需要先打开完整链接。手机与电脑的本地记录各自独立。

预览进程只监听指定局域网地址的 8765 端口，使用 HTTP，避免在公共网络上开启或配置公网端口转发。结束时运行 `launchctl remove local.forecast.preview`。更换网络或地址变化后，停止旧入口再按上述步骤重新创建。重启预览进程会生成新链接。

## 本地检索模型

首次安装和容器构建需能访问 Hugging Face 及其文件分发域名。模型版本与摘要在 [model_registry.py](../server/app/rag/model_registry.py)，本机执行 `make models` 修复缓存。离线部署可在联网机器上构建镜像，或完整拷贝已验证的 `.cache/models/`。启动只读本地权重，文件缺失或摘要不符会中止启动。健康检查中 `retrieval` 字段显示索引状态，DeepSeek 连通性需单独验证。

## 容器部署

1. 准备 Docker Compose。在新环境中从 `.env.example` 创建 `.env`，权限设为 600。分别运行两次 `openssl rand -hex 24`，将结果各自填入 ACCESS_PASSWORD 和 POSTGRES_PASSWORD。数据库密码请使用 URL 安全的字符。可选填模型密钥。
2. 运行 `docker compose config --quiet` 校验配置，再运行 `docker compose up --build -d --wait`。Compose 覆盖数据库连接与生产模式，使用独立 PostgreSQL 数据卷。应用以非 root 用户运行，先迁移再启动。容器不自动导入开发机的数据库。
3. 通过 `docker compose ps` 确认服务健康。使用 `curl -u forecast http://127.0.0.1:8765/api/health` 交互输入访问密码。无认证请求应返回 401。
4. 对外提供访问时，在宿主机配置 HTTPS 反向代理，保留 Authorization，关闭 SSE 响应缓冲。仅将代理端口暴露到外部。启用入口限速和请求体大小限制。以下示例放在已配置域名及 TLS 的 Nginx server 内。

```nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 60s;
    client_max_body_size 16k;
}
```

## 更新与故障处理

- **上线前**执行 `make check`，检查目标环境健康状态与认证，验证直辖市、同名区县和西部地区的预报，以及分区底图、区域图层与 SSE，使用实际手机浏览器验证触控与软键盘。核实上游服务额度、数据使用范围、日志保留和模型费用上限。
- **备份**使用 `docker compose exec -T db pg_dump -U sky -Fc forecast > backup.dump`，在独立数据库验证恢复。备份包含历史预报。不要把备份纳入 Git。
- **更新**记录当前镜像和迁移版本。备份后重建服务，核对健康检查与关键流程。若仅代码不兼容则回退镜像。若迁移不兼容则先停止写入，在新库恢复并验证后切换连接。避免直接删除数据卷。
- **预报缺失**检查上游连通性、时区、变量及单位。**模型降级**查看运行日志中的异常类型、模型名和额度，避免打印密钥。
- **扩容前**将单进程请求额度与取数锁迁移到共享存储。公网多用户服务还需独立身份、用户级配额和数据隔离。当前适用于个人或小团队的受控访问。
