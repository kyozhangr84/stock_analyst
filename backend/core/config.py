import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.parent.parent
load_dotenv(BASE_DIR / ".env")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
DATA_SOURCE = os.getenv("DATA_SOURCE", "akshare")
TUSHARE_TOKEN = os.getenv("TUSHARE_TOKEN", "")

PORT = int(os.getenv("PORT", 8888))
HOST = os.getenv("HOST", "0.0.0.0")

TOTAL_CAPITAL = float(os.getenv("TOTAL_CAPITAL", 200000))
MAX_POSITION_RATIO = float(os.getenv("MAX_POSITION_RATIO", 0.50))
MAX_SINGLE_STOCK_RATIO = float(os.getenv("MAX_SINGLE_STOCK_RATIO", 0.15))
MAX_STOCK_COUNT = int(os.getenv("MAX_STOCK_COUNT", 4))
STOP_LOSS_RATIO = float(os.getenv("STOP_LOSS_RATIO", 0.08))

DINGTALK_WEBHOOK = os.getenv("DINGTALK_WEBHOOK", "")

CACHE_DIR = BASE_DIR / "data" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
