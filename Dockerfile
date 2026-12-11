FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/Yotamye/SweetBot"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SWEETBOT_FILE_DIRECTORY=/var/lib/sweetbot/files \
    SWEETBOT_LOG_DIRECTORY=/var/lib/sweetbot/logs

WORKDIR /app

COPY requirements.txt requirements-db.txt ./
RUN apt-get update \
    && apt-get install --no-install-recommends -y tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir -r requirements.txt -r requirements-db.txt \
    && groupadd --gid 10001 sweetbot \
    && useradd --uid 10001 --gid 10001 --no-create-home sweetbot \
    && install -d -o sweetbot -g sweetbot -m 0700 /var/lib/sweetbot

COPY server.py database.py persistence.py carelink.py meal_agent.py ./
COPY static/ ./static/
COPY migrations/ ./migrations/
COPY docker-entrypoint.sh ./
RUN chmod 0755 docker-entrypoint.sh

USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["/app/docker-entrypoint.sh"]
