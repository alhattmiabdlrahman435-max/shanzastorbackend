FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=8001

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      libpq5 libjpeg62-turbo libwebp7 zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .
COPY backend ./backend
COPY templates ./templates
COPY static ./static
COPY sql ./sql

RUN mkdir -p /app/static/uploads /app/private_uploads \
    && useradd -m -u 10001 shanza \
    && chown -R shanza:shanza /app

USER shanza
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD sh -c "python -c \"import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\\\"PORT\\\", \\\"8001\\\")}/api/health', timeout=3)\""

# Single Uvicorn worker keeps in-process WebSocket hub consistent; increase workers once Redis Pub/Sub is added.
CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8001} --proxy-headers --forwarded-allow-ips='*'"]
