FROM node:24-bookworm-slim AS client
WORKDIR /build
COPY apps/web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/server
RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates libgomp1 && rm -rf /var/lib/apt/lists/* && useradd -u 10001 -m sky
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server/app/core/config.py app/core/config.py
COPY server/app/rag/model_registry.py app/rag/model_registry.py
RUN python -m app.rag.model_registry
COPY server/app/ app/
COPY server/migrations/ migrations/
COPY server/alembic.ini .
COPY server/data/ data/
COPY server/config/agent.yaml config/agent.yaml
COPY server/prompts/*.md prompts/
COPY --from=client /build/dist /srv/static/
ENV STATIC_DIR=/srv/static
USER sky
EXPOSE 8765
CMD ["sh","-ec","alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8765"]
