PY := .venv/bin
.PHONY: install models migrate build start test check e2e eval-rag
install:
	python3.13 -m venv .venv
	$(PY)/pip install -r requirements.txt
	$(MAKE) models
	cd web && npm ci
	test -f .env || (umask 077 && cp .env.example .env)
models:
	$(PY)/python -m app.infra.rag_models
eval-rag: models
	$(PY)/python -m scripts.eval_retrieval --check
migrate:
	$(PY)/alembic upgrade head
build:
	cd web && npm run build
start: migrate build
	$(PY)/uvicorn app.main:app --host 127.0.0.1 --port 8765
test: models
	$(PY)/pytest -q
	cd web && npm test
check: test build
	$(PY)/ruff check app scripts migrations tests
	$(PY)/ruff format --check app scripts migrations tests
	cd web && npx prettier --check src e2e *config.ts package.json tsconfig.json index.html
e2e:
	cd web && npm run e2e
