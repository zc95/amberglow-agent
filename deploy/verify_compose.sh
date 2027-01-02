#!/usr/bin/env bash
# Always use a new project, temporary secrets, local loopback and a disposable DB.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .cache
tmp=$(mktemp -d "$PWD/.cache/verify.XXXXXXXX")
project="agverify$(openssl rand -hex 5)"
export APP_PORT=0 TLS_PORT=0 POSTGRES_PASSWORD="$(openssl rand -hex 20)"
export OPERATIONS_ENABLED=true OPERATIONS_ARCHIVE_ENABLED=false OPERATIONS_IP_PUBLIC_KEY='' OPERATIONS_IP_KEY=''
export DEEPSEEK_API_KEY=offline-test DEEPSEEK_BASE_URL=http://127.0.0.1:1
export PROXY_NET_PREFIX="172.28.$((RANDOM % 240 + 10))" FORWARDED_ALLOW_IPS=127.0.0.1
mkdir "$tmp/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -addext 'subjectAltName=IP:127.0.0.1' -keyout "$tmp/tls/key.pem" -out "$tmp/tls/cert.pem" 2>/dev/null
cat > "$tmp/override.yaml" <<YAML
services:
  proxy:
    volumes:
      - "$tmp/tls:/etc/nginx/tls:ro"
      - "$tmp/nginx.conf:/etc/nginx/conf.d/default.conf:ro"
YAML
compose_test() {
  docker compose --env-file /dev/null -p "$project" --profile tls -f compose.yaml -f "$tmp/override.yaml" "$@"
}
cleanup() {
  compose_test down -v --rmi local
  python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$tmp"
}
trap cleanup EXIT
cp deploy/nginx.conf "$tmp/nginx.conf"
compose_test config --quiet
compose_test run --rm --no-deps -T proxy nginx -t
# Isolate burst tests from changes to production rates. Never edit a mounted production file.
PYTHONPATH=deploy/release python3 - "$tmp/nginx.conf" <<'PY'
import sys
from pathlib import Path
from nginx_sync import render
p = Path(sys.argv[1])
p.write_text(render(p.read_text(),dict(chat_per_min=10,api_per_sec=50,chat_burst=3,api_burst=30,chat_active=20),marker=False))
PY
compose_test build app
compose_test up -d --wait db
sql_test() {
  compose_test exec -T db psql -qAt -v ON_ERROR_STOP=1 -U sky -d amberglow_agent "$@"
}
compose_test run --rm --no-deps -T app alembic upgrade 39cc3fa88341
sql_test -c "INSERT INTO chat_spend VALUES ('2001-01-01',100)"
compose_test exec -T db pg_dump -U sky -Fc amberglow_agent > "$tmp/pre.dump"
compose_test run --rm --no-deps -T app python -m app.db.migrate
sql_test -c "UPDATE chat_spend SET nano=200 WHERE day='2001-01-01'"
# Check the removal and rehearse the one-step schema rollback before an older app starts.
test "$(sql_test -c "SELECT to_regclass('public.chat_visitor_usage') IS NULL")" = t
compose_test run --rm --no-deps -T app alembic downgrade 6b04c852f5a2
test "$(sql_test -c "SELECT count(*) FROM chat_visitor_usage")" = 0
# Exercise the pre-ops backend against the restored table, bypassing its Alembic startup.
git archive fafa74490649abf22ccb0fc45f3830728c213d27 server/app | tar -xf - -C "$tmp"
compose_test run --rm --no-deps -T -v "$tmp/server/app:/srv/server/app:ro" app python - <<'PY'
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.get("/api/health").json() == {"ok": True}
    assert client.get("/api/chat/examples").status_code == 200
    assert client.get("/api/privacy").status_code == 404
