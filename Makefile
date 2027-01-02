PY := server/.venv/bin
export RUFF_CACHE_DIR := $(CURDIR)/.cache/ruff
export PYTHONPATH := $(CURDIR)/server
.PHONY: install migrate build start serve test check e2e
install:
	python3.13 -m venv server/.venv
	$(PY)/pip install -r server/requirements.txt
	cd apps/web && npm ci
	test -f .env || (umask 077 && cp .env.example .env)
migrate:
	mkdir -p .cache
	$(PY)/python -m app.db.migrate
.PHONY: compose-migrate
compose-migrate:
	docker compose run --rm --build -T app python -m app.db.migrate
build:
	cd apps/web && npm run build
start: build
	$(MAKE) serve
serve: migrate
	test -s apps/web/dist/index.html || { echo "请先执行 make build"; exit 1; }
	STATIC_DIR=apps/web/dist $(PY)/uvicorn app.main:app --host 127.0.0.1 --port 8765 --no-access-log
test:
	$(PY)/pytest -q -o cache_dir="$(CURDIR)/.cache/pytest" server/tests
	cd apps/web && npm test
check: test build
	$(PY)/ruff check --config server/pyproject.toml server apps/web/scripts
	$(PY)/ruff format --config server/pyproject.toml --check server apps/web/scripts
	cd apps/web && npx prettier --check src e2e *config.ts package.json tsconfig.json index.html
e2e:
	cd apps/web && npm run e2e

.PHONY: deploy deploy-web deploy-api deploy-status
deploy deploy-web deploy-api:
	python3 deploy/release/publish.py $@

deploy-status:
	python3 deploy/release/publish.py status

.PHONY: deploy-nginx nginx-status
deploy-nginx nginx-status:
	python3 deploy/release/nginx_sync.py $@
