#!/bin/bash
# 启动股票分析系统
set -e
PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "已创建 .env，可选填 ANTHROPIC_API_KEY"
fi

# 选择Python：venv > 系统
if [ -f ".venv/bin/python" ]; then
    PYTHON=".venv/bin/python"
elif command -v python3 &>/dev/null; then
    PYTHON="python3"
else
    PYTHON="python"
fi

echo "使用: $($PYTHON --version 2>&1)"
echo "服务地址: http://localhost:8888"
echo ""

POLARS_SKIP_CPU_CHECK=1 PYTHONPATH="$PROJECT_DIR" $PYTHON -m uvicorn \
    backend.api.main:app --host 0.0.0.0 --port 8888 --reload
