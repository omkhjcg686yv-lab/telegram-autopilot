FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY config ./config
COPY README.md DEPLOY.md ./

# /data is the Railway volume: the Telegram session and the SQLite memory live there.
RUN mkdir -p /data && chmod 700 /data

EXPOSE 8080
CMD ["python", "-m", "app.main"]
