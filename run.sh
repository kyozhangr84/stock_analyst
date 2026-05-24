#!/bin/bash
# 启动股票分析系统
set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

# 检查.env
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "已创建.env文件，请填入 ANTHROPIC_API_KEY"
fi

echo "启动服务，访问 http://localhost:8888"
POLARS_SKIP_CPU_CHECK=1 python3 -m uvicorn backend.api.main:app --host 0.0.0.0 --port 8888 --reload
