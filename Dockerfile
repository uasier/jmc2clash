FROM python:3.11-slim

WORKDIR /app

# 安装生产级 WSGI 服务器
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY app.py .

EXPOSE 10002

# 使用 gunicorn 运行，4 个 worker 进程
CMD ["gunicorn", "--bind", "0.0.0.0:10002", "--workers", "4", "--access-logfile", "-", "app:app"]
