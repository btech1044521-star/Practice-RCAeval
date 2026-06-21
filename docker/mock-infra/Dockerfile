FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/aarch64/') \
    && curl -fsSL "https://download.docker.com/linux/static/stable/${ARCH}/docker-27.3.1.tgz" -o /tmp/d.tgz \
    && tar -xzf /tmp/d.tgz -C /tmp && mv /tmp/docker/docker /usr/local/bin/docker \
    && rm -rf /tmp/d.tgz /tmp/docker /var/lib/apt/lists/* \
    || true
COPY docker/mock-infra/app.py ./app.py
EXPOSE 4566
CMD ["python", "app.py"]
