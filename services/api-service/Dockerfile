FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/services/api-service

WORKDIR /app

COPY services/api-service /app/services/api-service
COPY packages /app/packages
COPY skills /app/skills
COPY tool_configs /app/tool_configs
COPY static /app/static

RUN pip install --no-cache-dir -e /app/services/api-service

WORKDIR /app/services/api-service
EXPOSE 8000
CMD ["uvicorn", "api_service.main:app", "--host", "0.0.0.0", "--port", "8000"]