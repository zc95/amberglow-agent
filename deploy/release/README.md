# 用 Mac 发布单个 Compose 应用

先将要发布的代码提交到本地 Git，无需推送到 GitHub。在已授权的项目根目录选一条命令。发布工具只取当前分支最新提交。存在未提交或未跟踪的文件时，应用发布会在连接前停止。用 `git status` 检查，按需提交源码。被 Git 忽略的本地环境文件、密钥和数据卷不参与打包。

- `make deploy-web` 只测试和构建前端。上传静态文件，切换 Nginx 的网页目录，后端保持运行。
- `make deploy-api` 只检查后端，上传 Linux AMD64 后端镜像，保持前端版本不变。
- `make deploy` 检查整个项目，上传同一次提交的两份产物。先更新后端，健康检查通过后再切换网页。涉及不兼容的接口变更时，安排维护窗口、同步切换两端并刷新已打开的网页。
- `make deploy-status` 查询健康状态及版本。连接中断后先查状态，避免重复发布。

终端会显示上传进度、速度和预计剩余时间（分、秒）。进度按本机 SSH 读取的字节数计算，连续 5 秒没有变化会提示等待。100% 表示发布包已交给 SSH，服务器校验、备份和更新所需的时间另计。以终端显示“发布成功”为准。

发布前核对主机和服务状态，在独立目录测试提交快照。服务器同一时间只接受一次发布，并校验包大小和摘要。前端保留上一版静态文件，核对首页和入口资源内容，检查失败时尝试恢复原目录。更新后端前先比对迁移脚本，另做加密备份，再重建应用容器，期间接口可能短暂中断。后端或全量发布切换失败时尝试恢复原 Compose 文件与旧镜像，再次检查服务。

常规发布不更改服务器环境变量、Nginx 配置和发布工具本身。数据库迁移发生变化时会暂停发布，需单独安排升级。知识库另行发布。回退应用不会撤销业务数据写入。

## 数据库升级与回退

AmberGlow 的 `da71f804b613` 会删除访客计数表。这次需停写，使用候选版本单独迁移并一起更新两端。回退至依赖该表的版本前，按[迁移说明](../../docs/operations.md)恢复空表并核对账本。仅切换镜像无法恢复表结构。

1. 检查当前迁移版本、候选变更和可用磁盘。提前备份数据库、发布配置和模型版本清单，在独立库验证可恢复。数据库备份不含模型卷、证书和环境配置。变更期间暂停并行发布。常规发布预检返回 12 时先停止，不绕过检查。
2. 在独立库演练升级和回退，核对两版镜像需要的表。若旧服务依赖即将删除的表，先停止所有会访问它的后台任务和应用，再执行迁移。维护期间暂停流量，避免自动回退拉起与新库结构不匹配的应用。
3. 用候选镜像和目标环境执行一次 `python -m app.db.migrate`。源码版 Compose 用 `make compose-migrate`。生产镜像由管理员单独执行，核实 Alembic 版本、记忆表和费用账本，再更新预检基线并切换应用。
4. 核对网页入口、应用和知识库两个健康接口、流式回答及清空操作。回退前核实目标镜像与数据库结构，必要时仅执行已演练的指定迁移。不要连续降级穿过运营表迁移，避免删除记录。恢复整库前先停写，核对备份之后的新增数据。
5. 新版接收端成功切换后仅清理当前仓库中匹配发布版本格式的旧标签，保留本次、上一版和容器引用的版本，不强制删除。独立检查磁盘、备份和模型卷，定期在隔离环境演练恢复。

## 接入另一个项目

仅适用于有 Dockerfile、严格的 `.dockerignore`、独立部署目录和固定镜像标签的单实例 Compose 服务。复用本目录和 Makefile 的发布和状态查询目标。每个项目独立授权，不共享发布密钥。以下名字和地址均为示例。

1. 在 Mac 的 `~/.config/compose-release/<项目名>/` 存放 `client.json`、专用 Ed25519 私钥 `publish` 和经可信渠道校验的 `known_hosts`。目录权限 700，文件 600。使用支持 `docker image save --platform` 的 Docker 和 Buildx。仅在可信、已审查的本地提交上运行发布命令。测试和构建会执行项目代码，公开 PR 不应获得密钥。
2. 在服务器准备独立的 `compose.yaml`、环境文件、备份脚本和健康接口。目标服务的 `image` 使用单独一行、无引号的 `sample-app:版本`，镜像名需与两端的 repository 一致。每个部署目录仅配置一个可选的 `APP_REVISION` 标记。容器无需访问宿主机的 Docker 套接字、SSH 文件和发布脚本。
3. 管理员将 `receive.py`、服务器配置与项目的 `prepare` 脚本放在应用容器不可写的受保护目录。预检脚本以部署目录为工作目录，第一个参数是候选镜像名。先检查数据兼容性，再生成并校验独立备份。退出码 0 才允许切换，12 表示需要单独迁移。优先使用独立部署账号和最小权限。
4. 为该项目公钥指定固定命令，配合来源白名单。私钥不上传。接收端只接受状态查询及该项目约定的发布包。持钥者可以发布使用应用数据和凭据的代码，须按生产权限保管。撤权时移除对应公钥和不再需要的白名单。
5. 先在独立环境演练正常更新与故障回退，再验证未登记的密钥、普通终端命令及校验失败的上传都会被拒绝。

