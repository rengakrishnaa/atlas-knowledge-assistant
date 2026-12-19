FROM node:24-alpine AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ .
RUN npm run build

FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /bin/uv
WORKDIR /srv
ENV PATH=/srv/.venv/bin:$PATH UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --extra models --no-dev
RUN useradd -m atlas && mkdir .data && chown atlas .data
ENV FASTEMBED_CACHE_PATH=/srv/.data/models
FROM base AS test
RUN uv sync --frozen --extra models
COPY . .
CMD ["pytest","-q"]
FROM base AS app
COPY . .
COPY --from=web /web/dist web/dist
USER atlas
CMD ["uvicorn","atlas.api:app","--host","0.0.0.0","--port","8080"]
