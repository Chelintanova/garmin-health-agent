FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GARMIN_TOKEN_CACHE=/tmp/garmin-health-agent/garmin-token.json

WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
RUN install -d -o 10001 -g 10001 -m 0700 /state
COPY agent.py mcp_server.py ./
COPY garmin_health_agent/ ./garmin_health_agent/
COPY tests/fake_garmin.py tests/test_core.py tests/test_integration.py ./tests/

USER 10001:10001
ENTRYPOINT ["python", "mcp_server.py"]
CMD ["--container", "--mode", "demo"]
