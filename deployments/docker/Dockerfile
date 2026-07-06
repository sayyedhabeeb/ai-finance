FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    tini \
    libpq5 \
    libgomp1 \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --prefer-binary \
    fastapi \
    "uvicorn[standard]" \
    pydantic \
    pydantic-settings \
    python-dotenv \
    python-multipart \
    prometheus-client \
    asyncpg \
    redis \
    numpy \
    scipy \
    pandas \
    scikit-learn \
    statsmodels \
    arch \
    torch \
    transformers \
    mlflow==2.15.0 \
    yfinance \
    requests \
    beautifulsoup4 \
    pdfplumber \
    pytesseract \
    Pillow \
    openpyxl \
    sentence-transformers \
    pgvector \
    psycopg2-binary \
    weaviate-client \
    prefect==3.7.0 \
    structlog \
    langgraph \
    langchain-core \
    langchain-groq

COPY backend/ /app/backend/
COPY pipelines/ /app/pipelines/

RUN groupadd -r appuser && useradd -r -g appuser -d /app -s /sbin/nologin appuser && \
    mkdir -p /tmp/prometheus_multiproc && \
    chown -R appuser:appuser /app /tmp/prometheus_multiproc

USER appuser

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

ENTRYPOINT ["tini", "--"]

CMD ["uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--log-level", "info"]