PY
compose_test run --rm --no-deps -T app alembic upgrade head
test "$(sql_test -c "SELECT to_regclass('public.chat_visitor_usage') IS NULL")" = t
test "$(sql_test -c "SELECT nano FROM chat_spend WHERE day='2001-01-01'")" = 200
compose_test exec -T db createdb -U sky restored
compose_test exec -T db pg_restore --exit-on-error -U sky -d restored < "$tmp/pre.dump"
test "$(sql_test -d restored -c "SELECT nano FROM chat_spend WHERE day='2001-01-01'")" = 100
compose_test up -d --wait --wait-timeout 120
compose_test exec -T proxy nginx -t
origin="https://$(compose_test port proxy 443)"
base="$origin/api"
curl --retry 10 --retry-connrefused --cacert "$tmp/tls/cert.pem" -fsS "$base/health"
# Connect from inside the trusted proxy. The application must see the originating loopback.
compose_test exec -T proxy curl -kfsS -H 'Origin: https://127.0.0.1' \
  -H 'X-Forwarded-For: 192.0.2.5' -H 'Content-Type: application/json' \
  -d '{"events":["visit"],"browser":"1234567890abcdef1234567890abcdef"}' https://127.0.0.1/api/events
for i in {1..12}; do
  network=$(sql_test -c "SELECT meta->>'network' FROM ops.events WHERE name='visit' LIMIT 1")
  if [[ -n "$network" ]]; then break; fi
  sleep 0.5
done
test "$network" = '127.0.0.0/24'
status() {
  curl --cacert "$tmp/tls/cert.pem" -sS -o "$tmp"/response -w '%{http_code}' "$@"
}
test "$(status "$origin/")" = 200
# 经过 HTTPS 代理建立匿名会话，再用不存在的快照验证同源 POST 确实到达助手。
test "$(status -H "Origin: $origin" -H 'Sec-Fetch-Site: same-origin' -c "$tmp"/chat.cookies "$base/chat/examples")" = 200
grep -q '__Host-amberglow-plan' "$tmp"/chat.cookies
question='{"snapshot_id":"00000000-0000-0000-0000-000000000000","day":"2027-01-02","period":"evening","forecast_model":"GFS","question":"比较周边三个城市的火烧云指数"}'
test "$(status -H "Origin: $origin" -H 'Sec-Fetch-Site: same-origin' -b "$tmp"/chat.cookies \
  -H 'Content-Type: application/json' -d "$question" "$base/chat")" = 404
grep -q '预报已过期' "$tmp"/response
test "$(status -H 'Sec-Fetch-Site: cross-site' -H 'Content-Type: application/json' -d '{}' "$base/chat")" = 403
test "$(status "$base/health/knowledge")" = 503
head -c 16385 /dev/zero > "$tmp"/oversize
test "$(status -H 'Content-Type: application/json' --data-binary @"$tmp"/oversize "$base/chat")" = 413
# 无效请求不会调用模型。变换转发头不能绕过同一来源的问答限流。
for i in 1 2 3 4 5; do
  code=$(status -D "$tmp"/headers -H "Origin: $origin" -H "X-Forwarded-For: 192.0.2.$i" \
    -H 'Content-Type: application/json' -d '{}' "$base/chat?probe=$i")
  if [ "$code" = 429 ]; then break; fi
  test "$code" = 422
done
test "$code" = 429
grep -qi '^Retry-After: 2' "$tmp"/headers
grep -q '请求频繁' "$tmp"/response
test "$(status "$base/chat/examples")" = 200
test "$(status "$base/health")" = 200
compose_test exec -T app alembic check
compose_test exec -T app test -s data/knowledge/ricoh-gr-iv-focus.pdf
compose_test run --rm --no-deps -T -v "$PWD/server/tests:/srv/server/tests:ro" app \
  sh -ec 'RAG_TEST_DATABASE_URL="$DATABASE_URL" python -m pytest -q -p no:cacheprovider tests/test_rag_release.py tests/test_memory_postgres.py tests/test_operations.py tests/test_budget_postgres.py'
