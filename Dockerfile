FROM node:22-alpine AS ui-build
WORKDIR /ui
COPY frontend/package.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir -e .

COPY web ./web
COPY scripts ./scripts
COPY docker-compose.yml docker-compose.live.yml docker-compose.investigate.yml ./
COPY --from=ui-build /ui/dist ./frontend/dist

# Docker CLI for probe executor (socket mounted at runtime).
COPY docker/install-docker-cli.sh /tmp/install-docker-cli.sh
RUN chmod +x /tmp/install-docker-cli.sh && /tmp/install-docker-cli.sh || true

ENV PYTHONUNBUFFERED=1
ENV MPLCONFIGDIR=/app/.mplconfig

EXPOSE 8088

CMD ["python", "-m", "rca.api.server"]
