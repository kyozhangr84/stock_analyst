FROM python:3.11-slim

WORKDIR /app

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl gcc && rm -rf /var/lib/apt/lists/*

# 安装uv（快速包管理器）
RUN pip install uv --no-cache-dir

# 先复制requirements，利用Docker层缓存
COPY requirements.txt .
RUN uv pip install --system -r requirements.txt --no-cache

# 复制项目代码
COPY . .

# 数据目录（挂载持久化）
RUN mkdir -p data/cache logs

ENV PYTHONPATH=/app
ENV POLARS_SKIP_CPU_CHECK=1
ENV PYTHONDONTWRITEBYTECODE=1

EXPOSE 8888

CMD ["python", "-m", "uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8888"]
