"""港股数据层 — AkShare港股历史K线 + 实时行情。"""
import datetime
import pandas as pd
import logging

logger = logging.getLogger(__name__)


def get_hk_klines(symbol: str, period: str = "daily", count: int = 500) -> pd.DataFrame:
    """
    港股历史K线 — 新浪财经数据源（stock_hk_daily），绕过东财限流。
    symbol: "03690"（5位带前导零，或4位）
    period: daily / weekly（weekly由日线聚合）
    """
    import akshare as ak
    df = ak.stock_hk_daily(symbol=symbol, adjust="qfq")

    # 列名已是英文: date, open, high, low, close, volume, amount
    df["date"] = pd.to_datetime(df["date"])
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["close"]).reset_index(drop=True)

    if period == "weekly":
        df = _daily_to_weekly(df)

    return df.tail(count).reset_index(drop=True)


def _daily_to_weekly(df: pd.DataFrame) -> pd.DataFrame:
    """日线聚合成周线（新浪不提供港股周线）。"""
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")
    weekly = df.resample("W-FRI").agg({
        "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum", "amount": "sum",
    }).dropna()
    weekly = weekly.reset_index()
    weekly["date"] = pd.to_datetime(weekly["date"])
    return weekly


def download_hk_history_to_cache(symbol: str, years: int = 3,
                                  period: str = "daily") -> int:
    """下载港股历史到K线缓存（与A股共用klines.db）。"""
    from backend.data.kline_cache import _upsert_klines
    count = years * 252 + 50
    df = get_hk_klines(symbol, period=period, count=count)
    rows = [{"date": str(row["date"].date()), "open": row["open"],
             "high": row["high"], "low": row["low"], "close": row["close"],
             "volume": float(row["volume"]), "amount": float(row.get("amount", 0) or 0)}
            for _, row in df.iterrows()]
    return _upsert_klines(rows, symbol, period)


def get_hk_realtime_quote(symbol: str) -> dict:
    """港股实时行情（最新价）。"""
    import akshare as ak
    try:
        # 东财港股实时
        df = ak.stock_hk_spot_em()
        row = df[df["代码"] == symbol]
        if row.empty:
            return {}
        r = row.iloc[0]
        return {
            "symbol": symbol,
            "name": r.get("名称", ""),
            "price": float(r.get("最新价", 0) or 0),
            "pct_chg": float(r.get("涨跌幅", 0) or 0),
            "volume": float(r.get("成交量", 0) or 0),
            "currency": "HKD",
        }
    except Exception as e:
        logger.warning(f"港股实时行情失败 {symbol}: {e}")
        return {"symbol": symbol, "price": 0, "pct_chg": 0}
