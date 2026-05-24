#!/bin/bash
# 首次安装
set -e
PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

echo "=== 股票分析系统 — 环境安装 ==="

# 检查uv
if ! command -v uv &> /dev/null; then
  echo "安装uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

# 建虚拟环境
echo "创建Python 3.10虚拟环境..."
uv venv .venv --python 3.10

# 安装依赖（uv比pip快10x）
echo "安装依赖（首次约3-5分钟）..."
uv pip install -r requirements.txt

# 初始化.env
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo ""
  echo "✅ 安装完成！"
  echo ""
  echo "下一步："
  echo "1. 编辑 .env 文件，填入 ANTHROPIC_API_KEY"
  echo "2. 运行 bash run.sh 启动服务"
  echo "3. 打开 http://localhost:8888"
fi
