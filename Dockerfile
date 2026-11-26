FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data \
    LIVE_DB=/app/data/live.db \
    BACKUP_DB=/app/data/backup.db \
    AUTO_SEED=1 \
    PORT=8000

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data

EXPOSE 8000

# 启动前严格检查 / 初始化两份数据库：
# - 两份都不存在才生成演示库；播种中断可自动补齐；
# - 原库缺一份 / 不可读 / 缺表 / 原库与演示库混用时，打印路径与原因并非零退出，
#   由 compose 的 restart: unless-stopped 在值班员放回文件后自动重试。
# 检查通过后用 gunicorn 提供服务（exec 保证正常接收停止信号）。
CMD ["sh", "-c", "python -m app.seed && exec gunicorn --workers 1 --threads 8 --bind 0.0.0.0:${PORT} --timeout 60 wsgi:app"]
