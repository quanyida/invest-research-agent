FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/services/agent-service

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends grep \
    && grep --version | grep -q 'GNU grep' \
    && rm -rf /var/lib/apt/lists/*

COPY packages /app/packages
COPY services/agent-service /app/services/agent-service
COPY services/investment-data-platform/app/providers/catalog.json /app/services/investment-data-platform/app/providers/catalog.json

ARG ENABLE_OFFICIAL_AKSHARE_DISCOVERY=false
RUN if [ "$ENABLE_OFFICIAL_AKSHARE_DISCOVERY" = true ]; then \
        apt-get update && apt-get install -y --no-install-recommends git \
        && pip install --no-cache-dir -e "/app/services/agent-service[official-akshare-discovery]" \
        && rm -rf /var/lib/apt/lists/*; \
    else pip install --no-cache-dir -e /app/services/agent-service; fi

WORKDIR /app/services/agent-service
EXPOSE 8001
CMD ["uvicorn", "agent_service.main:app", "--host", "0.0.0.0", "--port", "8001"]