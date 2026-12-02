# StockSense image, used by both services (see docker-compose.yml):
#   api     uvicorn api.main:app            (light: reads the database)
#   worker  python -m stockai.worker        (prices, news, FinBERT, LSTM, scheduler)

FROM node:20-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TF_CPP_MIN_LOG_LEVEL=3 TRANSFORMERS_VERBOSITY=error \
    HF_HOME=/app/data/hf-cache TZ=Asia/Kolkata LOG_FORMAT=json
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.lock
COPY stockai/ stockai/
COPY api/ api/
COPY scripts/ scripts/
COPY --from=web /web/dist web/dist
RUN useradd --create-home --uid 10001 app && mkdir -p data models outputs && chown -R app:app /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8000\")}/api/health').status==200 else 1)"
CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"]
