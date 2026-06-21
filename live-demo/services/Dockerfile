FROM python:3.12-slim
WORKDIR /app
COPY app.py .
RUN pip install --no-cache-dir redis \
    && apt-get update && apt-get install -y --no-install-recommends stress-ng \
    && rm -rf /var/lib/apt/lists/*
EXPOSE 8080
CMD ["python", "app.py"]
