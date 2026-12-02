FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY web ./web
COPY config/config.example.yaml ./config/config.example.yaml
RUN mkdir -p data models && useradd --create-home appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
VOLUME ["/app/data", "/app/models"]
ENV CONFIG_PATH=/app/data/config.yaml DB_PATH=/app/data/contador.db
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "app"]
