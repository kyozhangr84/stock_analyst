"""
K线本地缓存 — SQLite存储，baostock批量预下载，AkShare增量更新。

缓存策略：
  - 首次：baostock拉3年历史 → 写入DB
  - 日常：DB最新日期 → 增量拉新K线 → 追加DB
  - 服务请求：从DB读，不走网络
"""
import datetime
import logging
import time
import pandas as pd
from sqlalchemy import Column, String, Float, Date, Integer, create_engine, Index
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.core.config import CACHE_DIR

logger = logging.getLogger(__name__)

_KLINE_DB_PATH = CACHE_DIR / "klines.db"
_engine = create_engine(f"sqlite:///{_KLINE_DB_PATH}",
                        connect_args={"check_same_thread": False})
_Session = sessionmaker(bind=_engine)
Base = declarative_base()


class KLine(Base):
    __tablename__ = "klines"
    id     = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(10), index=True, nullable=False)
    period = Column(String(10), nullable=False)   # "daily" / "weekly"
    date   = Column(String(10), nullable=False)
    open   = Column(Float)
    high   = Column(Float)
    low    = Column(Float)
    close  = Column(Float)
    volume = Column(Float)
    amount = Column(Float)


Index("idx_kline_sym_period_date", KLine.symbol, KLine.period, KLine.date, unique=True)
Base.metadata.create_all(_engine)


# ─── 读缓存 ──────────────────────────────────────────────────

def get_cached_klines(symbol: str, period: str = "daily", count: int = 500) -> pd.DataFrame | None:
    """从缓存读K线。返回None表示缓存不足（需重新下载）。"""
    db = _Session()
    try:
        rows = (db.query(KLine)
                .filter_by(symbol=symbol, period=period)
                .order_by(KLine.date.desc())
                .limit(count)
                .all())
        if not rows or len(rows) < 50:
            return None
        data = [{"date": r.date, "open": r.open, "high": r.high,
                 "low": r.low, "close": r.close, "volume": r.volume,
                 "amount": r.amount} for r in reversed(rows)]
        df = pd.DataFrame(data)
        df["date"] = pd.to_datetime(df["date"])
        return df
    finally:
        db.close()


def get_latest_date(symbol: str, period: str = "daily") -> str | None:
    """缓存中最新的日期。"""
    db = _Session()
    try:
        row = (db.query(KLine.date)
               .filter_by(symbol=symbol, period=period)
               .order_by(KLine.date.desc())
               .first())
        return row[0] if row else None
    finally:
        db.close()


def cache_size(symbol: str = None) -> dict:
    """缓存统计信息。"""
    db = _Session()
    try:
        if symbol:
            daily = db.query(KLine).filter_by(symbol=symbol, period="daily").count()
            weekly = db.query(KLine).filter_by(symbol=symbol, period="weekly").count()
            return {"symbol": symbol, "daily": daily, "weekly": weekly}
        from sqlalchemy import func, distinct
        total = db.query(KLine).count()
        symbols = db.query(func.count(distinct(KLine.symbol))).scalar()
        return {"total_bars": total, "symbols_cached": symbols}
    finally:
        db.close()


# ─── 写缓存 ──────────────────────────────────────────────────

def _upsert_klines(rows: list[dict], symbol: str, period: str,
                   name: str = "") -> int:
    """批量写入，跳过已有日期。顺带缓存股票名称。"""
    if not rows:
        return 0
    db = _Session()
    try:
        existing = {r[0] for r in db.query(KLine.date)
                    .filter_by(symbol=symbol, period=period).all()}
        new_rows = [KLine(symbol=symbol, period=period, **r)
                    for r in rows if r["date"] not in existing]
        if new_rows:
            db.bulk_save_objects(new_rows)
            db.commit()
        return len(new_rows)
    except Exception as e:
        db.rollback()
        logger.error(f"写缓存失败 {symbol}: {e}")
        return 0
    finally:
        db.close()


# ─── baostock下载 ───────────────────────────────────────────

def _bs_code(symbol: str) -> str:
    if symbol.startswith("6"):
        return f"sh.{symbol}"
    elif symbol.startswith(("8", "4")):
        return f"bj.{symbol}"
    return f"sz.{symbol}"


