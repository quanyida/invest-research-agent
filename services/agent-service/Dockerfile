FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/services/agent-service

WORKDIR /app

COPY agentscope /app/agentscope
COPY packages /app/packages
COPY skills /app/skills
COPY services/agent-service /app/services/agent-service

RUN pip install --no-cache-dir /app/agentscope \
    && pip install --no-cache-dir -e /app/services/agent-service

WORKDIR /app/services/agent-service
EXPOSE 8001
CMD ["uvicorn", "agent_service.main:app", "--host", "0.0.0.0", "--port", "8001"]