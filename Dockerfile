FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npx vitest run && npx tsc -b && npx vite build --outDir /web/dist --emptyOutDir \
    && node scripts/bundle-size.mjs /web/dist

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/app/data \
    PORT=8000

WORKDIR /app
RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin mintage \
    && mkdir -p /app/data && chown mintage:mintage /app/data

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY --from=web /web/dist ./src/mintage/web_dist
RUN pip install .

USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'), timeout=4).status == 200 else 1)"
CMD ["mintage"]
