#!/bin/bash
# 一键安装脚本 — 支持 macOS / Linux / Windows(WSL)
set -e
BOLD="\033[1m" RESET="\033[0m" GREEN="\033[32m" RED="\033[31m" YELLOW="\033[33m"

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

echo -e "${BOLD}=== 股票分析系统 安装 ===${RESET}"
echo ""

# ── 检测安装方式 ──────────────────────────────────────────
MODE="python"
if command -v docker &>/dev/null && command -v docker-compose &>/dev/null 2>&1 || \
   (command -v docker &>/dev/null && docker compose version &>/dev/null 2>&1); then
    echo -e "检测到 Docker，推荐使用 Docker 模式"
    read -p "使用 Docker 安装? (Y/n): " USE_DOCKER
    [ "${USE_DOCKER:-Y}" != "n" ] && MODE="docker"
fi

# ── .env 配置 ─────────────────────────────────────────────
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo -e "${YELLOW}提示: 已创建 .env 文件${RESET}"
    echo -e "  可选: 填入 ANTHROPIC_API_KEY=sk-ant-xxx 激活AI分析"
    echo -e "  修改: TOTAL_CAPITAL=200000 改为你的实际本金"
fi

if [ "$MODE" = "docker" ]; then
    # ── Docker 安装 ───────────────────────────────────────
    echo ""
    echo -e "${BOLD}使用 Docker 安装...${RESET}"
    mkdir -p data/cache logs

    if docker images stock-analyst:latest --format "{{.ID}}" | grep -q .; then
        echo "已有镜像，跳过构建（如需重建：docker rmi stock-analyst:latest）"
    else
        echo "构建镜像（首次约5-10分钟）..."
        docker compose build
    fi

    echo ""
    echo -e "${GREEN}✓ Docker 安装完成！${RESET}"
    echo ""
    echo "启动服务:  docker compose up -d"
    echo "查看日志:  docker compose logs -f"
    echo "停止服务:  docker compose down"
    echo "访问地址:  http://localhost:8888"
else
    # ── Python 直接安装 ──────────────────────────────────
    echo ""
    echo -e "${BOLD}使用 Python 安装...${RESET}"

    # 检查 Python 版本
    PYTHON=$(command -v python3 || command -v python)
    PYVER=$($PYTHON -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    if [[ $(echo "$PYVER < 3.10" | bc -l 2>/dev/null || echo 0) == 1 ]]; then
        echo -e "${RED}✗ 需要 Python 3.10+，当前 $PYVER${RESET}"
        echo "  macOS: brew install python@3.11"
        echo "  Windows: https://www.python.org/downloads/"
        exit 1
    fi
    echo "Python $PYVER ✓"

    # 安装 uv
    if ! command -v uv &>/dev/null; then
        echo "安装 uv 包管理器..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$PATH"
    fi
    echo "uv $(uv --version) ✓"

    # 建虚拟环境
    if [ ! -d ".venv" ]; then
        echo "创建虚拟环境..."
        uv venv .venv --python "$PYTHON"
    fi

    # 安装依赖
    echo "安装依赖（首次约3-5分钟）..."
    uv pip install --python .venv/bin/python -r requirements.txt

    mkdir -p data/cache logs

    echo ""
    echo -e "${GREEN}✓ Python 安装完成！${RESET}"
    echo ""
    echo "启动服务:  bash run.sh"
    echo "访问地址:  http://localhost:8888"
fi

echo ""
echo -e "${BOLD}下一步：${RESET}"
echo "1. 启动服务后，访问 http://localhost:8888"
echo "2. 首次运行，预下载历史数据（约10分钟）："
echo "   cd $PROJECT_DIR && python scripts/download_history.py"
echo "3. (可选) 填入 ANTHROPIC_API_KEY 到 .env 激活AI分析"
