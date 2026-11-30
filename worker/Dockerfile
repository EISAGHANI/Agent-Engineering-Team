FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements-worker.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends libseccomp2 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements-worker.txt \
    && pip install --no-cache-dir pytest==8.3.5 \
    && useradd --create-home --uid 10002 workeruser

COPY app ./app
COPY semgrep-rules.yml ./semgrep-rules.yml
USER 10002:10002
EXPOSE 8081
CMD ["sh", "-c", "uvicorn app.worker:app --host 0.0.0.0 --port ${WORKER_PORT:-8081}"]
