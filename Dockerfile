FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . && useradd --create-home --uid 10001 omi && mkdir /data && chown omi /data

USER omi
ENV DATABASE_PATH=/data/omi_bridge.db
VOLUME ["/data"]

# Default: the webhook API. docker-compose overrides the command for the STT server.
CMD ["omi-bridge-api"]
