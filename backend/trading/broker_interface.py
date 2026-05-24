"""
自动下单接口层 — 统一抽象，支持模拟盘和实盘。

使用方式：
  broker = get_broker()          # 默认模拟盘
  broker = get_broker("qmt")     # 实盘（需安装xtquant）

接入实盘步骤（Phase 5）：
  1. 安装 xtquant：pip install xtquant
  2. 修改 .env：BROKER=qmt
  3. 配置 QMT_ACCOUNT 和 QMT_PATH
"""
import os
import datetime
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from backend.core.config import CACHE_DIR

logger = logging.getLogger(__name__)


@dataclass
class Order:
    symbol: str
    direction: str      # "buy" / "sell"
    shares: int
    order_type: str     # "market" / "limit"
    price: float        # 0 for market order
    order_id: str = ""
    status: str = "pending"
    filled_price: float = 0.0
    timestamp: str = ""


class BrokerBase(ABC):
    @abstractmethod
    def buy(self, symbol: str, shares: int, price: float = 0) -> Order:
        pass

    @abstractmethod
    def sell(self, symbol: str, shares: int, price: float = 0) -> Order:
        pass

    @abstractmethod
    def get_positions(self) -> list[dict]:
        pass

    @abstractmethod
    def get_account_info(self) -> dict:
        pass


class PaperBroker(BrokerBase):
    """模拟盘 — 记录到本地文件，不真实下单。"""

    def __init__(self):
        self._order_log = CACHE_DIR / "paper_orders.jsonl"

    def buy(self, symbol: str, shares: int, price: float = 0) -> Order:
        order = Order(
            symbol=symbol, direction="buy", shares=shares,
            order_type="market" if price == 0 else "limit",
            price=price,
            order_id=f"PAPER_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}",
            status="filled",
            filled_price=price,
            timestamp=datetime.datetime.now().isoformat(),
        )
        self._log(order)
        logger.info(f"[模拟盘] 买入 {symbol} {shares}股 @{price}")

        # 同步到仓位管理
        from backend.core.position_manager import add_position
        add_position(symbol, symbol, shares, price)
        return order

    def sell(self, symbol: str, shares: int, price: float = 0) -> Order:
        order = Order(
            symbol=symbol, direction="sell", shares=shares,
            order_type="market" if price == 0 else "limit",
            price=price,
            order_id=f"PAPER_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}",
            status="filled",
            filled_price=price,
            timestamp=datetime.datetime.now().isoformat(),
        )
        self._log(order)
        logger.info(f"[模拟盘] 卖出 {symbol} {shares}股 @{price}")

        from backend.core.position_manager import remove_position
        remove_position(symbol, shares, price)
        return order

    def get_positions(self) -> list[dict]:
        from backend.core.position_manager import get_portfolio
        p = get_portfolio()
        return [{"symbol": k, **v} for k, v in p.get("holdings", {}).items()]

    def get_account_info(self) -> dict:
        from backend.core.position_manager import get_portfolio
        p = get_portfolio()
        return {"cash": p["cash"], "total_capital": p["total_capital"],
                "broker": "paper", "mode": "模拟盘"}

    def _log(self, order: Order):
        import json
        with open(self._order_log, "a") as f:
            from dataclasses import asdict
            f.write(json.dumps(asdict(order), ensure_ascii=False) + "\n")


class QMTBroker(BrokerBase):
    """
    miniQMT实盘接口 — 需安装xtquant。
    文档：https://dict.thinktrader.net/nativeApi/
    """

    def __init__(self, account: str, qmt_path: str):
        try:
            from xtquant.xttrader import XtQuantTrader
            from xtquant.xttype import StockAccount
            self.trader = XtQuantTrader(qmt_path, session_id=1)
            self.account = StockAccount(account)
            self.trader.start()
            self.trader.connect()
            logger.info("miniQMT连接成功")
        except ImportError:
            raise RuntimeError("请先安装xtquant：pip install xtquant")

    def buy(self, symbol: str, shares: int, price: float = 0) -> Order:
        from xtquant.xttype import XtOrderType
        price_type = XtOrderType.STOCK_MARKET if price == 0 else XtOrderType.STOCK_FIX_PRICE
        order_id = self.trader.order_stock(
            self.account, symbol, 23,  # 23=买入
            shares, price_type, price, "缠论系统买入"
        )
        return Order(symbol=symbol, direction="buy", shares=shares,
                     order_type="market" if price == 0 else "limit",
                     price=price, order_id=str(order_id), status="submitted",
                     timestamp=datetime.datetime.now().isoformat())

    def sell(self, symbol: str, shares: int, price: float = 0) -> Order:
        from xtquant.xttype import XtOrderType
        price_type = XtOrderType.STOCK_MARKET if price == 0 else XtOrderType.STOCK_FIX_PRICE
        order_id = self.trader.order_stock(
            self.account, symbol, 24,  # 24=卖出
            shares, price_type, price, "缠论系统卖出"
        )
        return Order(symbol=symbol, direction="sell", shares=shares,
                     order_type="market" if price == 0 else "limit",
                     price=price, order_id=str(order_id), status="submitted",
                     timestamp=datetime.datetime.now().isoformat())

    def get_positions(self) -> list[dict]:
        positions = self.trader.query_stock_positions(self.account)
        return [{"symbol": p.stock_code, "shares": p.volume,
                 "cost": p.open_price, "market_value": p.market_value}
                for p in (positions or [])]

    def get_account_info(self) -> dict:
        asset = self.trader.query_stock_asset(self.account)
        return {"cash": asset.cash if asset else 0,
                "total_capital": asset.total_asset if asset else 0,
                "broker": "qmt", "mode": "实盘"}


def get_broker(mode: str = None) -> BrokerBase:
    """
    工厂函数。
    mode=None → 读 .env BROKER 变量（默认paper）
    mode="paper" → 模拟盘
    mode="qmt"   → miniQMT实盘
    """
    mode = mode or os.getenv("BROKER", "paper")
    if mode == "qmt":
        account = os.getenv("QMT_ACCOUNT", "")
        path = os.getenv("QMT_PATH", "")
        if not account or not path:
            logger.warning("QMT_ACCOUNT/QMT_PATH未配置，降级为模拟盘")
            return PaperBroker()
        return QMTBroker(account, path)
    return PaperBroker()
