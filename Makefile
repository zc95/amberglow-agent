PY := server/.venv/bin
export RUFF_CACHE_DIR := $(CURDIR)/.cache/ruff
export PYTHONPATH := $(CURDIR)/server
.PHONY: install models migrate build start serve test check e2e eval-rag
install:
	python3.13 -m venv server/.venv
	$(PY)/pip install -r server/requirements.txt
	$(MAKE) models
	cd apps/web && npm ci
	test -f .env || (umask 077 && cp .env.example .env)
models:
	$(PY)/python -m app.rag.model_registry
eval-rag: models
	$(PY)/python -m scripts.eval_retrieval --check
migrate:
	mkdir -p .cache
	$(PY)/alembic -c server/alembic.ini upgrade head
build:
	cd apps/web && npm run build
start: build
	$(MAKE) serve
serve: migrate
	test -s apps/web/dist/index.html || { echo "请先执行 make build"; exit 1; }
	STATIC_DIR=apps/web/dist $(PY)/uvicorn app.main:app --host 127.0.0.1 --port 8765 --no-access-log
test: models
	$(PY)/pytest -q -o cache_dir="$(CURDIR)/.cache/pytest" server/tests
	cd apps/web && npm test
check: test build
	$(PY)/ruff check --config server/pyproject.toml server apps/web/scripts
	$(PY)/ruff format --config server/pyproject.toml --check server apps/web/scripts
	cd apps/web && npx prettier --check src e2e *config.ts package.json tsconfig.json index.html
e2e:
	cd apps/web && npm run e2e
