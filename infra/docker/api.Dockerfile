FROM python:3.12-slim

# PYTHONPATH keeps imports on /app, so MAC-01 finds /app/config from its own location.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/services/api:/app/services/market-data:/app/services/risk:/app/services/quant:/app/services/ai-research

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY services ./services
COPY config ./config
COPY infra/docker/api-entrypoint.sh /entrypoint.sh

RUN pip install --no-cache-dir . \
    && chmod 755 /entrypoint.sh \
    && useradd --create-home --shell /usr/sbin/nologin --uid 10001 veytrix \
    && chown -R veytrix:veytrix /app

USER veytrix
WORKDIR /app/services/api

EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
