FROM node:24-bookworm-slim AS client
WORKDIR /build
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
COPY data/places.json /data/places.json
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates libgomp1 && rm -rf /var/lib/apt/lists/* && useradd -u 10001 -m sky
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/config.py app/config.py
COPY app/infra/rag_models.py app/infra/rag_models.py
RUN python -m app.infra.rag_models
COPY app/ app/
COPY migrations/ migrations/
COPY alembic.ini .
COPY data/ data/
COPY config/agent.yaml config/agent.yaml
COPY prompts/*.md prompts/
COPY --from=client /build/dist web/dist/
USER sky
EXPOSE 8765
CMD ["sh","-ec","alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8765"]