Mac 的 `client.json` 示例

```json
{
  "checkout": "/path/to/checkout",
  "target": "publisher@host.example",
  "repository": "sample-app",
  "test": ["make", "check"],
  "test_links": ["server/.venv", "apps/web/node_modules"],
  "split": {
    "web": "apps/web",
    "web_checks": [
      ["npm", "--prefix", "apps/web", "test"],
      ["npm", "--prefix", "apps/web", "run", "build"]
    ],
    "api_checks": [["server/.venv/bin/pytest", "-q", "server/tests"]]
  }
}
```

`test_links` 为可选的本机依赖目录，测试结束后解除链接。可按本机环境指定 `DOCKER_HOST`、`DOCKER_CONFIG` 或 `colima` 配置名。

服务器配置示例

```json
{
  "directory": "/srv/sample-app",
  "repository": "sample-app",
  "service": "app",
  "web_root": "/srv/sample-web",
  "web_url": "http://127.0.0.1:8081",
  "health": ["http://127.0.0.1:8080/health"],
  "prepare": "/etc/sample-app/prepare"
}
```

公钥条目的示例格式

```text
restrict,command="/usr/bin/python3 -I /usr/local/libexec/receive.py /etc/sample-app/release.json" ssh-ed25519 <项目公钥>
```

## 配置网页目录

发布只接受分离的网页文件和后端镜像。构建后端固定使用 Dockerfile 的 `backend` 阶段。客户端必须配置 `split`，接收端必须配置独立网页目录及核验地址。

1. 用当前网页构建产物初始化专用目录。以 Git 提交前 12 位加连字符和 8 位随机十六进制字符命名首版目录，把 `current` 和 `previous` 两个相对符号链接都指向它。Nginx 只需读取权限。只放 `index.html`、根目录 SVG 和 `assets/` 里的单层文件。
2. 将 `web_root` 指向上述专用目录，`web_url` 填写服务器本机可访问的站点根地址，末尾不带斜杠。让 Nginx 从 `current` 提供首页，禁用首页缓存，保留安全响应头。找不到的带哈希资源回查 `previous/assets/`。将 `/api/` 转发至应用，保留限流、请求头和流式传输设置。检查配置后重载。
3. 用 `make deploy-status` 确认两个服务的版本，再在隔离环境依次测试单发和全发。前端检查和全量检查都要生成 `split.web` 目录下的 `dist`。

## 单独接入 Nginx 限流

`make nginx-status` 默认只显示本地值。`make deploy-nginx` 在未接入时退出并返回非零状态。两个命令读取当前工作区 [nginx.conf](../nginx.conf)，只解析五个正整数（1 至 65535），不读取或上传项目 .env。业务发布密钥不能用于限流。以下为接入前的准备说明，仓库不会自动安装接收端。

1. 管理员保留现有站点的域名、TLS、前端目录和上游。将仓库里的 map 和共享区置于 http 上下文，站点 server 中放置对应的限流指令、16k 请求体限制和错误响应。五行数字指令保持原格式且各出现一次，放在同一个受保护的真实 `.conf` 文件里。避免在子 location 另设同类限制覆盖继承。不要用 Compose 配置整份覆盖宿主机站点。
2. 让本机回环地址通过同一站点访问 `/api/health`，只在该站点增加下面的核验位置。标记由当前五个数字按问答速率、API 速率、两个突发数、问答并发依次组成，初次填入后由接收端维护。使用单独的回环监听端口，禁止公网代理转发此探针。先手动检查配置与两条本机请求。

```nginx
location = /_ag_limits {
    if ($remote_addr != 127.0.0.1) { return 404; }
    default_type text/plain;
    return 200 "ag-limits-50-10-3-30-20";
}
```

3. 将 [nginx_sync.py](nginx_sync.py) 作为独立接收端安装到应用不可写的管理目录。用单独的受限公钥绑定固定命令，沿用来源白名单，禁止交互登录和转发。管理员固定站点路径、回环地址和与应用发布共用的锁。接收端需要写站点文件、测试和重载 Nginx 的权限。示例中的路径与端口须按部署环境替换。

```text
restrict,command="/usr/bin/python3 -I /usr/local/libexec/nginx_sync.py receive /etc/nginx/conf.d/sample.conf http://127.0.0.1:8080 /srv/sample-app/.publish.lock" ssh-ed25519 <限流公钥>
```

4. 在仓库外的本机发布配置目录放入专用私钥 `nginx`，权限 600。确认 `known_hosts` 和目标主机后，在同目录 `client.json` 增加 `"nginx_sync": true`。先运行 `make nginx-status`，确认命中预期站点。完成授权前不设置此开关。
5. 修改数字后运行 `make deploy-nginx`。接收端仅接受 `limits-status` 和 `limits-apply`。先核对原版本和健康状态，数值相同则跳过写入。变更时保留一份 `.conf.bak`，原子替换配置，执行 `nginx -t`，成功后用 `systemctl reload nginx` 平滑重载。核验新版本标记及健康接口，失败时尝试恢复并再次验证。若回退未确认或网络中断，先检查状态和备份，避免重复发布。
6. 在隔离环境实测超限返回 429、正常流式请求和旧值恢复。运行版本标记用于确认配置已重载，不能替代限流行为测试。离线回归使用 `python3 -m unittest discover -s deploy/release`。