def download_history_baostock(symbol: str, years: int = 3,
                               period: str = "daily") -> int:
    """用baostock下载历史K线并写入缓存。同时缓存股票名称。"""
    import baostock as bs
    freq_map = {"daily": "d", "weekly": "w"}
    freq = freq_map.get(period, "d")
    start = (datetime.date.today() - datetime.timedelta(days=years * 365)).strftime("%Y-%m-%d")

    lg = bs.login()

    # 顺带查名称（只在首次下载时查一次）
    stock_name = ""
    try:
        rs_info = bs.query_stock_basic(code=_bs_code(symbol))
        while rs_info.error_code == "0" and rs_info.next():
            row = rs_info.get_row_data()
            if len(row) >= 2:
                stock_name = row[1]
                break
    except Exception:
        pass

    rs = bs.query_history_k_data_plus(
        _bs_code(symbol),
        "date,open,high,low,close,volume,amount",
        start_date=start, frequency=freq, adjustflag="2"
    )
    rows = []
    while rs.error_code == "0" and rs.next():
        row = rs.get_row_data()
        try:
            rows.append({
                "date": row[0],
                "open": float(row[1]) if row[1] else None,
                "high": float(row[2]) if row[2] else None,
                "low":  float(row[3]) if row[3] else None,
                "close": float(row[4]) if row[4] else None,
                "volume": float(row[5]) if row[5] else 0,
                "amount": float(row[6]) if row[6] else 0,
            })
        except (ValueError, IndexError):
            continue
    bs.logout()

    rows = [r for r in rows if r["close"] is not None]
    n = _upsert_klines(rows, symbol, period)

    # 保存名称到缓存
    if stock_name:
        try:
            from backend.core.stock_name import save_name
            save_name(symbol, stock_name, "A")
        except Exception:
            pass
    return n


def incremental_update(symbol: str, period: str = "daily") -> int:
    """增量更新：从上次缓存日期到今日。"""
    latest = get_latest_date(symbol, period)
    if not latest:
        return download_history_baostock(symbol, years=3, period=period)

    # 如果已是今日或昨日，跳过
    latest_dt = datetime.date.fromisoformat(latest)
    if (datetime.date.today() - latest_dt).days <= 1:
        return 0

    # 增量拉取
    import baostock as bs
    freq = "d" if period == "daily" else "w"
    start = (latest_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

    lg = bs.login()
    rs = bs.query_history_k_data_plus(
        _bs_code(symbol), "date,open,high,low,close,volume,amount",
        start_date=start, frequency=freq, adjustflag="2"
    )
    rows = []
    while rs.error_code == "0" and rs.next():
        row = rs.get_row_data()
        try:
            rows.append({"date": row[0], "open": float(row[1]), "high": float(row[2]),
                         "low": float(row[3]), "close": float(row[4]),
                         "volume": float(row[5] or 0), "amount": float(row[6] or 0)})
        except (ValueError, IndexError):
            continue
    bs.logout()
    return _upsert_klines(rows, symbol, period)


# ─── 智能获取：缓存优先 ──────────────────────────────────────

def _is_hk(symbol: str) -> bool:
    """判断是否港股代码（纯数字5位或以0开头4-5位不在A股范围）。"""
    # 港股代码: 5位纯数字，或4位以0开头且不在A股范围
    s = symbol.strip()
    if len(s) == 5 and s.isdigit():
        return True
    if len(s) == 4 and s.isdigit() and int(s) < 10000:
        return True
    # 常见港股4位
    return False


def get_klines_smart(symbol: str, period: str = "daily",
                     count: int = 500) -> pd.DataFrame:
    """
    智能获取K线（A股+港股）：
    1. 检查本地缓存
    2. 缓存不足 → baostock(A股) / AkShare(港股) 全量下载
    3. 缓存有数据 → 增量更新
    4. 返回最新count根
    """
    # 港股走独立下载路径
    if _is_hk(symbol):
        return _get_hk_smart(symbol, period, count)

    # A股：增量更新
    try:
        incremental_update(symbol, period)
    except Exception:
        pass

    df = get_cached_klines(symbol, period, count)
    if df is not None and len(df) >= 50:
        return df

    # 缓存不足 → 全量下载
    logger.info(f"缓存不足，全量下载 {symbol} {period}")
    downloaded = download_history_baostock(symbol, years=3, period=period)
    logger.info(f"下载完成 {symbol}: {downloaded}条")

    df = get_cached_klines(symbol, period, count)
    if df is not None:
        return df

    # 终极兜底：实时拉取
    from backend.data.market_data import get_klines
    return get_klines(symbol, period, count)


def _get_hk_smart(symbol: str, period: str, count: int) -> pd.DataFrame:
    """港股缓存路径。"""
    from backend.data.hk_data import download_hk_history_to_cache

    # 增量更新
    try:
        latest = get_latest_date(symbol, period)
        if latest:
            import datetime as _dt
            if (_dt.date.today() - _dt.date.fromisoformat(latest)).days > 1:
                download_hk_history_to_cache(symbol, years=3, period=period)
    except Exception:
        pass

    df = get_cached_klines(symbol, period, count)
    if df is not None and len(df) >= 30:
        return df

    # 全量下载
    logger.info(f"港股缓存不足，下载 {symbol}")
    download_hk_history_to_cache(symbol, years=3, period=period)
    df = get_cached_klines(symbol, period, count)
    if df is not None:
        return df

    # 兜底：直接返回不缓存
    from backend.data.hk_data import get_hk_klines
    return get_hk_klines(symbol, period, count)
