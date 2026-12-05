FROM python:3.11-slim

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg rclone \
 && rm -rf /var/lib/apt/lists/*

COPY kaggle_manager/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY kaggle_manager/ /app/
COPY kaggle/kaggle_runner.py /app/kaggle_runner.py
COPY kaggle/shards/ /app/seed_shards/
COPY src/core/ /app/tiktok_src/core/
COPY src/http_utils/ /app/tiktok_src/http_utils/
COPY src/utils/ /app/tiktok_src/utils/

ENV DATA_DIR=/app/data \
    SEED_SHARDS_DIR=/app/seed_shards \
    RUNNER_SCRIPT_PATH=/app/kaggle_runner.py \
    TIKTOK_SRC_DIR=/app/tiktok_src \
    KAGGLE_ACCOUNTS_DIR=/secrets/kaggle \
    VPS_COOKIES_PATH=/secrets/cookies.json \
    VPS_RCLONE_CONF_PATH=/secrets/rclone.conf \
    TZ=Asia/Ho_Chi_Minh

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
