#!/bin/sh
# 在当前工作树启动已构建的 Web 与 API。
set -eu
cd "$(dirname "$0")/.."
test -s web/dist/index.html || { echo '请先执行 make build'; exit 1; }
.venv/bin/alembic upgrade head
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 --no-access-log
