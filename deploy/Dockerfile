# Runtime image for the crawler + stats publisher. Code and data are bind-mounted from the host (see docker-compose.yml),
# so `git pull` + `docker compose restart` is all an update needs; the image only carries the Python dependencies.
FROM python:3.13-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir aiohttp numpy scipy pandas
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Vienna
WORKDIR /app
