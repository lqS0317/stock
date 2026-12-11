FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY config/rules ./config/rules
COPY config/local.example.yaml ./config/local.example.yaml

RUN useradd --create-home --uid 1000 paper-observer \
    && mkdir -p /app/data \
    && chown -R paper-observer:paper-observer /app

USER paper-observer

CMD ["python", "-m", "paper_observer.cli", "serve", "--config", "config/runtime.yaml"]
