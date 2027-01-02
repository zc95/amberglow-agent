FROM node:24-bookworm-slim AS client
WORKDIR /build
COPY apps/web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/index.html apps/web/tsconfig.json apps/web/vite.config.ts ./
COPY apps/web/src/ src/
COPY apps/web/public/ public/
RUN npm run build

FROM python:3.13-slim-bookworm AS backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/server
RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates && rm -rf /var/lib/apt/lists/* && useradd -u 10001 -m sky
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN install -d -o sky -g sky /home/sky/models
COPY server/app/ app/
COPY server/migrations/ migrations/
COPY server/alembic.ini .
COPY server/data/ data/
COPY server/scripts/ scripts/
USER sky
EXPOSE 8765
CMD ["uvicorn","app.main:app","--no-access-log","--host","0.0.0.0","--port","8765"]

FROM backend AS combined
COPY --from=client /build/dist /srv/static/
ENV STATIC_DIR=/srv/static
